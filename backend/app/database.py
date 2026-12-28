"""
=============================================================================
FILE: database.py
PURPOSE: MongoDB Connection Manager for Kivora (study_progress_db)
=============================================================================
Strictly manages ONLY the 6 core collections in `study_progress_db`:
  1. subsystems
  2. classes
  3. users
  4. student_profiles
  5. student_topic_progress
  6. ai_interactions

Programs & curriculum topics live in the separate Curriculum Container
(system file container + optional GridFS mirror in `kivora_container_store`),
never inside the 6 database collections.
=============================================================================
"""

from __future__ import annotations

import logging
from typing import Any, Generator, Optional

from pymongo import ASCENDING, DESCENDING, MongoClient
from pymongo.database import Database

from app.config import get_settings

logger = logging.getLogger(__name__)

CORE_COLLECTIONS = (
    "subsystems",
    "classes",
    "users",
    "student_profiles",
    "student_topic_progress",
    "ai_interactions",
)

_client: Optional[MongoClient] = None
_seeded: bool = False

_SEED_SUBSYSTEMS = [
    {
        "id": 1,
        "code": "en",
        "name": "English Subsystem",
        "description": "Cameroon Anglophone secondary curriculum (Form 1 to Upper Sixth, GCE O/A-Level).",
    },
    {
        "id": 2,
        "code": "fr",
        "name": "French Subsystem",
        "description": "Programme officiel secondaire francophone du Cameroun (6e à Terminale, BEPC/Probatoire/BAC).",
    },
]

_SEED_CLASSES = [
    {"id": 1, "subsystem_id": 1, "name": "Form 1", "level_order": 1},
    {"id": 2, "subsystem_id": 1, "name": "Form 2", "level_order": 2},
    {"id": 3, "subsystem_id": 1, "name": "Form 3", "level_order": 3},
    {"id": 4, "subsystem_id": 1, "name": "Form 4", "level_order": 4},
    {"id": 5, "subsystem_id": 1, "name": "Form 5", "level_order": 5},
    {"id": 6, "subsystem_id": 1, "name": "Lower Sixth", "level_order": 6},
    {"id": 7, "subsystem_id": 1, "name": "Upper Sixth", "level_order": 7},
    {"id": 8, "subsystem_id": 2, "name": "6e", "level_order": 1},
    {"id": 9, "subsystem_id": 2, "name": "5e", "level_order": 2},
    {"id": 10, "subsystem_id": 2, "name": "4e", "level_order": 3},
    {"id": 11, "subsystem_id": 2, "name": "3e", "level_order": 4},
    {"id": 12, "subsystem_id": 2, "name": "2nde", "level_order": 5},
    {"id": 13, "subsystem_id": 2, "name": "1ère", "level_order": 6},
    {"id": 14, "subsystem_id": 2, "name": "Tle", "level_order": 7},
]


def get_mongo_client() -> MongoClient:
    """Return a singleton PyMongo client configured from settings."""
    global _client
    if _client is None:
        settings = get_settings()
        kwargs: dict[str, Any] = {
            "serverSelectionTimeoutMS": 5000,
            "connectTimeoutMS": 5000,
            "socketTimeoutMS": 15000,
        }
        if settings.mongodb_uri.startswith("mongodb+srv://") or "tls=true" in settings.mongodb_uri.lower():
            try:
                import certifi

                kwargs["tlsCAFile"] = certifi.where()
            except Exception:
                pass
        _client = MongoClient(settings.mongodb_uri, **kwargs)
    return _client


def get_database() -> Database:
    """Return the main MongoDB database (`study_progress_db`)."""
    settings = get_settings()
    db = get_mongo_client()[settings.mongodb_db]
    ensure_seed_data(db)
    return db


def get_container_database() -> Database:
    """Return the separate GridFS container database (`kivora_container_store`)."""
    settings = get_settings()
    return get_mongo_client()[settings.container_db]


def ensure_seed_data(db: Database) -> None:
    """Ensure indexes and Cameroon's 2 subsystems & 14 classes exist."""
    global _seeded
    if _seeded:
        return
    try:
        if db["subsystems"].count_documents({}) == 0:
            db["subsystems"].insert_many([dict(s) for s in _SEED_SUBSYSTEMS])
        if db["classes"].count_documents({}) == 0:
            db["classes"].insert_many([dict(c) for c in _SEED_CLASSES])
        db["users"].create_index([("email", ASCENDING)], unique=True)
        db["users"].create_index([("id", ASCENDING)], unique=True)
        db["student_profiles"].create_index([("user_id", ASCENDING)], unique=True)
        db["student_topic_progress"].create_index(
            [("user_id", ASCENDING), ("progression_id", ASCENDING)], unique=True
        )
        db["ai_interactions"].create_index([("user_id", ASCENDING), ("id", DESCENDING)])
        _seeded = True
    except Exception as exc:
        logger.warning("MongoDB seed/index check skipped: %s", exc)


def next_seq(db: Any, collection_name: str, field: str = "id") -> int:
    """Compute the next auto-increment integer ID for a MongoDB collection."""
    doc = db[collection_name].find_one(sort=[(field, DESCENDING)], projection={field: 1})
    if not doc or doc.get(field) is None:
        return 1
    try:
        return int(doc[field]) + 1
    except Exception:
        return 1


def clean_doc(doc: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
    """Return a copy of a MongoDB document without `_id`."""
    if doc is None:
        return None
    out = dict(doc)
    out.pop("_id", None)
    return out


def get_db() -> Generator[Database, None, None]:
    """FastAPI dependency yielding the MongoDB database."""
    yield get_database()
