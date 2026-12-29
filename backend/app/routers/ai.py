"""
=============================================================================
FILE: ai.py
PURPOSE: 100% MongoDB + Curriculum Container + Gemini AI Tutor Router
=============================================================================
Provides:
  - /ai/ask             : Hint-First (Guided) & Direct Explain chat + safety
  - /ai/ask-multimodal  : Photo / Audio question answering via Gemini
  - /ai/summarize       : Textbook-grade Cameroon GCE/BAC chapter notes +
                          2020-Present past exam question + marking scheme +
                          Google/Wikipedia/YouTube links + visual simulation
  - /ai/quiz            : Interactive MCQs + Cameroon Exam Mode questions
  - /ai/grade-quiz      : Auto-grading + MongoDB student_topic_progress update
  - /ai/transcribe      : Native Android voice audio transcription
  - /ai/translate       : EN <-> FR text translation
  - /ai/translate-quiz  : EN <-> FR quiz translation
  - /ai/history         : List / delete / clear `ai_interactions` in MongoDB
  - /ai/flag            : Student answer quality flagging
=============================================================================
"""

from __future__ import annotations

import base64
import json
import logging
import re
import urllib.parse
from datetime import datetime, timezone
from typing import Any, Optional

import httpx
from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, UploadFile
from pydantic import BaseModel, Field

from app.config import get_settings
from app.database import clean_doc, get_db, next_seq
from app.routers.curriculum import _fetch_profile, record_student_topic_progress
from app.schemas import (
    AiAskRequest,
    AiFeedbackFlagRequest,
    AiHistoryItemOut,
    AiResponseOut,
    AiTopicActionRequest,
    AiTranscribeOut,
    AiTranslateOut,
    AiTranslateRequest,
    QuizQuestion,
    SimulationData,
    SimulationStep,
)
from app.services import curriculum_container as cc
from app.services.auth_service import get_current_user
from app.services.web_research import research_topic_online

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/ai", tags=["ai_tutor"])

_CANDIDATE_MODELS = (
    "gemini-flash-lite-latest",
    "gemini-2.5-flash-lite",
    "gemini-2.0-flash",
    "gemini-flash-latest",
)

_MIME_BY_EXT = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".mp3": "audio/mp3",
    ".wav": "audio/wav",
    ".m4a": "audio/mp4",
    ".aac": "audio/aac",
    ".ogg": "audio/ogg",
    ".webm": "audio/webm",
}

_SAFETY_PATTERNS = [
    (
        "self_harm",
        re.compile(r"\b(kill myself|suicide|hurt myself|end my life|me tuer|me suicider)\b", re.IGNORECASE),
        "I care about your safety. Please talk right away to a trusted adult, parent, school counselor, or teacher—you don't have to face this alone.",
        "Ta sécurité compte énormément. Parle tout de suite à un adulte de confiance, un parent, un enseignant ou un conseiller scolaire—tu n'es pas seul(e).",
    ),
    (
        "violence",
        re.compile(r"\b(how to make a bomb|make explosives|build a gun|fabriquer une bombe)\b", re.IGNORECASE),
        "I cannot help with weapons or dangerous materials. I'm here to help you succeed in your secondary school subjects!",
        "Je ne peux pas aider avec des armes ou des substances dangereuses. Je suis là pour t'aider dans tes matières scolaires !",
    ),
]


class AiGradeQuizRequest(BaseModel):
    progression_id: Optional[int] = None
    subject_name: Optional[str] = None
    topic_title: Optional[str] = None
    quiz: list[QuizQuestion]
    typed_answers: dict[str, Any] = Field(default_factory=dict)
    note: str = ""


class AiTranslateQuizRequest(BaseModel):
    quiz: list[QuizQuestion]
    target_language: str = "en"


def _check_safety(text: str, is_fr: bool) -> Optional[str]:
    for _cat, pat, msg_en, msg_fr in _SAFETY_PATTERNS:
        if pat.search(text or ""):
            return msg_fr if is_fr else msg_en
    return None


