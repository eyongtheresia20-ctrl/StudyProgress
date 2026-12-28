"""
=============================================================================
FILE: curriculum_container.py
PURPOSE: System File Container for Kivora Programs & Progressions
=============================================================================
Stores ALL Admin-uploaded programs & topics in a structured system container
(`backend/storage/curriculum_container/`) instead of database tables:
  - manifest.json                  : active folders, counts, next_id
  - classes/class_<class_id>.json  : complete topic list per class
  - folders/<slug>_meta.json       : per-folder summary metadata

Guarantees:
  - ADD    : stores uploaded/manual topics cleanly in the container (not DB).
  - CHANGE : replaces folder contents or updates exact topic in place.
  - REMOVE : totally removes folder/topic from every class file & manifest.
=============================================================================
"""

from __future__ import annotations

import datetime
import json
import re
from collections import defaultdict
from pathlib import Path
from typing import Any, Optional

CONTAINER_DIR = Path(__file__).resolve().parents[2] / "storage" / "curriculum_container"


def _now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def slugify_folder(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", (name or "curriculum").strip().lower()).strip("_")
    return s or "curriculum"


def _manifest_path() -> Path:
    return CONTAINER_DIR / "manifest.json"


def _class_path(class_id: int) -> Path:
    return CONTAINER_DIR / "classes" / f"class_{class_id}.json"


def _folder_meta_path(slug: str) -> Path:
    return CONTAINER_DIR / "folders" / f"{slug}_meta.json"


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def load_manifest() -> dict[str, Any]:
    p = _manifest_path()
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {
        "version": 1,
        "updated_at": _now_iso(),
        "next_id": 1,
        "total_topics": 0,
        "class_counts": {},
        "folders": [],
    }


def save_manifest(manifest: dict[str, Any]) -> None:
    manifest["updated_at"] = _now_iso()
    _write_json(_manifest_path(), manifest)


def load_class_topics(class_id: int) -> list[dict[str, Any]]:
    p = _class_path(class_id)
    if not p.exists():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        topics = data.get("topics") if isinstance(data, dict) else []
        return list(topics) if isinstance(topics, list) else []
    except Exception:
        return []


def _save_class_topics(class_id: int, class_name: str, topics: list[dict[str, Any]]) -> None:
    p = _class_path(class_id)
    if not topics:
        if p.exists():
            p.unlink()
        return
    _write_json(
        p,
        {
            "class_id": class_id,
            "class_name": class_name,
            "updated_at": _now_iso(),
            "topics": topics,
        },
    )


def get_class_subjects(class_id: int) -> list[str]:
    topics = load_class_topics(class_id)
    seen: set[str] = set()
    out: list[str] = []
    for t in topics:
        s = str(t.get("subject_name") or "").strip()
        if s and s.lower() not in seen:
            seen.add(s.lower())
            out.append(s)
    out.sort()
    return out


def get_topic_by_id(topic_id: int, class_id_hint: Optional[int] = None) -> Optional[dict[str, Any]]:
    if class_id_hint:
        for t in load_class_topics(class_id_hint):
            if int(t.get("id") or 0) == topic_id:
                return t
    classes_dir = CONTAINER_DIR / "classes"
    if not classes_dir.exists():
        return None
    for f in sorted(classes_dir.glob("class_*.json")):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
            for t in data.get("topics") or []:
                if int(t.get("id") or 0) == topic_id:
                    return t
        except Exception:
            continue
    return None


def upsert_folder_topics(
    *,
    folder_name: str,
    files_count: int,
    items: list[dict[str, Any]],
) -> dict[str, Any]:
    """
    Add or replace a folder's topics inside the Curriculum Container.
    If the same folder already exists, its previous entries are cleanly replaced.
    """
    manifest = load_manifest()
    slug = slugify_folder(folder_name)
    next_id = int(manifest.get("next_id") or 1)
    class_counts: dict[str, int] = dict(manifest.get("class_counts") or {})

    # Find any previous class_ids touched by this folder so old entries are cleanly replaced
    prev_folder = next(
        (f for f in manifest.get("folders") or [] if f.get("slug") == slug or f.get("folder_name") == folder_name),
        None,
    )
    affected_classes: set[int] = set(int(c) for c in (prev_folder or {}).get("class_ids") or [])

    grouped_new: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for raw in items:
        cid = int(raw["class_id"])
        affected_classes.add(cid)
        tid = int(raw.get("id") or next_id)
        if tid >= next_id:
            next_id = tid + 1
        grouped_new[cid].append(
            {
                "id": tid,
                "folder_slug": slug,
                "folder_name": folder_name,
                "subsystem_id": int(raw["subsystem_id"]),
                "subsystem_name": str(raw.get("subsystem_name") or ""),
                "class_id": cid,
                "class_name": str(raw.get("class_name") or ""),
                "subject_name": str(raw.get("subject_name") or "").strip(),
                "topic_title": str(raw.get("topic_title") or "").strip(),
                "subtopics": str(raw.get("subtopics") or ""),
                "week_number": int(raw.get("week_number") or 1),
                "start_date": str(raw.get("start_date") or ""),
                "end_date": str(raw.get("end_date") or ""),
                "study_days": str(raw.get("study_days") or ""),
            }
        )

    for cid in sorted(affected_classes):
        existing = load_class_topics(cid)
        kept = [
            t for t in existing
            if t.get("folder_slug") != slug and t.get("folder_name") != folder_name
        ]
        new_for_class = grouped_new.get(cid, [])
        merged = kept + new_for_class
        cls_name = (
            new_for_class[0]["class_name"]
            if new_for_class
            else (kept[0].get("class_name", "") if kept else "")
        )
        _save_class_topics(cid, cls_name, merged)
        if merged:
            class_counts[str(cid)] = len(merged)
        else:
            class_counts.pop(str(cid), None)

    now_iso = _now_iso()
    new_class_ids = sorted(grouped_new.keys())
    folders = [
        f for f in (manifest.get("folders") or [])
        if f.get("slug") != slug and f.get("folder_name") != folder_name
    ]
    folders.insert(
        0,
        {
            "folder_name": folder_name,
            "slug": slug,
            "files_count": files_count,
            "topics_added": len(items),
            "class_ids": new_class_ids,
            "last_uploaded_at": now_iso,
        },
    )

    _write_json(
        _folder_meta_path(slug),
        {
            "folder_name": folder_name,
            "slug": slug,
            "files_count": files_count,
            "topics_count": len(items),
            "class_ids": new_class_ids,
            "updated_at": now_iso,
        },
    )

    manifest["next_id"] = next_id
    manifest["class_counts"] = class_counts
    manifest["total_topics"] = sum(int(v) for v in class_counts.values())
    manifest["folders"] = folders
    save_manifest(manifest)

    return {
        "folder_name": folder_name,
        "slug": slug,
        "topics_stored": len(items),
        "total_topics": manifest["total_topics"],
    }


def update_topic_in_container(
    topic_id: int,
    updates: dict[str, Any],
    class_id_hint: Optional[int] = None,
) -> Optional[dict[str, Any]]:
    """Edit an existing topic in place inside the Curriculum Container."""
    manifest = load_manifest()
    class_counts: dict[str, int] = dict(manifest.get("class_counts") or {})
    classes_dir = CONTAINER_DIR / "classes"
    if not classes_dir.exists():
        return None

    candidate_files = []
    if class_id_hint and _class_path(class_id_hint).exists():
        candidate_files.append(_class_path(class_id_hint))
    for f in sorted(classes_dir.glob("class_*.json")):
        if f not in candidate_files:
            candidate_files.append(f)

    for cf in candidate_files:
        data = json.loads(cf.read_text(encoding="utf-8"))
        topics = data.get("topics") or []
        for idx, t in enumerate(topics):
            if int(t.get("id") or 0) == topic_id:
                old_cid = int(t.get("class_id") or data.get("class_id") or 0)
                updated = {**t, **{k: v for k, v in updates.items() if v is not None}}
                new_cid = int(updated.get("class_id") or old_cid)
                if new_cid == old_cid:
                    topics[idx] = updated
                    _save_class_topics(old_cid, str(data.get("class_name") or ""), topics)
                else:
                    topics.pop(idx)
                    _save_class_topics(old_cid, str(data.get("class_name") or ""), topics)
                    dest = load_class_topics(new_cid)
                    dest.append(updated)
                    _save_class_topics(new_cid, str(updated.get("class_name") or ""), dest)
                    if topics:
                        class_counts[str(old_cid)] = len(topics)
                    else:
                        class_counts.pop(str(old_cid), None)
                    class_counts[str(new_cid)] = len(dest)
                    manifest["class_counts"] = class_counts
                    manifest["total_topics"] = sum(int(v) for v in class_counts.values())
                save_manifest(manifest)
                return updated
    return None


def delete_topic_from_container(topic_id: int, class_id_hint: Optional[int] = None) -> bool:
    """Totally remove a single topic from the Curriculum Container."""
    manifest = load_manifest()
    class_counts: dict[str, int] = dict(manifest.get("class_counts") or {})
    classes_dir = CONTAINER_DIR / "classes"
    if not classes_dir.exists():
        return False

    for cf in sorted(classes_dir.glob("class_*.json")):
        data = json.loads(cf.read_text(encoding="utf-8"))
        topics = data.get("topics") or []
        cid = int(data.get("class_id") or 0)
        new_topics = [t for t in topics if int(t.get("id") or 0) != topic_id]
        if len(new_topics) != len(topics):
            _save_class_topics(cid, str(data.get("class_name") or ""), new_topics)
            if new_topics:
                class_counts[str(cid)] = len(new_topics)
            else:
                class_counts.pop(str(cid), None)
            manifest["class_counts"] = class_counts
            manifest["total_topics"] = sum(int(v) for v in class_counts.values())
            save_manifest(manifest)
            return True
    return False


def delete_folder_from_container(folder_name: str) -> int:
    """Totally remove a folder and ALL of its topics from the Curriculum Container."""
    manifest = load_manifest()
    slug = slugify_folder(folder_name)
    class_counts: dict[str, int] = dict(manifest.get("class_counts") or {})
    removed_total = 0

    classes_dir = CONTAINER_DIR / "classes"
    if classes_dir.exists():
        for cf in sorted(classes_dir.glob("class_*.json")):
            data = json.loads(cf.read_text(encoding="utf-8"))
            cid = int(data.get("class_id") or 0)
            topics = data.get("topics") or []
            kept = [
                t for t in topics
                if t.get("folder_slug") != slug
                and str(t.get("folder_name") or "").strip().lower() != folder_name.strip().lower()
            ]
            diff = len(topics) - len(kept)
            if diff > 0:
                removed_total += diff
                _save_class_topics(cid, str(data.get("class_name") or ""), kept)
                if kept:
                    class_counts[str(cid)] = len(kept)
                else:
                    class_counts.pop(str(cid), None)

    meta_file = _folder_meta_path(slug)
    if meta_file.exists():
        meta_file.unlink()

    manifest["folders"] = [
        f for f in (manifest.get("folders") or [])
        if f.get("slug") != slug
        and str(f.get("folder_name") or "").strip().lower() != folder_name.strip().lower()
    ]
    manifest["class_counts"] = class_counts
    manifest["total_topics"] = sum(int(v) for v in class_counts.values())
    save_manifest(manifest)
    return removed_total
