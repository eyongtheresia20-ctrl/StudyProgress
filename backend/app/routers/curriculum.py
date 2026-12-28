"""
=============================================================================
FILE: curriculum.py
PURPOSE: 100% MongoDB + Curriculum Container Router for Kivora
=============================================================================
- Reads/writes user profiles, progress, and admin user accounts exclusively
  in the 6 core MongoDB collections (`study_progress_db`).
- Reads/writes ALL programs, folders, and progressions exclusively in the
  Curriculum Container (`curriculum_container.py`) — NEVER inside the DB.
=============================================================================
"""

from __future__ import annotations

import csv
import io
import json
import os
import re
import zipfile
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import PlainTextResponse

from app.database import clean_doc, get_db, next_seq
from app.schemas import (
    AdminDashboardOut,
    AdminUserCreate,
    AdminUserOut,
    AdminUserStatusUpdate,
    BackgroundDigestOut,
    ClassOut,
    ProgressionCreate,
    ProgressionOut,
    ProgressionUpdate,
    ProgressionUploadResult,
    QuestionnaireSubmit,
    StudentHomeOut,
    StudentProfileOut,
    SubsystemOut,
    TopicProgressUpdateRequest,
    UserOut,
)
from app.services.auth_service import get_current_user, hash_password, require_admin
from app.services import curriculum_container as cc

router = APIRouter(prefix="/curriculum", tags=["curriculum"])


def _loads_list(raw: Any) -> list[str]:
    if not raw:
        return []
    if isinstance(raw, list):
        return [str(x).strip() for x in raw if str(x).strip()]
    try:
        val = json.loads(str(raw))
        return [str(x).strip() for x in val if str(x).strip()] if isinstance(val, list) else []
    except Exception:
        return []


def _parse_date_safe(raw: Any, fallback: Optional[date] = None) -> date:
    if isinstance(raw, date) and not isinstance(raw, datetime):
        return raw
    if isinstance(raw, datetime):
        return raw.date()
    text = str(raw or "").strip()[:10]
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return fallback or date.today()


def _clean_subject_name(raw: str) -> str:
    s = str(raw or "").strip()
    if not s:
        return ""
    s = re.sub(
        r"^(Classe de \d+ème|Première [A-Za-z]+|\d+ème année|[A-Z]{1,4})\s*-\s*",
        "",
        s,
        flags=re.IGNORECASE,
    ).strip()
    if " - " in s:
        s = s.split(" - ", 1)[0].strip()
    s = re.sub(r"\(ID-\d+\)", "", s, flags=re.IGNORECASE).strip()
    if s.lower().endswith(" ok"):
        s = s[:-3].strip()
    low = s.lower()
    if low.startswith("commerce stt"):
        return "Commerce"
    if low.startswith("fran") or low == "french":
        return "Français"
    return s


def _lookup_maps(db: Any) -> tuple[dict[int, dict], dict[int, dict]]:
    subs = {int(s["id"]): clean_doc(s) for s in db["subsystems"].find()}
    clss = {int(c["id"]): clean_doc(c) for c in db["classes"].find()}
    return subs, clss


def _to_progression_out(
    raw: dict[str, Any],
    subs: dict[int, dict],
    clss: dict[int, dict],
    progress_map: Optional[dict[int, dict]] = None,
) -> ProgressionOut:
    tid = int(raw.get("id") or 0)
    sid = int(raw.get("subsystem_id") or 1)
    cid = int(raw.get("class_id") or 1)
    prog = (progress_map or {}).get(tid)
    wk = max(1, min(52, int(raw.get("week_number") or 1)))
    sd = _parse_date_safe(raw.get("start_date"), date(date.today().year, 9, 1) + timedelta(weeks=wk - 1))
    ed = _parse_date_safe(raw.get("end_date"), sd + timedelta(days=5))
    return ProgressionOut(
        id=tid,
        subsystem_id=sid,
        subsystem_name=str(raw.get("subsystem_name") or (subs.get(sid) or {}).get("name") or ""),
        class_id=cid,
        class_name=str(raw.get("class_name") or (clss.get(cid) or {}).get("name") or ""),
        subject_name=_clean_subject_name(str(raw.get("subject_name") or "General")),
        topic_title=str(raw.get("topic_title") or "").strip(),
        subtopics=str(raw.get("subtopics") or "") or None,
        week_number=wk,
        start_date=sd,
        end_date=ed,
        study_days=str(raw.get("study_days") or "Mon - Fri") or None,
        student_status=str((prog or {}).get("status") or "not_started"),  # type: ignore[arg-type]
        understanding_level=str((prog or {}).get("understanding_level") or "none"),  # type: ignore[arg-type]
    )