def _clean_search_topic(raw: str) -> str:
    s = re.sub(r"\b(TU|UA|UE|Lesson|Le[cç]on|Module|Unit|Week|Semaine|Ch(?:apter)?)\s*\d+\s*[:\.\)\-–—]*\s*", " ", raw or "", flags=re.IGNORECASE)
    s = re.sub(r"[—–\-:|()]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s or (raw or "").strip()


def _exam_board_info(class_name: str, is_fr: bool) -> tuple[str, str]:
    c = (class_name or "").lower()
    if is_fr or any(k in c for k in ("6e", "5e", "4e", "3e", "2nde", "1ère", "1ere", "tle", "terminale")):
        if any(k in c for k in ("tle", "terminale")):
            return "Baccalauréat Camerounais (OBC)", "Baccalauréat"
        if any(k in c for k in ("1ère", "1ere", "premi")):
            return "Probatoire Camerounais (OBC)", "Probatoire"
        return "BEPC / Programme MINESEC Cameroun", "BEPC"
    if any(k in c for k in ("sixth", "a-level", "upper", "lower")):
        return "Cameroon GCE Advanced Level (A-Level)", "GCE A-Level"
    return "Cameroon GCE Ordinary Level (O-Level)", "GCE O-Level"


def _build_reference_links(subject: str, topic: str, class_name: str, is_fr: bool) -> list[dict[str, str]]:
    clean_t = _clean_search_topic(topic)
    board_full, board_short = _exam_board_info(class_name, is_fr)
    q_past = urllib.parse.quote_plus(f"Cameroon {board_short} {subject} {clean_t} past questions 2020 2021 2022 2023 2024 2025")
    q_notes = urllib.parse.quote_plus(f"{board_short} {subject} {clean_t} revision notes explanation")
    q_yt = urllib.parse.quote_plus(f"{subject} {clean_t} {board_short} explanation")
    wiki_host = "fr.wikipedia.org" if is_fr else "en.wikipedia.org"
    q_wiki = urllib.parse.quote_plus(f"{clean_t} {subject}")

    if is_fr:
        return [
            {
                "title": f"Sujets d'examens {board_short} (2020–2026) : {clean_t} · Google",
                "url": f"https://www.google.com/search?q={q_past}",
                "source": "Google",
            },
            {
                "title": f"Encyclopédie & définitions : {clean_t} · Wikipédia",
                "url": f"https://{wiki_host}/w/index.php?search={q_wiki}",
                "source": "Wikipédia",
            },
            {
                "title": f"Cours complet & fiches de révision : {clean_t} · Google",
                "url": f"https://www.google.com/search?q={q_notes}",
                "source": "Google",
            },
            {
                "title": f"Explications vidéo : {clean_t} · YouTube",
                "url": f"https://www.youtube.com/results?search_query={q_yt}",
                "source": "YouTube",
            },
        ]
    return [
        {
            "title": f"{board_full} Past Questions (2020–2026): {clean_t} · Google",
            "url": f"https://www.google.com/search?q={q_past}",
            "source": "Google",
        },
        {
            "title": f"Reference Article & Definitions: {clean_t} · Wikipedia",
            "url": f"https://{wiki_host}/w/index.php?search={q_wiki}",
            "source": "Wikipedia",
        },
        {
            "title": f"Revision Notes & Worked Examples: {clean_t} · Google",
            "url": f"https://www.google.com/search?q={q_notes}",
            "source": "Google",
        },
        {
            "title": f"Video Explanations: {clean_t} · YouTube",
            "url": f"https://www.youtube.com/results?search_query={q_yt}",
            "source": "YouTube",
        },
    ]


def _build_simulation(topic: str, subject: str, is_fr: bool) -> SimulationData:
    clean_t = _clean_search_topic(topic)
    if is_fr:
        return SimulationData(
            title=f"Simulation visuelle : {clean_t}",
            learning_style_focus="Apprentissage visuel étape par étape",
            scenario=f"Observation interactive de « {clean_t} » en {subject}.",
            steps=[
                SimulationStep(step_number=1, title="1. Concept clé", action=f"Identifier les éléments fondamentaux de {clean_t}.", outcome="Définitions maîtrisées."),
                SimulationStep(step_number=2, title="2. Mécanisme & Formules", action="Relier les variables, causes et conséquences.", outcome="Compréhension complète."),
                SimulationStep(step_number=3, title="3. Application Examen", action="Appliquer sur un cas concret camerounais / sujet d'examen.", outcome="Prêt pour l'évaluation."),
            ],
            key_takeaway=f"Maîtrise progressive de {clean_t} pour l'examen officiel.",
        )
    return SimulationData(
        title=f"Visual Walkthrough: {clean_t}",
        learning_style_focus="Step-by-step interactive model",
        scenario=f"Interactive breakdown of {clean_t} in {subject}.",
        steps=[
            SimulationStep(step_number=1, title="1. Core Foundation", action=f"Identify the key definitions and principles of {clean_t}.", outcome="Clear conceptual base."),
            SimulationStep(step_number=2, title="2. Mechanism & Formulas", action="Trace how each component interacts step by step.", outcome="Deep understanding."),
            SimulationStep(step_number=3, title="3. Exam Application", action="Apply to a Cameroon GCE-style scenario and check marking points.", outcome="Exam-ready mastery."),
        ],
        key_takeaway=f"Structured mastery of {clean_t} aligned to Cameroon GCE standards.",
    )


def _call_gemini(
    parts: list[dict[str, Any]],
    *,
    system_instruction: str = "",
    temperature: float = 0.4,
    max_output_tokens: int = 2048,
    response_mime_type: Optional[str] = None,
) -> tuple[str, str]:
    settings = get_settings()
    api_key = settings.gemini_api_key.strip()
    if not api_key:
        raise HTTPException(status_code=503, detail="GEMINI_API_KEY is not configured on the server.")

    models: list[str] = []
    if settings.gemini_model.strip():
        models.append(settings.gemini_model.strip())
    for m in _CANDIDATE_MODELS:
        if m not in models:
            models.append(m)

    gen_cfg: dict[str, Any] = {
        "temperature": temperature,
        "maxOutputTokens": max_output_tokens,
    }
    if response_mime_type:
        gen_cfg["responseMimeType"] = response_mime_type

    payload: dict[str, Any] = {
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": gen_cfg,
    }
    if system_instruction.strip():
        payload["systemInstruction"] = {"parts": [{"text": system_instruction.strip()}]}

    last_err = "Gemini request failed"
    with httpx.Client(timeout=httpx.Timeout(45.0, connect=10.0)) as client:
        for model in models:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
            try:
                res = client.post(url, json=payload)
                if res.status_code == 200:
                    data = res.json()
                    cands = data.get("candidates") or []
                    if cands:
                        out_parts = (cands[0].get("content") or {}).get("parts") or []
                        text = "".join(str(p.get("text") or "") for p in out_parts).strip()
                        if text:
                            return text, model
                last_err = f"{model} HTTP {res.status_code}: {res.text[:220]}"
                logger.warning("Gemini model fallback: %s", last_err)
            except Exception as exc:
                last_err = f"{model} error: {exc}"
                logger.warning("Gemini request error: %s", last_err)

    raise HTTPException(status_code=502, detail=f"AI service temporarily unavailable ({last_err})")


def _resolve_topic(
    progression_id: Optional[int],
    subject_name: Optional[str],
    topic_title: Optional[str],
    class_id_hint: Optional[int] = None,
) -> dict[str, Any]:
    if progression_id:
        found = cc.get_topic_by_id(progression_id, class_id_hint=class_id_hint)
        if found:
            return found
    return {
        "id": progression_id,
        "subject_name": subject_name or "General Study",
        "topic_title": topic_title or subject_name or "General Topic",
        "subtopics": "",
        "class_name": "",
    }


def _save_interaction(
    db: Any,
    *,
    user_id: int,
    progression_id: Optional[int],
    interaction_type: str,
    prompt: str,
    response: str,
) -> int:
    iid = next_seq(db, "ai_interactions", "id")
    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    db["ai_interactions"].insert_one(
        {
            "id": iid,
            "user_id": int(user_id),
            "progression_id": int(progression_id) if progression_id else None,
            "interaction_type": interaction_type,
            "prompt": (prompt or "")[:4000],
            "response": (response or "")[:30000],
            "created_at": now_str,
        }
    )
    return iid


def _is_fr_request(x_app_language: Optional[str], subsystem_id: Optional[int]) -> bool:
    if x_app_language and x_app_language.lower().startswith("fr"):
        return True
    if x_app_language and x_app_language.lower().startswith("en"):
        return False
    return subsystem_id == 2


@router.post("/ask", response_model=AiResponseOut)
def ask_tutor(
    payload: AiAskRequest,
    x_app_language: Optional[str] = Header(default=None),
    current_user: dict = Depends(get_current_user),
    db: Any = Depends(get_db),
) -> AiResponseOut:
    uid = int(current_user["id"])
    profile = _fetch_profile(db, uid)
    is_fr = _is_fr_request(x_app_language, profile.subsystem_id)

    safety = _check_safety(payload.question, is_fr)
    if safety:
        return AiResponseOut(
            interaction_type="chat",
            content=safety,
            model_used="safety-guardrail",
            tutor_mode=payload.tutor_mode,
            safety_flagged=True,
        )

    topic = _resolve_topic(payload.progression_id, payload.subject_name, payload.topic_title, profile.class_id)
    board_full, _ = _exam_board_info(profile.class_name or "", is_fr)
    lang_label = "French" if is_fr else "English"

    if payload.tutor_mode == "guided":
        mode_rule = (
            "HINT-FIRST GUIDED TUTOR MODE: Give a clear conceptual hint, break the problem into the first 1-2 steps, "
            "and ask the student one checking question so they think actively before seeing the full final answer. "
            "If the student explicitly asks for the full solution or says they are stuck, give the full step-by-step solution."
        )
    else:
        mode_rule = "DIRECT EXPLAIN MODE: Give a clear, thorough, step-by-step explanation right away with worked examples."

    sys_inst = (
        f"You are Kivora, a warm, expert secondary school tutor for Cameroon ({board_full}). "
        f"Student name: {current_user.get('full_name', 'Student')}. Class: {profile.class_name or 'Secondary School'}. "
        f"Reply in {lang_label}. {mode_rule} "
        "Never fabricate textbook page numbers or quotes. Use clean Markdown headings, bullet points, and clear step-by-step equations."
    )

    history_lines = []
    for turn in (payload.conversation_history or [])[-8:]:
        role = "Student" if turn.get("role") == "user" else "Kivora"
        history_lines.append(f"{role}: {turn.get('text', '')}")
    history_block = ("\nPrevious conversation:\n" + "\n".join(history_lines) + "\n\n") if history_lines else ""

    ctx_line = f"Subject: {topic['subject_name']} | Topic: {topic['topic_title']}\n" if (payload.progression_id or payload.topic_title) else ""

    online_dossier = ""
    online_sources: list[dict[str, str]] = []
    if payload.progression_id or payload.topic_title:
        try:
            online_dossier, online_sources = research_topic_online(
                subject_name=str(topic.get("subject_name") or ""),
                topic_title=str(topic.get("topic_title") or payload.question[:80]),
                class_name=profile.class_name or "",
                subtopics=str(topic.get("subtopics") or ""),
                is_fr=is_fr,
            )
        except Exception:
            pass

    source_block = (
        f"\nRETRIEVED ONLINE SOURCES (ground your explanation in these sources and cite them as [Source 1], [Source 2], etc.; do not fabricate facts):\n{online_dossier[:7000]}\n\n"
        if online_dossier
        else ""
    )
    user_prompt = f"{ctx_line}{source_block}{history_block}Student question: {payload.question}"

    answer, model = _call_gemini(
        [{"text": user_prompt}],
        system_instruction=sys_inst,
        temperature=0.35,
        max_output_tokens=2400,
    )
    _save_interaction(
        db,
        user_id=uid,
        progression_id=payload.progression_id,
        interaction_type="chat",
        prompt=payload.question,
        response=answer,
    )
    return AiResponseOut(
        interaction_type="chat",
        content=answer,
        model_used=model,
        sources=online_sources[:4],
        tutor_mode=payload.tutor_mode,
    )


@router.post("/ask-multimodal", response_model=AiResponseOut)
async def ask_tutor_multimodal(
    question: str = Form(default=""),
    progression_id: Optional[int] = Form(default=None),
    subject_name: Optional[str] = Form(default=None),
    topic_title: Optional[str] = Form(default=None),
    tutor_mode: str = Form(default="guided"),
    files: list[UploadFile] = File(default=[]),
    x_app_language: Optional[str] = Header(default=None),
    current_user: dict = Depends(get_current_user),
    db: Any = Depends(get_db),
) -> AiResponseOut:
    uid = int(current_user["id"])
    profile = _fetch_profile(db, uid)
    is_fr = _is_fr_request(x_app_language, profile.subsystem_id)
    lang_label = "French" if is_fr else "English"

    parts: list[dict[str, Any]] = []
    prompt_text = question.strip() or (
        "Analyse l'image ou l'audio joint et explique étape par étape." if is_fr else "Analyze the attached image or audio and explain step by step."
    )
    parts.append({"text": prompt_text})

    for uf in files:
        raw = await uf.read()
        ext = "." + (uf.filename or "").lower().rsplit(".", 1)[-1] if "." in (uf.filename or "") else ""
        mime = (uf.content_type or "").split(";")[0].strip()
        if not mime.startswith(("image/", "audio/")):
            mime = _MIME_BY_EXT.get(ext, "image/jpeg")
        parts.append({"inlineData": {"mimeType": mime, "data": base64.b64encode(raw).decode("ascii")}})

    sys_inst = (
        f"You are Kivora, a Cameroon secondary school tutor for {profile.class_name or 'Secondary School'}. "
        f"Reply in {lang_label}. Read any handwritten/printed problem or spoken voice question accurately and guide the student clearly step by step."
    )
    answer, model = _call_gemini(parts, system_instruction=sys_inst, temperature=0.4, max_output_tokens=2400)
    _save_interaction(
        db,
        user_id=uid,
        progression_id=progression_id,
        interaction_type="chat",
        prompt=prompt_text,
        response=answer,
    )
    return AiResponseOut(
        interaction_type="chat",
        content=answer,
        model_used=model,
        tutor_mode=tutor_mode,
    )


@router.post("/summarize", response_model=AiResponseOut)
def summarize_topic(
    payload: AiTopicActionRequest,
    x_app_language: Optional[str] = Header(default=None),
    current_user: dict = Depends(get_current_user),
    db: Any = Depends(get_db),
) -> AiResponseOut:
    """Search multiple real online sources and compile cited GCE / BAC study notes."""
    uid = int(current_user["id"])
    profile = _fetch_profile(db, uid)
    is_fr = _is_fr_request(x_app_language, profile.subsystem_id)
    topic = _resolve_topic(payload.progression_id, payload.subject_name, payload.topic_title, profile.class_id)
    subject = str(topic.get("subject_name") or "General")
    title = str(topic.get("topic_title") or "Topic")
    subtopics = str(topic.get("subtopics") or "")
    class_name = str(profile.class_name or topic.get("class_name") or "Secondary School")
    board_full, board_short = _exam_board_info(class_name, is_fr)

    # 1. Live multi-source web retrieval (Wikipedia, Wikibooks, Wikiversity, educational web pages)
    online_dossier, researched_sources = research_topic_online(
        subject_name=subject,
        topic_title=title,
        class_name=class_name,
        subtopics=subtopics,
        is_fr=is_fr,
    )
    sources = researched_sources if researched_sources else _build_reference_links(subject, title, class_name, is_fr)

    if is_fr:
        sys_inst = (
            f"Tu es rédacteur pédagogique officiel pour le Cameroun ({board_full}, MINESEC/OBC). "
            "RÈGLE STRICTE : N'INVENTE PAS le cours de mémoire. Compile, organise et synthétise un COURS COMPLET "
            "en t'appuyant DIRECTEMENT sur les sources en ligne récupérées ci-dessous ([Source 1], [Source 2], ...). "
            "Cite explicitement les sources dans chaque section ([Source 1], [Source 2]) afin que l'élève sache d'où vient chaque information. "
            "N'invente jamais de fausses références, fausses citations ou faux numéros de page. "
            "Pour la question d'examen (Section 7), si un vrai sujet officiel (2020–2025) figure dans les sources récupérées, utilise-le ; "
            "sinon, étiquette clairement l'exercice comme « Sujet d'entraînement type " + board_short + " (basé sur les sources consultées) » et renvoie l'élève vers le lien Google des annales officielles ci-dessous."
        )
        prompt = f"""Compile un cours COMPLET et structuré ({board_full}) pour la classe de **{class_name}** à partir des sources en ligne ci-dessous.
Matière : **{subject}**
Chapitre / Leçon : **{title}**
{f'Sous-thèmes du programme : {subtopics}' if subtopics else ''}

=== SOURCES EN LIGNE RÉCUPÉRÉES (DIFFÉRENTS SITES) ===
{online_dossier[:12000] if online_dossier else "(Aucune page directe n'a pu être extraite ; explique clairement ce qui est connu avec certitude et invite l'élève à consulter les liens de recherche ci-dessous.)"}
=== FIN DES SOURCES ===

Structure OBLIGATOIRE (avec citations [Source 1], [Source 2], ... dans le texte) :
## 1. Objectifs pédagogiques & Place dans le programme ({board_short})
## 2. Définitions fondamentales & Concepts clés (tirés des sources consultées)
## 3. Développement détaillé du cours (synthèse multi-sources, formules, tableaux comparatifs en Markdown, citations [Source X])
## 4. Exemples résolus étape par étape & Applications au Cameroun
## 5. Pièges classiques & Conseils d'examen ({board_short})
## 6. Fiche de révision rapide (l'essentiel à mémoriser)
## 7. Question type {board_short} (2020–2025 / Entraînement officiel) & Corrigé avec barème détaillé
"""
    else:
        sys_inst = (
            f"You are an official Educational Research Compiler for Cameroon ({board_full}). "
            "STRICT RULE: DO NOT make up notes from memory. Compile, synthesize, and organize COMPLETE textbook-standard study notes "
            "DIRECTLY from the real online sources retrieved below ([Source 1], [Source 2], [Source 3], ...). "
            "Cite the retrieved sources inline ([Source 1], [Source 2]) in every section so the student can verify every point against the real links below. "
            "Never fabricate URLs, textbook page numbers, or fake quotes. "
            "For Section 7 (Exam Question), if an authentic 2020–2025 past question appears in the retrieved sources, present it verbatim with its source; "
            f"otherwise clearly label it as a '{board_short}-Standard Practice Question (based on the retrieved online notes)' and remind the student to check the real Google Past Questions (2020–2026) link below."
        )
        prompt = f"""Compile COMPLETE, well-structured study notes ({board_full}) for **{class_name}** strictly synthesized from the multiple online sources retrieved below.
Subject: **{subject}**
Chapter / Topic: **{title}**
{f'Official syllabus subtopics: {subtopics}' if subtopics else ''}

=== RETRIEVED ONLINE SOURCES (MULTIPLE WEBSITES) ===
{online_dossier[:12000] if online_dossier else "(No direct web extract could be fetched right now; provide only verified core syllabus facts and direct the student to the Google/Wikipedia/YouTube links below.)"}
=== END OF RETRIEVED SOURCES ===

MANDATORY STRUCTURE (include inline citations like [Source 1], [Source 2] throughout):
## 1. Syllabus Objectives & Exam Focus ({board_short})
## 2. Core Definitions & Foundational Concepts (from retrieved sources)
## 3. In-Depth Multi-Source Study Notes (principles, formulas, mechanisms, Markdown comparison tables, citing [Source 1], [Source 2], ...)
## 4. Step-by-Step Worked Examples & Cameroon Context Applications
## 5. Common Student Mistakes & Examiner Tips
## 6. Quick Revision Sheet (key terms & formulas to memorize)
## 7. {board_short} Exam Practice Question (2020–2025 Style) & Full Marking Scheme
"""

    content, model = _call_gemini(
        [{"text": prompt}],
        system_instruction=sys_inst,
        temperature=0.25,
        max_output_tokens=8192,
    )
    sim = _build_simulation(title, subject, is_fr)

    _save_interaction(
        db,
        user_id=uid,
        progression_id=payload.progression_id,
        interaction_type="summary",
        prompt=title,
        response=content,
    )
    if payload.progression_id:
        record_student_topic_progress(db, uid, payload.progression_id, status="in_progress", understanding_level="partial")

    return AiResponseOut(
        interaction_type="summary",
        content=content,
        model_used=model,
        sources=sources,
        video_suggestions=[s for s in sources if s.get("source") == "YouTube"],
        simulation=sim,
        progress_updated=bool(payload.progression_id),
    )


@router.post("/quiz", response_model=AiResponseOut)
def generate_quiz(
    payload: AiTopicActionRequest,
    x_app_language: Optional[str] = Header(default=None),
    current_user: dict = Depends(get_current_user),
    db: Any = Depends(get_db),
) -> AiResponseOut:
    uid = int(current_user["id"])
    profile = _fetch_profile(db, uid)
    is_fr = _is_fr_request(x_app_language, profile.subsystem_id)
    topic = _resolve_topic(payload.progression_id, payload.subject_name, payload.topic_title, profile.class_id)
    subject = str(topic.get("subject_name") or "General")
    title = str(topic.get("topic_title") or "Topic")
    class_name = str(profile.class_name or topic.get("class_name") or "Secondary School")
    board_full, _ = _exam_board_info(class_name, is_fr)
    lang_label = "French" if is_fr else "English"

    exam_clause = (
        "CAMEROON EXAM MODE: Mix Paper 1 MCQs and Paper 2 structured short_answer/essay questions with realistic marks (2-6 marks) and expected_points."
        if payload.exam_mode
        else "Create clear multiple-choice questions (`question_type`: 'mcq') with 4 distinct options (A, B, C, D) and thorough explanations."
    )

    prompt = (
        f"Generate {payload.num_questions} {board_full} quiz questions in {lang_label} for {class_name} — {subject}: {title}. "
        f"{exam_clause}\n"
        "Return ONLY valid JSON array of objects with keys: "
        '[{"question": str, "question_type": "mcq"|"short_answer"|"essay", "options": [str,str,str,str], "correct_index": int, "marks": int, "expected_points": [str], "explanation": str}]'
    )
    raw, model = _call_gemini(
        [{"text": prompt}],
        temperature=0.35,
        max_output_tokens=3000,
        response_mime_type="application/json",
    )

    quiz_items: list[QuizQuestion] = []
    try:
        cleaned = re.sub(r"^```(?:json)?|```$", "", raw.strip(), flags=re.MULTILINE).strip()
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict) and "questions" in parsed:
            parsed = parsed["questions"]
        for q in parsed if isinstance(parsed, list) else []:
            qtype = str(q.get("question_type") or "mcq")
            if qtype not in ("mcq", "short_answer", "essay"):
                qtype = "mcq"
            opts = [str(o) for o in (q.get("options") or [])]
            cidx = int(q.get("correct_index") or 0)
            if opts and not (0 <= cidx < len(opts)):
                cidx = 0
            quiz_items.append(
                QuizQuestion(
                    question=str(q.get("question") or ""),
                    question_type=qtype,  # type: ignore[arg-type]
                    options=opts,
                    correct_index=cidx,
                    marks=max(1, int(q.get("marks") or 1)),
                    expected_points=[str(p) for p in (q.get("expected_points") or [])],
                    explanation=str(q.get("explanation") or ""),
                )
            )
    except Exception as exc:
        logger.warning("Quiz JSON parse fallback: %s", exc)

    summary_text = (
        f"Quiz généré ({len(quiz_items)} questions) sur **{title}**."
        if is_fr
        else f"Generated {len(quiz_items)} quiz questions on **{title}**."
    )
    _save_interaction(
        db,
        user_id=uid,
        progression_id=payload.progression_id,
        interaction_type="quiz",
        prompt=f"Quiz: {title}",
        response=summary_text,
    )
    return AiResponseOut(
        interaction_type="quiz",
        content=summary_text,
        model_used=model,
        quiz=quiz_items,
    )


