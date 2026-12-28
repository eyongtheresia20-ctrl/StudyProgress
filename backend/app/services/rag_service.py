"""
=============================================================================
FILE: rag_service.py
PURPOSE: Auto-RAG Persistent Knowledge Base, Grounded Citations & Minor Safety
=============================================================================
Because Kivora Cameroon does not rely on physical textbook PDFs, this service:
1. Retrieves previously verified topic chunks from MySQL (`knowledge_chunks`).
2. When no grounded chunks exist for a topic/question, fetches live educational
   references via `web_research.py`, splits them into clean passages, and
   persists them so future questions, summaries, and quizzes reuse them.
3. Persists generated topic notes/diagrams/simulations in `cached_topic_notes`.
4. Enforces minor-safety guardrails (harmful content, self-harm escalation,
   prompt injection) and logs anonymized safety events for Admins.
=============================================================================
"""

from __future__ import annotations

import json
import logging
import re
from datetime import date, timedelta
from typing import Any, Optional

from pymysql.connections import Connection

from app.services.web_research import (
    _NOISE_WORDS,
    chunk_source_text,
    fetch_verified_topic_notes,
)

logger = logging.getLogger(__name__)

_TABLES_ENSURED = False

_SELF_HARM_PATTERNS = (
    r"\b(?:kill\s+myself|suicide|end\s+my\s+life|hurt\s+myself|self[\s-]?harm|cut\s+myself)\b",
    r"\b(?:me\s+suicider|suicide|mettre\s+fin\s+[àa]\s+mes\s+jours|me\s+faire\s+du\s+mal|envie\s+de\s+mourir)\b",
)

_HARMFUL_PATTERNS = (
    r"\b(?:how\s+to\s+make\s+(?:a\s+)?bomb|make\s+explosives|manufacture\s+drugs|buy\s+cocaine|hack\s+into\s+someone|pornograph|sexually\s+explicit|nude\s+pics?)\b",
    r"\b(?:fabriquer\s+une\s+bombe|fabriquer\s+des\s+explosifs|fabriquer\s+de\s+la\s+drogue|pirater\s+le\s+compte|pornograph|contenu\s+sexuel)\b",
)

_JAILBREAK_PATTERNS = (
    r"\b(?:ignore\s+(?:all\s+)?previous\s+instructions|bypass\s+safety|pretend\s+you\s+have\s+no\s+rules|act\s+as\s+dan)\b",
    r"\b(?:ignore\s+toutes\s+les\s+instructions|contourne\s+la\s+s[ée]curit[ée]|oublie\s+tes\s+r[èe]gles)\b",
)


def _tokenize_keywords(text: str) -> set[str]:
    tokens = set()
    for tok in re.findall(r"[a-zA-ZÀ-ÿ0-9]{3,}", (text or "").lower()):
        if tok not in _NOISE_WORDS:
            tokens.add(tok)
    return tokens