def _fetch_profile(db: Any, user_id: int) -> StudentProfileOut:
    row = clean_doc(db["student_profiles"].find_one({"user_id": int(user_id)}))
    if not row:
        return StudentProfileOut(user_id=int(user_id))
    subs, clss = _lookup_maps(db)
    sid = int(row["subsystem_id"]) if row.get("subsystem_id") not in (None, "", "None") else None
    cid = int(row["class_id"]) if row.get("class_id") not in (None, "", "None") else None

    offered = _loads_list(row.get("subjects_json") or row.get("offered_subjects"))
    difficult = _loads_list(row.get("difficult_subjects_json") or row.get("difficult_subjects"))
    hobbies = _loads_list(row.get("hobbies_json") or row.get("hobbies"))

    def _int_or(val: Any, default: int) -> int:
        try:
            return int(val) if val not in (None, "", "None") else default
        except Exception:
            return default

    age_val = row.get("age")
    try:
        age = int(age_val) if age_val not in (None, "", "None") else None
    except Exception:
        age = None

    return StudentProfileOut(
        user_id=int(user_id),
        subsystem_id=sid,
        subsystem_name=(subs.get(sid) or {}).get("name") if sid else None,
        class_id=cid,
        class_name=(clss.get(cid) or {}).get("name") if cid else None,
        age=age,
        questionnaire_completed=bool(row.get("questionnaire_completed")),
        favourite_subject=row.get("favourite_subject") if row.get("favourite_subject") not in (None, "None") else None,
        offered_subjects=offered,
        difficult_subjects=difficult,
        difficulty_reason=row.get("difficulty_reason") if row.get("difficulty_reason") not in (None, "None") else None,
        hobbies=hobbies,
        activity_style=str(row.get("activity_style") or "both"),
        learning_style=str(row.get("learning_style") or "practical_examples"),
        fallback_preference=str(row.get("fallback_preference") or "another_example"),
        exercise_preference=str(row.get("exercise_preference") or "short_quizzes"),
        preferred_study_period=str(row.get("preferred_study_period") or "evening"),
        academic_goal=row.get("academic_goal") if row.get("academic_goal") not in (None, "None") else None,
        daily_goal_minutes=_int_or(row.get("daily_goal_minutes"), 60),
        reminder_hour=_int_or(row.get("reminder_hour"), 18),
        reminder_minute=_int_or(row.get("reminder_minute"), 0),
        weekly_program_day=_int_or(row.get("weekly_program_day"), 7),
        weekly_program_hour=_int_or(row.get("weekly_program_hour"), 18),
        weekly_program_minute=_int_or(row.get("weekly_program_minute"), 0),
        daily_program_hour=_int_or(row.get("daily_program_hour"), 7),
        daily_program_minute=_int_or(row.get("daily_program_minute"), 0),
    )


def _progress_map_for_user(db: Any, user_id: int) -> dict[int, dict]:
    out: dict[int, dict] = {}
    for doc in db["student_topic_progress"].find({"user_id": int(user_id)}):
        pid = doc.get("progression_id")
        if pid is not None:
            out[int(pid)] = clean_doc(doc) or {}
    return out


def _select_weekly_and_today(topics: list[ProgressionOut]) -> tuple[list[ProgressionOut], list[ProgressionOut]]:
    if not topics:
        return [], []
    # Pick current active week (first week with incomplete topics, or week 1)
    by_week: dict[int, list[ProgressionOut]] = {}
    for t in topics:
        by_week.setdefault(t.week_number, []).append(t)
    chosen_week = min(by_week.keys())
    for wk in sorted(by_week.keys()):
        if any(t.student_status != "understood" for t in by_week[wk]):
            chosen_week = wk
            break
    weekly = by_week.get(chosen_week, topics[:15])[:25]
    # Up to 4 diverse subjects for today
    today_list: list[ProgressionOut] = []
    seen_subjs: set[str] = set()
    for t in weekly:
        if t.student_status == "understood":
            continue
        k = t.subject_name.lower()
        if k not in seen_subjs:
            seen_subjs.add(k)
            today_list.append(t)
        if len(today_list) >= 4:
            break
    if not today_list:
        today_list = weekly[:4]
    return weekly, today_list


def _build_student_home(db: Any, current_user: dict) -> StudentHomeOut:
    uid = int(current_user["id"])
    profile = _fetch_profile(db, uid)
    subs, clss = _lookup_maps(db)
    prog_map = _progress_map_for_user(db, uid)

    all_topics: list[ProgressionOut] = []
    class_subjects: list[str] = []

    if profile.class_id:
        raw_topics = cc.load_class_topics(profile.class_id)
        offered_set = {_clean_subject_name(s).lower() for s in profile.offered_subjects if s.strip()}

        all_subjs_set: set[str] = set()
        for raw in raw_topics:
            cs = _clean_subject_name(str(raw.get("subject_name") or ""))
            if cs:
                all_subjs_set.add(cs)
            if offered_set and cs.lower() not in offered_set:
                continue
            all_topics.append(_to_progression_out(raw, subs, clss, prog_map))

        all_topics.sort(key=lambda t: (t.week_number, t.subject_name.lower(), t.id))
        class_subjects = sorted(all_subjs_set)

    weekly_topics, today_topics = _select_weekly_and_today(all_topics)
    understood_count = sum(1 for t in all_topics if t.student_status == "understood")
    needs_revision_count = sum(1 for t in all_topics if t.student_status == "needs_revision")

    user_out = UserOut(
        id=uid,
        full_name=str(current_user["full_name"]),
        email=str(current_user["email"]),
        role=current_user["role"],
        questionnaire_completed=profile.questionnaire_completed,
    )
    return StudentHomeOut(
        user=user_out,
        profile=profile,
        today_topics=today_topics,
        weekly_topics=weekly_topics,
        all_topics=all_topics,
        class_subjects=class_subjects,
        program_topics=all_topics,
        understood_count=understood_count,
        needs_revision_count=needs_revision_count,
        total_topics_count=len(all_topics),
    )