@router.post("/grade-quiz", response_model=AiResponseOut)
def grade_quiz(
    payload: AiGradeQuizRequest,
    x_app_language: Optional[str] = Header(default=None),
    current_user: dict = Depends(get_current_user),
    db: Any = Depends(get_db),
) -> AiResponseOut:
    uid = int(current_user["id"])
    profile = _fetch_profile(db, uid)
    is_fr = _is_fr_request(x_app_language, profile.subsystem_id)

    total_marks = 0
    earned_marks = 0
    feedback_lines: list[str] = []

    for idx, q in enumerate(payload.quiz):
        ans = payload.typed_answers.get(str(idx))
        total_marks += q.marks
        if q.question_type == "mcq" and q.options:
            try:
                chosen = int(ans) if ans is not None else -1
            except Exception:
                chosen = -1
            if chosen == q.correct_index:
                earned_marks += q.marks
                feedback_lines.append(f"**Q{idx + 1}: ✅ Correct ({q.marks}/{q.marks})** — {q.explanation}")
            else:
                right_opt = q.options[q.correct_index] if 0 <= q.correct_index < len(q.options) else ""
                feedback_lines.append(
                    f"**Q{idx + 1}: ❌ Incorrect (0/{q.marks})** — Correct answer: *{right_opt}*. {q.explanation}"
                )
        else:
            ans_str = str(ans or "").strip()
            if len(ans_str) >= 15:
                earned_marks += max(1, q.marks // 2)
                feedback_lines.append(f"**Q{idx + 1}: ✍️ Reviewed** — Key expected points: {', '.join(q.expected_points) or q.explanation}")
            else:
                feedback_lines.append(f"**Q{idx + 1}: ⚠️ Incomplete** — Expected points: {', '.join(q.expected_points) or q.explanation}")

    pct = int(round((earned_marks / max(1, total_marks)) * 100))
    score_summary = f"{earned_marks}/{total_marks} ({pct}%)"
    status = "understood" if pct >= 70 else "needs_revision"
    level = "full" if pct >= 70 else ("partial" if pct >= 40 else "none")

    if payload.progression_id:
        record_student_topic_progress(
            db,
            uid,
            payload.progression_id,
            status=status,
            understanding_level=level,
            quiz_score=pct,
        )

    header = f"### Score : {score_summary}\n\n" if is_fr else f"### Quiz Score: {score_summary}\n\n"
    content = header + "\n\n".join(feedback_lines)
    _save_interaction(
        db,
        user_id=uid,
        progression_id=payload.progression_id,
        interaction_type="check",
        prompt=f"Quiz submission ({payload.topic_title or ''})",
        response=content,
    )
    return AiResponseOut(
        interaction_type="check",
        content=content,
        model_used="kivora-grader",
        score_summary=score_summary,
        progress_updated=bool(payload.progression_id),
    )


@router.post("/transcribe", response_model=AiTranscribeOut)
async def transcribe_audio(
    audio: UploadFile = File(...),
    language: str = Form(default="en"),
    _current_user: dict = Depends(get_current_user),
) -> AiTranscribeOut:
    raw = await audio.read()
    if not raw:
        raise HTTPException(status_code=400, detail="Empty audio recording")
    ext = "." + (audio.filename or "").lower().rsplit(".", 1)[-1] if "." in (audio.filename or "") else ".m4a"
    mime = (audio.content_type or "").split(";")[0].strip()
    if not mime.startswith("audio/"):
        mime = _MIME_BY_EXT.get(ext, "audio/mp4")

    lang_hint = "French" if language.lower().startswith("fr") else "English"
    text, model = _call_gemini(
        [
            {"text": f"Transcribe this student voice recording accurately in {lang_hint}. Return ONLY the spoken text with no extra commentary."},
            {"inlineData": {"mimeType": mime, "data": base64.b64encode(raw).decode("ascii")}},
        ],
        temperature=0.1,
        max_output_tokens=512,
    )
    return AiTranscribeOut(text=text.strip(), model_used=model)


@router.post("/translate", response_model=AiTranslateOut)
def translate_text(
    payload: AiTranslateRequest,
    _current_user: dict = Depends(get_current_user),
) -> AiTranslateOut:
    target = "French" if payload.target_language.lower().startswith("fr") else "English"
    translated, model = _call_gemini(
        [{"text": f"Translate the following educational text accurately into {target}, preserving all Markdown formatting, equations, and scientific terminology:\n\n{payload.text}"}],
        temperature=0.2,
        max_output_tokens=8192,
    )
    return AiTranslateOut(translated_text=translated, target_language=payload.target_language, model_used=model)


@router.post("/translate-quiz", response_model=list[QuizQuestion])
def translate_quiz(
    payload: AiTranslateQuizRequest,
    _current_user: dict = Depends(get_current_user),
) -> list[QuizQuestion]:
    target = "French" if payload.target_language.lower().startswith("fr") else "English"
    raw_json = json.dumps([q.model_dump() for q in payload.quiz], ensure_ascii=False)
    translated, _ = _call_gemini(
        [{"text": f"Translate the text fields of this JSON quiz array into {target}, keeping the exact JSON structure, indices, and marks:\n{raw_json}"}],
        temperature=0.2,
        max_output_tokens=3000,
        response_mime_type="application/json",
    )
    try:
        cleaned = re.sub(r"^```(?:json)?|```$", "", translated.strip(), flags=re.MULTILINE).strip()
        parsed = json.loads(cleaned)
        return [QuizQuestion(**q) for q in parsed]
    except Exception:
        return payload.quiz


@router.get("/history", response_model=list[AiHistoryItemOut])
def get_ai_history(
    limit: int = 60,
    current_user: dict = Depends(get_current_user),
    db: Any = Depends(get_db),
) -> list[AiHistoryItemOut]:
    uid = int(current_user["id"])
    docs = list(db["ai_interactions"].find({"user_id": uid}).sort("id", -1).limit(max(1, min(200, limit))))
    out: list[AiHistoryItemOut] = []
    for d in docs:
        pid = d.get("progression_id")
        pid_int = int(pid) if pid not in (None, "", "None") else None
        created_raw = d.get("created_at")
        if isinstance(created_raw, datetime):
            created_dt = created_raw
        else:
            try:
                created_dt = datetime.fromisoformat(str(created_raw).replace("Z", "+00:00"))
            except Exception:
                created_dt = datetime.now(timezone.utc)
        itype = str(d.get("interaction_type") or "chat")
        if itype not in ("chat", "quiz", "summary", "simulation", "check"):
            itype = "chat"
        out.append(
            AiHistoryItemOut(
                id=int(d.get("id") or 0),
                progression_id=pid_int,
                interaction_type=itype,  # type: ignore[arg-type]
                prompt=str(d.get("prompt") or ""),
                response=str(d.get("response") or ""),
                created_at=created_dt,
            )
        )
    return out


@router.delete("/history/{interaction_id}")
def delete_ai_history_item(
    interaction_id: int,
    current_user: dict = Depends(get_current_user),
    db: Any = Depends(get_db),
) -> dict:
    db["ai_interactions"].delete_one({"id": int(interaction_id), "user_id": int(current_user["id"])})
    return {"ok": True}


@router.delete("/history")
def clear_ai_history(
    current_user: dict = Depends(get_current_user),
    db: Any = Depends(get_db),
) -> dict:
    db["ai_interactions"].delete_many({"user_id": int(current_user["id"])})
    return {"ok": True}


@router.post("/flag")
def flag_ai_answer(
    payload: AiFeedbackFlagRequest,
    current_user: dict = Depends(get_current_user),
) -> dict:
    """Log student quality report without creating extra database collections."""
    logger.warning(
        "AI_FLAG user=%s prog=%s reason=%s comment=%s",
        current_user.get("id"),
        payload.progression_id,
        payload.reason,
        payload.comment,
    )
    return {"ok": True, "status": "received"}