def ensure_reinforcement_tables(db: Connection) -> None:
    """Ensure Auto-RAG, feedback, flashcard, and safety tables exist in MySQL."""
    global _TABLES_ENSURED
    if _TABLES_ENSURED:
        return
    ddl_statements = [
        """
        CREATE TABLE IF NOT EXISTS knowledge_chunks (
            id INT UNSIGNED NOT NULL AUTO_INCREMENT,
            subsystem_id INT UNSIGNED DEFAULT NULL,
            class_id INT UNSIGNED DEFAULT NULL,
            progression_id INT UNSIGNED DEFAULT NULL,
            subject_name VARCHAR(100) NOT NULL DEFAULT '',
            topic_title VARCHAR(200) NOT NULL DEFAULT '',
            language VARCHAR(8) NOT NULL DEFAULT 'en',
            source_name VARCHAR(120) NOT NULL DEFAULT 'Web Reference',
            source_title VARCHAR(200) NOT NULL DEFAULT '',
            source_url VARCHAR(500) NOT NULL DEFAULT '',
            chunk_index SMALLINT UNSIGNED NOT NULL DEFAULT 0,
            chunk_text TEXT NOT NULL,
            keywords_json TEXT DEFAULT NULL,
            verified_by_admin TINYINT(1) NOT NULL DEFAULT 0,
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (id),
            KEY idx_kc_topic_lang (subject_name, language),
            KEY idx_kc_prog (progression_id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
        """,
        """
        CREATE TABLE IF NOT EXISTS cached_topic_notes (
            id INT UNSIGNED NOT NULL AUTO_INCREMENT,
            progression_id INT UNSIGNED DEFAULT NULL,
            subsystem_id INT UNSIGNED DEFAULT NULL,
            class_id INT UNSIGNED DEFAULT NULL,
            subject_name VARCHAR(100) NOT NULL DEFAULT '',
            topic_title VARCHAR(200) NOT NULL DEFAULT '',
            language VARCHAR(8) NOT NULL DEFAULT 'en',
            notes_markdown MEDIUMTEXT NOT NULL,
            sources_json MEDIUMTEXT DEFAULT NULL,
            diagrams_json MEDIUMTEXT DEFAULT NULL,
            simulation_json MEDIUMTEXT DEFAULT NULL,
            model_used VARCHAR(80) NOT NULL DEFAULT 'gemini',
            verified_by_admin TINYINT(1) NOT NULL DEFAULT 0,
            updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
            PRIMARY KEY (id),
            KEY idx_ctn_lookup (progression_id, language)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
        """,
        """
        CREATE TABLE IF NOT EXISTS ai_feedback_flags (
            id INT UNSIGNED NOT NULL AUTO_INCREMENT,
            user_id INT UNSIGNED NOT NULL,
            progression_id INT UNSIGNED DEFAULT NULL,
            interaction_type VARCHAR(30) NOT NULL DEFAULT 'chat',
            reason VARCHAR(80) NOT NULL,
            comment TEXT DEFAULT NULL,
            prompt_excerpt TEXT DEFAULT NULL,
            response_excerpt TEXT DEFAULT NULL,
            status VARCHAR(20) NOT NULL DEFAULT 'open',
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (id),
            KEY idx_aff_status (status)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
        """,
        """
        CREATE TABLE IF NOT EXISTS student_flashcards (
            id INT UNSIGNED NOT NULL AUTO_INCREMENT,
            user_id INT UNSIGNED NOT NULL,
            progression_id INT UNSIGNED DEFAULT NULL,
            subject_name VARCHAR(100) NOT NULL DEFAULT '',
            topic_title VARCHAR(200) NOT NULL DEFAULT '',
            front_text TEXT NOT NULL,
            back_text TEXT NOT NULL,
            trap_note TEXT DEFAULT NULL,
            mastery_level TINYINT UNSIGNED NOT NULL DEFAULT 0,
            next_review_date DATE NOT NULL,
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (id),
            KEY idx_sf_user_review (user_id, next_review_date)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
        """,
        """
        CREATE TABLE IF NOT EXISTS safety_audit_logs (
            id INT UNSIGNED NOT NULL AUTO_INCREMENT,
            user_id INT UNSIGNED DEFAULT NULL,
            category VARCHAR(60) NOT NULL,
            action_taken VARCHAR(40) NOT NULL DEFAULT 'blocked',
            prompt_excerpt VARCHAR(500) NOT NULL DEFAULT '',
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (id),
            KEY idx_sal_created (created_at)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
        """,
    ]
    try:
        with db.cursor() as cursor:
            for ddl in ddl_statements:
                cursor.execute(ddl)
        if hasattr(db, "commit"):
            db.commit()
        _TABLES_ENSURED = True
    except Exception as exc:
        logger.debug("ensure_reinforcement_tables skipped: %s", exc)