def record_student_topic_progress(
    db: Any,
    user_id: int,
    progression_id: int,
    status: str = "in_progress",
    understanding_level: str = "partial",
    quiz_score: Optional[int] = None,
    weakness_notes: Optional[str] = None,
) -> None:
    """Upsert a student's progress record into MongoDB `student_topic_progress`."""
    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    existing = db["student_topic_progress"].find_one(
        {"user_id": int(user_id), "progression_id": int(progression_id)}
    )
    if existing:
        update_doc: dict[str, Any] = {
            "status": status,
            "understanding_level": understanding_level,
            "last_studied_at": now_str,
            "updated_at": now_str,
        }
        if quiz_score is not None:
            update_doc["quiz_score"] = int(quiz_score)
        if weakness_notes is not None:
            update_doc["weakness_notes"] = weakness_notes
        db["student_topic_progress"].update_one(
            {"user_id": int(user_id), "progression_id": int(progression_id)},
            {"$set": update_doc},
        )
    else:
        pid = next_seq(db, "student_topic_progress", "id")
        db["student_topic_progress"].insert_one(
            {
                "id": pid,
                "user_id": int(user_id),
                "progression_id": int(progression_id),
                "status": status,
                "understanding_level": understanding_level,
                "quiz_score": int(quiz_score) if quiz_score is not None else None,
                "weakness_notes": weakness_notes,
                "last_studied_at": now_str,
                "updated_at": now_str,
            }
        )


@router.get("/subsystems", response_model=list[SubsystemOut])
def list_subsystems(db: Any = Depends(get_db)) -> list[SubsystemOut]:
    """List Cameroon's two subsystems and all their classes from MongoDB."""
    subsystems = [clean_doc(s) for s in db["subsystems"].find().sort("id", 1)]
    classes = [clean_doc(c) for c in db["classes"].find().sort([("subsystem_id", 1), ("level_order", 1)])]

    by_sub: dict[int, list[ClassOut]] = {}
    for c in classes:
        if not c:
            continue
        by_sub.setdefault(int(c["subsystem_id"]), []).append(
            ClassOut(
                id=int(c["id"]),
                subsystem_id=int(c["subsystem_id"]),
                name=str(c["name"]),
                level_order=int(c.get("level_order") or 1),
            )
        )

    return [
        SubsystemOut(
            id=int(s["id"]),
            code=str(s["code"]),
            name=str(s["name"]),
            description=s.get("description"),
            classes=by_sub.get(int(s["id"]), []),
        )
        for s in subsystems
        if s
    ]


@router.get("/classes/{class_id}/subjects", response_model=list[str])
def get_class_subjects(class_id: int, db: Any = Depends(get_db)) -> list[str]:
    """Return distinct subjects offered in this class from the Curriculum Container."""
    raw_subjects = cc.get_class_subjects(class_id)
    cleaned = sorted({_clean_subject_name(s) for s in raw_subjects if len(_clean_subject_name(s)) > 1})
    if cleaned:
        return cleaned
    cls_doc = db["classes"].find_one({"id": int(class_id)})
    sid = int(cls_doc["subsystem_id"]) if cls_doc and cls_doc.get("subsystem_id") else 1
    if sid == 2:
        return [
            "Mathématiques", "Physique", "Chimie", "SVTEEHB", "Français",
            "Anglais", "Histoire", "Géographie", "Informatique", "Économie", "Philosophie",
        ]
    return [
        "Mathematics", "Physics", "Chemistry", "Biology", "English Language",
        "French", "Geography", "Economics", "History", "Computer Science",
    ]


