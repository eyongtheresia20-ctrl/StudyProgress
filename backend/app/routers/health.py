from fastapi import APIRouter, Request

from app.config import get_settings
from app.database import get_db

router = APIRouter(tags=["health"])


@router.get("/health")
def health_check(request: Request) -> dict:
    """Verify API, database connectivity, and Gemini API configuration."""
    settings = get_settings()
    db_status = "cloud_supabase"
    override = request.app.dependency_overrides.get(get_db)
    db_gen = override() if override else None
    if db_gen is None and settings.mysql_host not in ("", "127.0.0.1", "localhost"):
        db_gen = get_db()
    if db_gen is not None:
        try:
            db = next(db_gen)
            with db.cursor() as cursor:
                cursor.execute("SELECT 1 AS ok")
                row = cursor.fetchone()
            db_status = "connected" if row and row.get("ok") == 1 else "error"
        except Exception:
            db_status = "disconnected"
        finally:
            try:
                db_gen.close()
            except Exception:
                pass
    return {
        "status": "ok",
        "database": db_status,
        "mysql_database": settings.mysql_database,
        "gemini_configured": bool(settings.gemini_api_key.strip()),
    }
