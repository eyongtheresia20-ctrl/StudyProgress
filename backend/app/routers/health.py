from fastapi import APIRouter, Request

from app.config import get_settings
from app.database import get_db
from app.services.curriculum_container import load_manifest

router = APIRouter(tags=["health"])


@router.get("/health")
def health_check(request: Request) -> dict:
    """Verify API, MongoDB connection, curriculum container, and Gemini config."""
    settings = get_settings()
    db_status = "disconnected"
    collections: list[str] = []

    override = request.app.dependency_overrides.get(get_db)
    db_gen = override() if override else get_db()
    try:
        db = next(db_gen)
        db.command("ping")
        db_status = "connected"
        collections = sorted(db.list_collection_names())
    except Exception:
        db_status = "disconnected"
    finally:
        try:
            db_gen.close()
        except Exception:
            pass

    manifest = load_manifest()
    return {
        "status": "ok",
        "database": db_status,
        "mongodb_database": settings.mongodb_db,
        "collections": collections,
        "container_topics": int(manifest.get("total_topics") or 0),
        "gemini_configured": bool(settings.gemini_api_key.strip()),
    }