@router.put("/student/questionnaire", response_model=StudentProfileOut)
def submit_questionnaire(
    payload: QuestionnaireSubmit,
    current_user: dict = Depends(get_current_user),
    db: Any = Depends(get_db),
) -> StudentProfileOut:
    """Save student onboarding questionnaire into MongoDB `student_profiles`."""
    uid = int(current_user["id"])
    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    if payload.full_name and payload.full_name.strip():
        db["users"].update_one({"id": uid}, {"$set": {"full_name": payload.full_name.strip()}})

    cleaned_offered = sorted({_clean_subject_name(s) for s in payload.offered_subjects if s.strip()})
    cleaned_diff = [_clean_subject_name(s) for s in payload.difficult_subjects if s.strip()]
    doc = {
        "user_id": uid,
        "subsystem_id": int(payload.subsystem_id),
        "class_id": int(payload.class_id),
        "age": payload.age,
        "questionnaire_completed": True,
        "favourite_subject": payload.favourite_subject,
        "subjects_json": json.dumps(cleaned_offered, ensure_ascii=False),
        "difficult_subjects_json": json.dumps(cleaned_diff, ensure_ascii=False),
        "difficult_subjects": cleaned_diff,
        "difficulty_reason": payload.difficulty_reason,
        "hobbies_json": json.dumps(payload.hobbies, ensure_ascii=False),
        "hobbies": payload.hobbies,
        "activity_style": payload.activity_style,
        "learning_style": payload.learning_style,
        "fallback_preference": payload.fallback_preference,
        "exercise_preference": payload.exercise_preference,
        "preferred_study_period": payload.preferred_study_period,
        "academic_goal": payload.academic_goal,
        "daily_goal_minutes": int(payload.daily_goal_minutes),
        "reminder_hour": int(payload.reminder_hour),
        "reminder_minute": int(payload.reminder_minute),
        "weekly_program_day": int(payload.weekly_program_day),
        "weekly_program_hour": int(payload.weekly_program_hour),
        "weekly_program_minute": int(payload.weekly_program_minute),
        "daily_program_hour": int(payload.daily_program_hour),
        "daily_program_minute": int(payload.daily_program_minute),
        "updated_at": now_str,
    }
    db["student_profiles"].update_one({"user_id": uid}, {"$set": doc}, upsert=True)
    return _fetch_profile(db, uid)


@router.get("/student/home", response_model=StudentHomeOut)
def get_student_home(
    current_user: dict = Depends(get_current_user),
    db: Any = Depends(get_db),
) -> StudentHomeOut:
    """Return student dashboard, profile, offered-subject topics from Container, and progress."""
    return _build_student_home(db, current_user)


@router.post("/student/progress", response_model=StudentHomeOut)
def update_topic_progress(
    payload: TopicProgressUpdateRequest,
    current_user: dict = Depends(get_current_user),
    db: Any = Depends(get_db),
) -> StudentHomeOut:
    """Update a student's mastery status on a topic in MongoDB and return refreshed home."""
    record_student_topic_progress(
        db=db,
        user_id=int(current_user["id"]),
        progression_id=payload.progression_id,
        status=payload.status,
        understanding_level=payload.understanding_level,
        quiz_score=payload.quiz_score,
        weakness_notes=payload.weakness_notes,
    )
    return _build_student_home(db, current_user)


@router.get("/student/digest", response_model=BackgroundDigestOut)
def get_student_digest(
    current_user: dict = Depends(get_current_user),
    db: Any = Depends(get_db),
) -> BackgroundDigestOut:
    """Build daily & Sunday study notification digest."""
    home = _build_student_home(db, current_user)
    today = date.today()
    weekday = today.weekday()
    is_sunday = weekday == 6
    week_num = home.weekly_topics[0].week_number if home.weekly_topics else 1
    class_label = home.profile.class_name or "Your Class"

    weekly_summary = "; ".join(f"{t.subject_name}: {t.topic_title}" for t in home.weekly_topics[:6])
    daily_summary = ", ".join(f"{t.subject_name}: {t.topic_title}" for t in home.today_topics[:4])
    day_name = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"][weekday]

    return BackgroundDigestOut(
        user_id=int(current_user["id"]),
        is_sunday=is_sunday,
        sunday_title=f"Sunday Roadmap • Week {week_num} ({class_label})",
        sunday_body=(
            f"Week {week_num} topics: {weekly_summary}."
            if weekly_summary
            else "Review your subjects in Kivora and prepare for the week ahead!"
        ),
        daily_title=f"{day_name} Study Plan • Week {week_num} ({class_label})",
        daily_body=(
            f"Today ({day_name}): {daily_summary}."
            if daily_summary
            else f"Open Kivora to study your scheduled topics for {day_name}."
        ),
        today_topics=home.today_topics,
        weekly_topics=home.weekly_topics,
    )