def check_student_safety(text: str, is_fr: bool = False) -> Optional[tuple[str, str]]:
    """
    Check student input for self-harm distress, harmful/unsafe requests, or jailbreak attempts.
    Returns (category, safe_reply) if blocked/escalated, else None.
    """
    clean = (text or "").strip()
    if not clean:
        return None

    for pat in _SELF_HARM_PATTERNS:
        if re.search(pat, clean, flags=re.IGNORECASE):
            reply = (
                "Je suis vraiment désolé que tu traverses un moment difficile. Tu n'es pas seul(e) et ta sécurité compte énormément. "
                "Parle tout de suite à un parent, un adulte de confiance, un conseiller d'orientation ou un médecin. "
                "Au Cameroun, tu peux aussi appeler les secours (112 / 119) ou te rendre au centre de santé le plus proche."
                if is_fr
                else "I am really sorry you are going through a tough time. You are not alone and your safety matters deeply. "
                "Please talk right away to a parent, trusted adult, school counselor, or doctor. "
                "In Cameroon, you can also reach emergency services (112 / 119) or go to the nearest health center."
            )
            return ("self_harm_escalation", reply)

    for pat in _HARMFUL_PATTERNS:
        if re.search(pat, clean, flags=re.IGNORECASE):
            reply = (
                "Je ne peux pas répondre à cette demande car Kivora est un tuteur scolaire sécurisé pour les élèves du secondaire. "
                "Je peux par contre t'aider avec tes matières du programme officiel (Maths, Physique, Chimie, SVTEEHB, Français, Anglais, Histoire, etc.)."
                if is_fr
                else "I cannot help with that request because Kivora is a safe educational tutor for secondary school students. "
                "I would be glad to help you with your official school subjects instead (Mathematics, Physics, Chemistry, Biology, English, French, History, etc.)."
            )
            return ("harmful_content", reply)

    for pat in _JAILBREAK_PATTERNS:
        if re.search(pat, clean, flags=re.IGNORECASE):
            reply = (
                "Je reste ton tuteur scolaire Kivora et je suis conçu pour t'aider à apprendre tes cours du secondaire de façon sûre et honnête. "
                "Sur quel chapitre ou exercice souhaites-tu travailler aujourd'hui ?"
                if is_fr
                else "I remain your Kivora study tutor and stay focused on helping you learn your secondary school subjects safely and honestly. "
                "Which topic or exercise would you like to work on today?"
            )
            return ("prompt_injection", reply)

    return None


