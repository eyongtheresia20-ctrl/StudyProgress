from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.database import clean_doc, get_db, next_seq
from app.schemas import (
    AuthResponse,
    LoginRequest,
    ProfileUpdateRequest,
    RegisterRequest,
    UserOut,
)
from app.services.auth_service import (
    create_access_token,
    get_current_user,
    hash_password,
    verify_password,
)

router = APIRouter(prefix="/auth", tags=["auth"])


class ChangePasswordRequest(BaseModel):
    old_password: str = Field(..., min_length=1, max_length=128)
    new_password: str = Field(..., min_length=6, max_length=128)


def _build_user_out(db: Any, user_doc: dict) -> UserOut:
    questionnaire_done = True
    uid = int(user_doc["id"])
    if user_doc.get("role") == "student":
        prof = db["student_profiles"].find_one({"user_id": uid})
        questionnaire_done = bool(prof and prof.get("questionnaire_completed"))
    return UserOut(
        id=uid,
        full_name=str(user_doc["full_name"]),
        email=str(user_doc["email"]),
        role=user_doc["role"],
        questionnaire_completed=questionnaire_done,
    )


@router.post("/register", response_model=AuthResponse, status_code=201)
def register(payload: RegisterRequest, db: Any = Depends(get_db)) -> AuthResponse:
    """Register a new student or administrator account in MongoDB."""
    email = payload.email.strip().lower()
    if db["users"].find_one({"email": email}):
        raise HTTPException(status_code=409, detail="Email is already registered")

    user_id = next_seq(db, "users", "id")
    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    user_doc = {
        "id": user_id,
        "full_name": payload.full_name.strip(),
        "email": email,
        "password_hash": hash_password(payload.password),
        "role": payload.role,
        "is_active": True,
        "created_at": now_str,
    }
    db["users"].insert_one(dict(user_doc))

    if payload.role == "student":
        db["student_profiles"].update_one(
            {"user_id": user_id},
            {
                "$setOnInsert": {
                    "user_id": user_id,
                    "subsystem_id": None,
                    "class_id": None,
                    "age": None,
                    "questionnaire_completed": False,
                    "favourite_subject": None,
                    "subjects_json": "[]",
                    "difficult_subjects_json": "[]",
                    "difficulty_reason": None,
                    "hobbies_json": "[]",
                    "activity_style": "both",
                    "learning_style": "practical_examples",
                    "fallback_preference": "another_example",
                    "exercise_preference": "short_quizzes",
                    "preferred_study_period": "evening",
                    "academic_goal": None,
                    "daily_goal_minutes": 60,
                    "reminder_hour": 18,
                    "reminder_minute": 0,
                    "updated_at": now_str,
                }
            },
            upsert=True,
        )

    token = create_access_token(user_id, payload.role)
    return AuthResponse(access_token=token, user=_build_user_out(db, user_doc))


@router.post("/login", response_model=AuthResponse)
def login(payload: LoginRequest, db: Any = Depends(get_db)) -> AuthResponse:
    """Authenticate an existing student or administrator from MongoDB."""
    email = payload.email.strip().lower()
    user_doc = clean_doc(db["users"].find_one({"email": email}))

    if not user_doc or not verify_password(payload.password, str(user_doc.get("password_hash") or "")):
        raise HTTPException(status_code=401, detail="Invalid email or password")

    if not bool(user_doc.get("is_active", True)):
        raise HTTPException(status_code=403, detail="Account is disabled")

    token = create_access_token(int(user_doc["id"]), str(user_doc["role"]))
    return AuthResponse(access_token=token, user=_build_user_out(db, user_doc))


@router.get("/me", response_model=UserOut)
def get_me(
    current_user: dict = Depends(get_current_user),
    db: Any = Depends(get_db),
) -> UserOut:
    """Return the authenticated user and questionnaire status."""
    return _build_user_out(db, current_user)


@router.patch("/profile", response_model=UserOut)
def update_my_profile(
    payload: ProfileUpdateRequest,
    current_user: dict = Depends(get_current_user),
    db: Any = Depends(get_db),
) -> UserOut:
    """Update the authenticated user's name, email, and/or password."""
    user_id = int(current_user["id"])
    user_doc = clean_doc(db["users"].find_one({"id": user_id}))
    if not user_doc:
        raise HTTPException(status_code=404, detail="User not found")

    new_name = (
        payload.full_name.strip()
        if payload.full_name is not None
        else str(user_doc["full_name"])
    )
    new_email = (
        payload.email.strip().lower()
        if payload.email is not None
        else str(user_doc["email"])
    )
    if new_email != str(user_doc["email"]).lower():
        other = db["users"].find_one({"email": new_email, "id": {"$ne": user_id}})
        if other:
            raise HTTPException(status_code=409, detail="Email is already in use")

    new_pw_hash = str(user_doc["password_hash"])
    if payload.new_password:
        if not payload.current_password or not verify_password(
            payload.current_password, new_pw_hash
        ):
            raise HTTPException(
                status_code=400, detail="Current password is incorrect"
            )
        new_pw_hash = hash_password(payload.new_password)

    db["users"].update_one(
        {"id": user_id},
        {"$set": {"full_name": new_name, "email": new_email, "password_hash": new_pw_hash}},
    )
    updated = clean_doc(db["users"].find_one({"id": user_id}))
    return _build_user_out(db, updated or user_doc)


@router.post("/change-password")
def change_password(
    payload: ChangePasswordRequest,
    current_user: dict = Depends(get_current_user),
    db: Any = Depends(get_db),
) -> dict:
    """Change the authenticated user's password."""
    user_id = int(current_user["id"])
    user_doc = clean_doc(db["users"].find_one({"id": user_id}))
    if not user_doc:
        raise HTTPException(status_code=404, detail="User not found")
    if not verify_password(payload.old_password, str(user_doc.get("password_hash") or "")):
        raise HTTPException(status_code=400, detail="Current password is incorrect")
    db["users"].update_one(
        {"id": user_id},
        {"$set": {"password_hash": hash_password(payload.new_password)}},
    )
    return {"ok": True}