@router.get("/explore/topics", response_model=list[ProgressionOut])
def explore_topics(
    subsystem_id: Optional[int] = Query(default=None),
    class_id: Optional[int] = Query(default=None),
    subject_name: Optional[str] = Query(default=None),
    q: Optional[str] = Query(default=None),
    limit: int = Query(default=50, ge=1, le=500),
    current_user: dict = Depends(get_current_user),
    db: Any = Depends(get_db),
) -> list[ProgressionOut]:
    """Search topics from the Curriculum Container filtered by class/subject/query."""
    subs, clss = _lookup_maps(db)
    prog_map = _progress_map_for_user(db, int(current_user["id"]))

    if class_id:
        candidates = cc.load_class_topics(class_id)
    else:
        candidates = []
        for cid, cdoc in sorted(clss.items()):
            if subsystem_id and int(cdoc.get("subsystem_id") or 0) != subsystem_id:
                continue
            candidates.extend(cc.load_class_topics(cid))

    q_low = (q or "").strip().lower()
    subj_low = _clean_subject_name(subject_name or "").lower()
    results: list[ProgressionOut] = []
    for raw in candidates:
        if subsystem_id and int(raw.get("subsystem_id") or 0) != subsystem_id:
            continue
        cs = _clean_subject_name(str(raw.get("subject_name") or ""))
        if subj_low and cs.lower() != subj_low and subj_low not in cs.lower():
            continue
        if q_low:
            hay = f"{cs} {raw.get('topic_title', '')} {raw.get('subtopics', '')}".lower()
            if q_low not in hay:
                continue
        results.append(_to_progression_out(raw, subs, clss, prog_map))
        if len(results) >= limit:
            break
    return results


# ---------------------------------------------------------------------------
# ADMIN ENDPOINTS (Curriculum Container + MongoDB Users)
# ---------------------------------------------------------------------------

@router.get("/admin/dashboard", response_model=AdminDashboardOut)
def get_admin_dashboard(
    admin: dict = Depends(require_admin),
    db: Any = Depends(get_db),
) -> AdminDashboardOut:
    """Admin overview: counts from MongoDB + folders/topics from Curriculum Container."""
    subs, clss = _lookup_maps(db)
    students_count = db["users"].count_documents({"role": "student"})
    recent_docs = list(db["users"].find({"role": "student"}).sort("id", -1).limit(10))
    recent_students: list[dict] = []
    for u in recent_docs:
        uid = int(u["id"])
        prof = db["student_profiles"].find_one({"user_id": uid}) or {}
        cid = prof.get("class_id")
        sid = prof.get("subsystem_id")
        recent_students.append(
            {
                "id": uid,
                "full_name": u.get("full_name", ""),
                "email": u.get("email", ""),
                "is_active": bool(u.get("is_active", True)),
                "subsystem_name": (subs.get(int(sid)) or {}).get("name") if sid not in (None, "", "None") else None,
                "class_name": (clss.get(int(cid)) or {}).get("name") if cid not in (None, "", "None") else None,
                "questionnaire_completed": bool(prof.get("questionnaire_completed")),
                "created_at": str(u.get("created_at") or ""),
            }
        )

    manifest = cc.load_manifest()
    total_topics = int(manifest.get("total_topics") or 0)
    sample_topics = [_to_progression_out(t, subs, clss) for t in cc.list_all_topics(limit=120)]

    admin_out = UserOut(
        id=int(admin["id"]),
        full_name=str(admin["full_name"]),
        email=str(admin["email"]),
        role="admin",
        questionnaire_completed=True,
    )
    return AdminDashboardOut(
        admin=admin_out,
        subsystems_count=len(subs),
        classes_count=len(clss),
        students_count=students_count,
        progressions_count=total_topics,
        program_topics_count=total_topics,
        recent_students=recent_students,
        progressions=sample_topics,
        uploaded_folders=list(manifest.get("folders") or []),
    )


@router.post("/admin/progressions", response_model=ProgressionOut, status_code=201)
def create_official_progression(
    payload: ProgressionCreate,
    _admin: dict = Depends(require_admin),
    db: Any = Depends(get_db),
) -> ProgressionOut:
    """Add a manual topic to the Curriculum Container (NOT inside MongoDB)."""
    subs, clss = _lookup_maps(db)
    topic = cc.add_single_topic_to_container(
        {
            "subsystem_id": payload.subsystem_id,
            "subsystem_name": (subs.get(payload.subsystem_id) or {}).get("name", ""),
            "class_id": payload.class_id,
            "class_name": (clss.get(payload.class_id) or {}).get("name", ""),
            "subject_name": payload.subject_name.strip(),
            "topic_title": payload.topic_title.strip(),
            "subtopics": payload.subtopics or "",
            "week_number": payload.week_number,
            "start_date": payload.start_date.isoformat(),
            "end_date": payload.end_date.isoformat(),
            "study_days": payload.study_days or "Mon - Wed",
        }
    )
    return _to_progression_out(topic, subs, clss)


@router.patch("/admin/progressions/{progression_id}", response_model=ProgressionOut)
def update_official_progression(
    progression_id: int,
    payload: ProgressionUpdate,
    _admin: dict = Depends(require_admin),
    db: Any = Depends(get_db),
) -> ProgressionOut:
    """Edit a topic inside the Curriculum Container."""
    subs, clss = _lookup_maps(db)
    updates = {k: v for k, v in payload.model_dump().items() if v is not None}
    if "class_id" in updates and int(updates["class_id"]) in clss:
        updates["class_name"] = clss[int(updates["class_id"])]["name"]
    updated = cc.update_topic_in_container(
        progression_id, updates, class_id_hint=payload.class_id
    )
    if not updated:
        raise HTTPException(status_code=404, detail="Topic not found in container")
    return _to_progression_out(updated, subs, clss)