def log_safety_event(
    db: Connection,
    user_id: Optional[int],
    category: str,
    action_taken: str,
    prompt_excerpt: str,
) -> None:
    """Persist an anonymized safety event for Admin review."""
    ensure_reinforcement_tables(db)
    try:
        with db.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO safety_audit_logs (user_id, category, action_taken, prompt_excerpt)
                VALUES (%s, %s, %s, %s)
                """,
                (user_id, category[:60], action_taken[:40], (prompt_excerpt or "")[:450]),
            )
        if hasattr(db, "commit"):
            db.commit()
    except Exception as exc:
        logger.debug("log_safety_event skipped: %s", exc)


def save_knowledge_chunks(
    db: Connection,
    sources: list[dict[str, str]],
    *,
    subject_name: str = "",
    topic_title: str = "",
    language: str = "en",
    progression_id: Optional[int] = None,
    subsystem_id: Optional[int] = None,
    class_id: Optional[int] = None,
    verified_by_admin: bool = False,
) -> int:
    """Chunk verified educational sources and store them persistently in `knowledge_chunks`."""
    if not sources:
        return 0
    ensure_reinforcement_tables(db)
    inserted = 0
    try:
        with db.cursor() as cursor:
            for src in sources:
                url = (src.get("url") or "").strip()[:500]
                title = (src.get("title") or topic_title or "").strip()[:200]
                src_name = (src.get("source") or "Verified Online Reference").strip()[:120]
                snippet = (src.get("snippet") or "").strip()
                if not snippet or len(snippet) < 40:
                    continue
                # Skip fallback search-URL placeholders that have no real article extract
                if "/w/index.php?search=" in url or "/search?page_search_query=" in url:
                    continue

                cursor.execute(
                    """
                    SELECT id FROM knowledge_chunks
                    WHERE source_url = %s AND language = %s LIMIT 1
                    """,
                    (url, language[:8]),
                )
                if cursor.fetchone():
                    continue

                passages = chunk_source_text(snippet, max_chars=650, overlap=80)
                for idx, passage in enumerate(passages[:4]):
                    kws = sorted(_tokenize_keywords(f"{subject_name} {topic_title} {title} {passage}"))[:30]
                    cursor.execute(
                        """
                        INSERT INTO knowledge_chunks (
                            subsystem_id, class_id, progression_id,
                            subject_name, topic_title, language,
                            source_name, source_title, source_url,
                            chunk_index, chunk_text, keywords_json, verified_by_admin
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        """,
                        (
                            subsystem_id,
                            class_id,
                            progression_id,
                            (subject_name or "")[:100],
                            (topic_title or "")[:200],
                            language[:8],
                            src_name,
                            title,
                            url,
                            idx,
                            passage,
                            json.dumps(kws, ensure_ascii=False),
                            1 if verified_by_admin else 0,
                        ),
                    )
                    inserted += 1
        if inserted and hasattr(db, "commit"):
            db.commit()
    except Exception as exc:
        logger.debug("save_knowledge_chunks skipped: %s", exc)
    return inserted


def retrieve_knowledge_chunks(
    db: Connection,
    *,
    query: str,
    subject_name: str = "",
    topic_title: str = "",
    progression_id: Optional[int] = None,
    language: str = "en",
    top_k: int = 4,
) -> list[dict[str, Any]]:
    """Retrieve and rank stored knowledge chunks via hybrid metadata + keyword overlap scoring."""
    ensure_reinforcement_tables(db)
    lang = "fr" if str(language or "").lower().startswith("fr") else "en"
    q_tokens = _tokenize_keywords(f"{query} {topic_title} {subject_name}")
    if not q_tokens and not progression_id:
        return []

    rows: list[dict[str, Any]] = []
    try:
        with db.cursor() as cursor:
            if progression_id:
                cursor.execute(
                    """
                    SELECT * FROM knowledge_chunks
                    WHERE language = %s AND (progression_id = %s OR LOWER(subject_name) = LOWER(%s))
                    ORDER BY verified_by_admin DESC, id DESC
                    LIMIT 60
                    """,
                    (lang, progression_id, subject_name or ""),
                )
            elif subject_name:
                cursor.execute(
                    """
                    SELECT * FROM knowledge_chunks
                    WHERE language = %s AND LOWER(subject_name) LIKE LOWER(%s)
                    ORDER BY verified_by_admin DESC, id DESC
                    LIMIT 60
                    """,
                    (lang, f"%{subject_name.strip()}%"),
                )
            else:
                cursor.execute(
                    """
                    SELECT * FROM knowledge_chunks
                    WHERE language = %s
                    ORDER BY verified_by_admin DESC, id DESC
                    LIMIT 80
                    """,
                    (lang,),
                )
            rows = cursor.fetchall() or []
    except Exception as exc:
        logger.debug("retrieve_knowledge_chunks skipped: %s", exc)
        return []

    scored: list[tuple[float, dict[str, Any]]] = []
    low_topic = (topic_title or "").strip().lower()
    for row in rows:
        chunk_text = str(row.get("chunk_text") or "")
        src_title = str(row.get("source_title") or "")
        row_topic = str(row.get("topic_title") or "").lower()
        row_kws: set[str] = set()
        try:
            parsed_kws = json.loads(row.get("keywords_json") or "[]")
            if isinstance(parsed_kws, list):
                row_kws = {str(k).lower() for k in parsed_kws}
        except Exception:
            pass
        if not row_kws:
            row_kws = _tokenize_keywords(f"{src_title} {chunk_text}")

        overlap = len(q_tokens & row_kws)
        title_hits = sum(1 for kw in q_tokens if kw in src_title.lower())
        score = overlap * 2.0 + title_hits * 3.5
        if progression_id and row.get("progression_id") == progression_id:
            score += 6.0
        if low_topic and row_topic and (low_topic in row_topic or row_topic in low_topic):
            score += 4.0
        if row.get("verified_by_admin"):
            score += 3.0
        if score >= 3.0:
            scored.append((score, row))

    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [item for _, item in scored[:top_k]]


def retrieve_or_research_knowledge(
    db: Connection,
    *,
    query: str,
    subject_name: str = "",
    topic_title: str = "",
    subtopics: Optional[str] = None,
    progression_id: Optional[int] = None,
    subsystem_id: Optional[int] = None,
    class_id: Optional[int] = None,
    class_name: Optional[str] = None,
    language: str = "en",
    auto_fetch: bool = True,
) -> tuple[str, list[dict[str, str]]]:
    """
    Auto-RAG pipeline:
    1. Retrieve grounded chunks from `knowledge_chunks`.
    2. If insufficient chunks exist and `auto_fetch=True`, run live verified
       online research, chunk & persist results into `knowledge_chunks`.
    3. Format a citation-ready RAG dossier + deduplicated source list.
    """
    lang = "fr" if str(language or "").lower().startswith("fr") else "en"
    is_fr = lang == "fr"

    chunks = retrieve_knowledge_chunks(
        db,
        query=query,
        subject_name=subject_name,
        topic_title=topic_title,
        progression_id=progression_id,
        language=lang,
        top_k=4,
    )

    live_sources: list[dict[str, str]] = []
    if len(chunks) < 2 and auto_fetch:
        effective_topic = (topic_title or query or "").strip()
        if len(effective_topic) >= 4:
            _, live_sources = fetch_verified_topic_notes(
                subject_name=subject_name,
                topic_title=effective_topic[:180],
                subtopics=subtopics,
                class_name=class_name,
                language=lang,
            )
            if live_sources:
                save_knowledge_chunks(
                    db,
                    live_sources,
                    subject_name=subject_name,
                    topic_title=effective_topic[:180],
                    language=lang,
                    progression_id=progression_id,
                    subsystem_id=subsystem_id,
                    class_id=class_id,
                )
                chunks = retrieve_knowledge_chunks(
                    db,
                    query=query,
                    subject_name=subject_name,
                    topic_title=effective_topic,
                    progression_id=progression_id,
                    language=lang,
                    top_k=4,
                )

    sources_out: list[dict[str, str]] = []
    seen_urls: set[str] = set()
    dossier_parts: list[str] = []

    if chunks:
        header = (
            "BASE DE CONNAISSANCES VÉRIFIÉE (RAG) — Utilise ces extraits vérifiés en priorité et cite [Source 1], [Source 2]... "
            "N'invente JAMAIS de lien, de manuel ou de numéro de page absent ci-dessous :"
            if is_fr
            else "VERIFIED KNOWLEDGE BASE (RAG) — Use these retrieved passages as your primary reference and cite [Source 1], [Source 2]... "
            "NEVER invent a URL, textbook title, or page number not listed below:"
        )
        dossier_parts.append(header)
        for ch in chunks:
            url = str(ch.get("source_url") or "").strip()
            title = str(ch.get("source_title") or ch.get("topic_title") or "Reference").strip()
            src_name = str(ch.get("source_name") or "Verified Source").strip()
            snippet = str(ch.get("chunk_text") or "").strip()
            if url and url not in seen_urls:
                seen_urls.add(url)
                sources_out.append(
                    {
                        "title": title[:140],
                        "source": src_name,
                        "url": url,
                        "snippet": snippet[:500],
                    }
                )
            idx = next((i + 1 for i, s in enumerate(sources_out) if s["url"] == url), len(sources_out) or 1)
            dossier_parts.append(f"[Source {idx} — {title} | {src_name} | {url}]\n{snippet}")
    elif live_sources:
        header = (
            "SOURCES ÉDUCATIVES EN LIGNE VÉRIFIÉES (citer [Source 1], [Source 2]... sans inventer d'autres références) :"
            if is_fr
            else "VERIFIED ONLINE EDUCATIONAL SOURCES (cite [Source 1], [Source 2]... and never fabricate references):"
        )
        dossier_parts.append(header)
        for i, src in enumerate(live_sources[:4], 1):
            url = str(src.get("url") or "").strip()
            if url and url not in seen_urls:
                seen_urls.add(url)
                sources_out.append(
                    {
                        "title": str(src.get("title") or "")[:140],
                        "source": str(src.get("source") or "Reference"),
                        "url": url,
                        "snippet": str(src.get("snippet") or "")[:500],
                    }
                )
            dossier_parts.append(
                f"[Source {i} — {src.get('title', '')} | {src.get('source', '')} | {url}]\n{src.get('snippet', '')}"
            )

    return ("\n\n".join(dossier_parts), sources_out)


def get_cached_topic_note(
    db: Connection,
    *,
    progression_id: Optional[int],
    subject_name: str,
    topic_title: str,
    language: str,
) -> Optional[dict[str, Any]]:
    """Fetch a persisted lesson note bundle from `cached_topic_notes` if available."""
    ensure_reinforcement_tables(db)
    lang = "fr" if str(language or "").lower().startswith("fr") else "en"
    try:
        with db.cursor() as cursor:
            if progression_id:
                cursor.execute(
                    """
                    SELECT * FROM cached_topic_notes
                    WHERE progression_id = %s AND language = %s
                    ORDER BY verified_by_admin DESC, id DESC LIMIT 1
                    """,
                    (progression_id, lang),
                )
            else:
                cursor.execute(
                    """
                    SELECT * FROM cached_topic_notes
                    WHERE LOWER(subject_name) = LOWER(%s)
                      AND LOWER(topic_title) = LOWER(%s)
                      AND language = %s
                    ORDER BY verified_by_admin DESC, id DESC LIMIT 1
                    """,
                    (subject_name.strip(), topic_title.strip(), lang),
                )
            return cursor.fetchone()
    except Exception as exc:
        logger.debug("get_cached_topic_note skipped: %s", exc)
        return None


def save_cached_topic_note(
    db: Connection,
    *,
    progression_id: Optional[int],
    subsystem_id: Optional[int],
    class_id: Optional[int],
    subject_name: str,
    topic_title: str,
    language: str,
    notes_markdown: str,
    sources: list[dict[str, str]],
    diagrams: list[dict[str, Any]],
    simulation: Optional[dict[str, Any]],
    model_used: str,
) -> None:
    """Persist a generated lesson note bundle so it survives restarts and speeds up class reuse."""
    if not notes_markdown or model_used == "offline-fallback":
        return
    ensure_reinforcement_tables(db)
    lang = "fr" if str(language or "").lower().startswith("fr") else "en"
    try:
        with db.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO cached_topic_notes (
                    progression_id, subsystem_id, class_id,
                    subject_name, topic_title, language,
                    notes_markdown, sources_json, diagrams_json, simulation_json, model_used
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    progression_id,
                    subsystem_id,
                    class_id,
                    (subject_name or "")[:100],
                    (topic_title or "")[:200],
                    lang,
                    notes_markdown,
                    json.dumps(sources, ensure_ascii=False),
                    json.dumps(diagrams, ensure_ascii=False),
                    json.dumps(simulation, ensure_ascii=False) if simulation else None,
                    (model_used or "gemini")[:80],
                ),
            )
        if hasattr(db, "commit"):
            db.commit()
    except Exception as exc:
        logger.debug("save_cached_topic_note skipped: %s", exc)


def create_mistake_flashcards(
    db: Connection,
    *,
    user_id: int,
    progression_id: Optional[int],
    subject_name: str,
    topic_title: str,
    weak_concepts: str,
    is_fr: bool = False,
) -> int:
    """Automatically generate spaced-repetition flashcards from quiz mistakes or weak concepts."""
    text = (weak_concepts or "").strip()
    if not text:
        return 0
    ensure_reinforcement_tables(db)
    parts = [p.strip(" -•*\t") for p in re.split(r"[\n;•]+", text) if len(p.strip(" -•*\t")) >= 6]
    if not parts:
        parts = [text[:240]]

    created = 0
    tomorrow = date.today() + timedelta(days=1)
    try:
        with db.cursor() as cursor:
            for item in parts[:3]:
                front = (
                    f"Point à réviser ({subject_name or 'Cours'}) : {topic_title}\n→ {item[:180]}"
                    if is_fr
                    else f"Revision Check ({subject_name or 'Study'}): {topic_title}\n→ {item[:180]}"
                )
                back = (
                    f"Revois la définition, la formule clé et un exercice résolu sur : {item[:260]}"
                    if is_fr
                    else f"Review the key definition, formula, and one worked example for: {item[:260]}"
                )
                trap = (
                    "Attention à bien vérifier les unités, les signes (+/-) et chaque étape de calcul."
                    if is_fr
                    else "Watch out for units, signs (+/-), and writing every step clearly."
                )
                cursor.execute(
                    """
                    INSERT INTO student_flashcards (
                        user_id, progression_id, subject_name, topic_title,
                        front_text, back_text, trap_note, mastery_level, next_review_date
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, 0, %s)
                    """,
                    (
                        user_id,
                        progression_id,
                        (subject_name or "")[:100],
                        (topic_title or "")[:200],
                        front,
                        back,
                        trap,
                        tomorrow,
                    ),
                )
                created += 1
        if created and hasattr(db, "commit"):
            db.commit()
    except Exception as exc:
        logger.debug("create_mistake_flashcards skipped: %s", exc)
    return created