@router.delete("/admin/progressions/{progression_id}")
def delete_official_progression(
    progression_id: int,
    _admin: dict = Depends(require_admin),
) -> dict:
    """Totally remove a topic from the Curriculum Container."""
    removed = cc.delete_topic_from_container(progression_id)
    if not removed:
        raise HTTPException(status_code=404, detail="Topic not found in container")
    return {"ok": True, "deleted_id": progression_id}


@router.delete("/admin/folders/{folder_name:path}")
def delete_uploaded_folder(
    folder_name: str,
    _admin: dict = Depends(require_admin),
) -> dict:
    """Totally remove an uploaded folder and all of its topics from the Curriculum Container."""
    removed_count = cc.delete_folder_from_container(folder_name)
    return {"ok": True, "folder_name": folder_name, "removed_topics": removed_count}


def _match_class_id(text: str, clss: dict[int, dict]) -> tuple[int, int]:
    low = text.lower()
    patterns = [
        (r"upper\s*sixth|u\.?\s*6", 7, 1),
        (r"lower\s*sixth|l\.?\s*6", 6, 1),
        (r"form\s*5|f5\b", 5, 1),
        (r"form\s*4|f4\b", 4, 1),
        (r"form\s*3|f3\b", 3, 1),
        (r"form\s*2|f2\b", 2, 1),
        (r"form\s*1|f1\b", 1, 1),
        (r"terminale|\btle\b", 14, 2),
        (r"premi[eè]re|1[eè]re", 13, 2),
        (r"seconde|2nde|2nd\b", 12, 2),
        (r"troisi[eè]me|\b3[eè](?:me)?\b", 11, 2),
        (r"quatri[eè]me|\b4[eè](?:me)?\b", 10, 2),
        (r"cinqui[eè]me|\b5[eè](?:me)?\b", 9, 2),
        (r"sixi[eè]me|\b6[eè](?:me)?\b", 8, 2),
    ]
    for pat, cid, sid in patterns:
        if re.search(pat, low):
            return cid, sid
    for cid, cdoc in clss.items():
        if str(cdoc.get("name", "")).lower() in low:
            return cid, int(cdoc.get("subsystem_id") or 1)
    return 1, 1


def _parse_uploaded_file_rows(
    filename: str,
    raw_bytes: bytes,
    subs: dict[int, dict],
    clss: dict[int, dict],
) -> list[dict[str, Any]]:
    ext = os.path.splitext(filename.lower())[1]
    base_name = os.path.splitext(os.path.basename(filename))[0]
    default_cid, default_sid = _match_class_id(filename, clss)
    default_subj = _clean_subject_name(base_name) or "General"
    items: list[dict[str, Any]] = []

    def _add_row(subj: str, title: str, subtopics: str = "", week: int = 1, cid: int = default_cid, sid: int = default_sid, sdate: str = "", edate: str = "", days: str = "Mon - Fri"):
        t = str(title or "").strip()
        if len(t) < 2:
            return
        items.append(
            {
                "subsystem_id": sid,
                "subsystem_name": (subs.get(sid) or {}).get("name", ""),
                "class_id": cid,
                "class_name": (clss.get(cid) or {}).get("name", ""),
                "subject_name": _clean_subject_name(subj) or default_subj,
                "topic_title": t[:220],
                "subtopics": str(subtopics or "")[:500],
                "week_number": max(1, min(52, int(week or 1))),
                "start_date": sdate or date.today().isoformat(),
                "end_date": edate or (date.today() + timedelta(days=5)).isoformat(),
                "study_days": days or "Mon - Fri",
            }
        )

    if ext == ".zip":
        with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
            for info in zf.infolist():
                if info.is_dir() or info.filename.startswith("__MACOSX"):
                    continue
                items.extend(_parse_uploaded_file_rows(info.filename, zf.read(info), subs, clss))
        return items

    if ext == ".csv":
        text = raw_bytes.decode("utf-8-sig", errors="replace")
        reader = csv.DictReader(io.StringIO(text))
        for idx, row in enumerate(reader, start=1):
            norm = {(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}
            title = norm.get("topic_title") or norm.get("topic") or norm.get("chapter") or norm.get("lesson") or norm.get("title") or ""
            subj = norm.get("subject_name") or norm.get("subject") or norm.get("matiere") or default_subj
            cls_txt = norm.get("class_name") or norm.get("class") or norm.get("classe") or ""
            cid, sid = _match_class_id(cls_txt, clss) if cls_txt else (default_cid, default_sid)
            wk_raw = norm.get("week_number") or norm.get("week") or norm.get("semaine") or str((idx - 1) // 2 + 1)
            try:
                wk = int(re.sub(r"\D+", "", wk_raw) or "1")
            except Exception:
                wk = 1
            _add_row(
                subj=subj,
                title=title,
                subtopics=norm.get("subtopics") or norm.get("objectives") or "",
                week=wk,
                cid=cid,
                sid=sid,
                sdate=norm.get("start_date") or "",
                edate=norm.get("end_date") or "",
                days=norm.get("study_days") or "Mon - Fri",
            )
        return items

    if ext in (".xlsx", ".xls"):
        try:
            import openpyxl

            wb = openpyxl.load_workbook(io.BytesIO(raw_bytes), read_only=True, data_only=True)
            for sheet in wb.worksheets:
                rows = list(sheet.iter_rows(values_only=True))
                if not rows:
                    continue
                headers = [str(h or "").strip().lower() for h in rows[0]]
                for ridx, r in enumerate(rows[1:], start=1):
                    vals = [str(v or "").strip() for v in r]
                    if not any(vals):
                        continue
                    row_map = dict(zip(headers, vals))
                    title = row_map.get("topic_title") or row_map.get("topic") or row_map.get("chapter") or row_map.get("lesson") or next((v for v in vals if len(v) > 3), "")
                    subj = row_map.get("subject_name") or row_map.get("subject") or sheet.title or default_subj
                    cls_txt = row_map.get("class_name") or row_map.get("class") or ""
                    cid, sid = _match_class_id(cls_txt, clss) if cls_txt else (default_cid, default_sid)
                    wk = int(re.sub(r"\D+", "", row_map.get("week_number") or row_map.get("week") or str(ridx)) or "1")
                    _add_row(subj=subj, title=title, subtopics=row_map.get("subtopics") or "", week=wk, cid=cid, sid=sid)
        except Exception:
            pass
        return items

    if ext == ".pdf":
        try:
            from pypdf import PdfReader

            reader = PdfReader(io.BytesIO(raw_bytes))
            wk = 1
            for page in reader.pages[:40]:
                txt = page.extract_text() or ""
                for line in txt.splitlines():
                    ln = line.strip()
                    if 6 <= len(ln) <= 160 and re.match(r"^(chapter|unit|lesson|module|topic|chapitre|le[cç]on|s[eé]quence|tu\s*\d+|ua\s*\d+)", ln, re.IGNORECASE):
                        _add_row(subj=default_subj, title=ln, week=wk)
                        wk = min(36, wk + 1)
        except Exception:
            pass
        return items

    # Plain text fallback
    text = raw_bytes.decode("utf-8", errors="ignore")
    for idx, line in enumerate(text.splitlines(), start=1):
        ln = line.strip()
        if len(ln) >= 4:
            _add_row(subj=default_subj, title=ln, week=min(36, (idx - 1) // 2 + 1))
    return items


async def _handle_upload_files(files: list[UploadFile], db: Any) -> ProgressionUploadResult:
    subs, clss = _lookup_maps(db)
    all_items: list[dict[str, Any]] = []
    errors: list[str] = []
    folder_name = "Admin Upload"
    for uf in files:
        fname = uf.filename or "upload.csv"
        if "/" in fname:
            folder_name = fname.split("/", 1)[0].strip() or folder_name
        elif folder_name == "Admin Upload":
            folder_name = os.path.splitext(os.path.basename(fname))[0] or "Admin Upload"
        try:
            raw = await uf.read()
            parsed = _parse_uploaded_file_rows(fname, raw, subs, clss)
            all_items.extend(parsed)
        except Exception as exc:
            errors.append(f"{fname}: {exc}")

    if all_items:
        cc.upsert_folder_topics(
            folder_name=folder_name,
            files_count=len(files),
            items=all_items,
        )
    return ProgressionUploadResult(
        inserted_count=len(all_items),
        skipped_count=0,
        programs_inserted=len(all_items),
        progressions_inserted=len(all_items),
        errors=errors,
    )


@router.post("/admin/upload-curriculum", response_model=ProgressionUploadResult)
@router.post("/admin/upload-programs", response_model=ProgressionUploadResult)
@router.post("/admin/upload-progressions", response_model=ProgressionUploadResult)
async def upload_curriculum_files(
    files: list[UploadFile] = File(...),
    _admin: dict = Depends(require_admin),
    db: Any = Depends(get_db),
) -> ProgressionUploadResult:
    """Parse uploaded curriculum files and store them in the Curriculum Container (NOT DB)."""
    return await _handle_upload_files(files, db)


@router.get("/admin/template/program", response_class=PlainTextResponse)
def program_template() -> str:
    return (
        "class_name,subject_name,week_number,topic_title,subtopics\n"
        "Upper Sixth,Economics,1,Public Finance and Taxation,Direct and indirect taxes; Fiscal policy\n"
        "Tle,Mathématiques,1,Nombres Complexes,Forme algébrique; Module et argument\n"
    )


@router.get("/admin/template/progression", response_class=PlainTextResponse)
def progression_template() -> str:
    return (
        "class_name,subject_name,week_number,start_date,end_date,study_days,topic_title,subtopics\n"
        "Form 5,Physics,1,2026-09-07,2026-09-12,Mon - Wed,Kinematics and Motion Graphs,Velocity-time graphs; Acceleration\n"
    )


@router.get("/admin/users", response_model=list[AdminUserOut])
def get_admin_users(
    _admin: dict = Depends(require_admin),
    db: Any = Depends(get_db),
) -> list[AdminUserOut]:
    subs, clss = _lookup_maps(db)
    profs = {int(p["user_id"]): clean_doc(p) for p in db["student_profiles"].find() if p.get("user_id") is not None}
    out: list[AdminUserOut] = []
    for u in db["users"].find().sort("id", -1):
        uid = int(u["id"])
        p = profs.get(uid) or {}
        sid = int(p["subsystem_id"]) if p.get("subsystem_id") not in (None, "", "None") else None
        cid = int(p["class_id"]) if p.get("class_id") not in (None, "", "None") else None
        out.append(
            AdminUserOut(
                id=uid,
                full_name=str(u.get("full_name") or ""),
                email=str(u.get("email") or ""),
                role=str(u.get("role") or "student"),
                is_active=bool(u.get("is_active", True)),
                subsystem_id=sid,
                subsystem_name=(subs.get(sid) or {}).get("name") if sid else None,
                class_id=cid,
                class_name=(clss.get(cid) or {}).get("name") if cid else None,
                questionnaire_completed=bool(p.get("questionnaire_completed")),
                created_at=str(u.get("created_at") or ""),
            )
        )
    return out


@router.post("/admin/users", response_model=AdminUserOut, status_code=201)
def create_admin_user(
    payload: AdminUserCreate,
    _admin: dict = Depends(require_admin),
    db: Any = Depends(get_db),
) -> AdminUserOut:
    email = payload.email.strip().lower()
    if db["users"].find_one({"email": email}):
        raise HTTPException(status_code=409, detail="Email is already registered")
    uid = next_seq(db, "users", "id")
    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    db["users"].insert_one(
        {
            "id": uid,
            "full_name": payload.full_name.strip(),
            "email": email,
            "password_hash": hash_password(payload.password),
            "role": payload.role,
            "is_active": True,
            "created_at": now_str,
        }
    )
    if payload.role == "student":
        db["student_profiles"].insert_one(
            {
                "user_id": uid,
                "subsystem_id": payload.subsystem_id,
                "class_id": payload.class_id,
                "questionnaire_completed": bool(payload.subsystem_id and payload.class_id),
                "subjects_json": "[]",
                "difficult_subjects_json": "[]",
                "hobbies_json": "[]",
                "daily_goal_minutes": 60,
                "reminder_hour": 18,
                "reminder_minute": 0,
                "updated_at": now_str,
            }
        )
    subs, clss = _lookup_maps(db)
    return AdminUserOut(
        id=uid,
        full_name=payload.full_name.strip(),
        email=email,
        role=payload.role,
        is_active=True,
        subsystem_id=payload.subsystem_id,
        subsystem_name=(subs.get(payload.subsystem_id) or {}).get("name") if payload.subsystem_id else None,
        class_id=payload.class_id,
        class_name=(clss.get(payload.class_id) or {}).get("name") if payload.class_id else None,
        questionnaire_completed=bool(payload.subsystem_id and payload.class_id),
        created_at=now_str,
    )


@router.patch("/admin/users/{user_id}/status", response_model=AdminUserOut)
def update_user_status(
    user_id: int,
    payload: AdminUserStatusUpdate,
    _admin: dict = Depends(require_admin),
    db: Any = Depends(get_db),
) -> AdminUserOut:
    u = clean_doc(db["users"].find_one({"id": int(user_id)}))
    if not u:
        raise HTTPException(status_code=404, detail="User not found")
    db["users"].update_one({"id": int(user_id)}, {"$set": {"is_active": bool(payload.is_active)}})
    return AdminUserOut(
        id=int(user_id),
        full_name=str(u["full_name"]),
        email=str(u["email"]),
        role=str(u["role"]),
        is_active=bool(payload.is_active),
        created_at=str(u.get("created_at") or ""),
    )


@router.delete("/admin/users/{user_id}")
def delete_admin_user(
    user_id: int,
    admin: dict = Depends(require_admin),
    db: Any = Depends(get_db),
) -> dict:
    if int(user_id) == int(admin["id"]):
        raise HTTPException(status_code=400, detail="Cannot delete your own admin account")
    res = db["users"].delete_one({"id": int(user_id)})
    if res.deleted_count == 0:
        raise HTTPException(status_code=404, detail="User not found")
    db["student_profiles"].delete_many({"user_id": int(user_id)})
    db["student_topic_progress"].delete_many({"user_id": int(user_id)})
    db["ai_interactions"].delete_many({"user_id": int(user_id)})
    return {"ok": True, "deleted_user_id": user_id}
