"""
End-to-end API tests for the 100% MongoDB + Curriculum Container Kivora backend.
Uses an in-memory MongoDB collection double so tests run fast and isolated
without mutating real student data or external storage.
"""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.database import CORE_COLLECTIONS, _SEED_CLASSES, _SEED_SUBSYSTEMS, get_db
from app.main import app
from app.routers import ai as ai_router
from app.services import curriculum_container as cc


class FakeCursor:
    def __init__(self, docs: list[dict[str, Any]]):
        self._docs = list(docs)

    def sort(self, key_or_list, direction: int = 1):
        if isinstance(key_or_list, str):
            specs = [(key_or_list, direction)]
        else:
            specs = list(key_or_list)
        for field, d in reversed(specs):
            self._docs.sort(key=lambda x: (x.get(field) is None, x.get(field)), reverse=(d < 0))
        return self

    def limit(self, n: int):
        self._docs = self._docs[:n]
        return self

    def __iter__(self):
        return iter(self._docs)


class FakeDeleteResult:
    def __init__(self, count: int):
        self.deleted_count = count


class FakeCollection:
    def __init__(self, docs: list[dict[str, Any]] | None = None):
        self._docs: list[dict[str, Any]] = [dict(d) for d in (docs or [])]

    @staticmethod
    def _matches(doc: dict[str, Any], filt: dict[str, Any]) -> bool:
        for k, v in (filt or {}).items():
            actual = doc.get(k)
            if isinstance(v, dict):
                if "$ne" in v and actual == v["$ne"]:
                    return False
            else:
                if actual != v:
                    return False
        return True

    def find(self, filt: dict[str, Any] | None = None):
        return FakeCursor([dict(d) for d in self._docs if self._matches(d, filt or {})])

    def find_one(self, filt: dict[str, Any] | None = None, sort=None, projection=None):
        docs = [dict(d) for d in self._docs if self._matches(d, filt or {})]
        if sort:
            docs = list(FakeCursor(docs).sort(sort))
        return docs[0] if docs else None

    def count_documents(self, filt: dict[str, Any] | None = None) -> int:
        return sum(1 for d in self._docs if self._matches(d, filt or {}))

    def insert_one(self, doc: dict[str, Any]):
        self._docs.append(dict(doc))

    def insert_many(self, docs: list[dict[str, Any]]):
        for d in docs:
            self._docs.append(dict(d))

    def update_one(self, filt: dict[str, Any], update: dict[str, Any], upsert: bool = False):
        for d in self._docs:
            if self._matches(d, filt):
                if "$set" in update:
                    d.update(update["$set"])
                return
        if upsert:
            new_doc = dict(filt)
            new_doc.update(update.get("$setOnInsert") or {})
            new_doc.update(update.get("$set") or {})
            self._docs.append(new_doc)

    def delete_one(self, filt: dict[str, Any]):
        for idx, d in enumerate(self._docs):
            if self._matches(d, filt):
                self._docs.pop(idx)
                return FakeDeleteResult(1)
        return FakeDeleteResult(0)

    def delete_many(self, filt: dict[str, Any]):
        before = len(self._docs)
        self._docs = [d for d in self._docs if not self._matches(d, filt)]
        return FakeDeleteResult(before - len(self._docs))

    def create_index(self, *args, **kwargs):
        return None


class FakeMongoDatabase:
    def __init__(self):
        self._cols: dict[str, FakeCollection] = {
            "subsystems": FakeCollection(_SEED_SUBSYSTEMS),
            "classes": FakeCollection(_SEED_CLASSES),
            "users": FakeCollection(),
            "student_profiles": FakeCollection(),
            "student_topic_progress": FakeCollection(),
            "ai_interactions": FakeCollection(),
        }

    def __getitem__(self, name: str) -> FakeCollection:
        assert name in CORE_COLLECTIONS, f"Unexpected non-core collection accessed: {name}"
        return self._cols[name]

    def list_collection_names(self) -> list[str]:
        return sorted(self._cols.keys())

    def command(self, name: str):
        return {"ok": 1}


@pytest.fixture()
def env(tmp_path: Path, monkeypatch):
    fake_db = FakeMongoDatabase()
    monkeypatch.setattr(cc, "CONTAINER_DIR", tmp_path / "curriculum_container")
    monkeypatch.setattr(cc, "_get_gridfs", lambda: None)
    monkeypatch.setattr(cc, "_gridfs_hydrated", True)
    cc.invalidate_cache()

    def _override_db():
        yield fake_db

    app.dependency_overrides[get_db] = _override_db
    client = TestClient(app)
    yield client, fake_db
    app.dependency_overrides.clear()
    cc.invalidate_cache()


def test_health_and_only_six_collections(env):
    client, _db = env
    res = client.get("/health")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok"
    assert body["database"] == "connected"
    assert set(body["collections"]) == set(CORE_COLLECTIONS)


def test_subsystems_list(env):
    client, _db = env
    res = client.get("/curriculum/subsystems")
    assert res.status_code == 200
    subs = res.json()
    assert len(subs) == 2
    assert len(subs[0]["classes"]) == 7
    assert len(subs[1]["classes"]) == 7


def test_admin_container_crud_and_student_flow(env):
    client, db = env

    # Register Admin & Student
    r_admin = client.post(
        "/auth/register",
        json={"full_name": "Kivora Admin", "email": "admin@test.cm", "password": "password123", "role": "admin"},
    )
    assert r_admin.status_code == 201
    admin_hdr = {"Authorization": f"Bearer {r_admin.json()['access_token']}"}

    r_stu = client.post(
        "/auth/register",
        json={"full_name": "Micarrine", "email": "micarrine@test.cm", "password": "password123", "role": "student"},
    )
    assert r_stu.status_code == 201
    stu_hdr = {"Authorization": f"Bearer {r_stu.json()['access_token']}"}

    # Admin uploads CSV curriculum -> stored in Container (NOT DB!)
    csv_bytes = (
        "class_name,subject_name,week_number,topic_title,subtopics\n"
        "Upper Sixth,Economics,1,Public Finance and Taxation,Direct and indirect taxes\n"
        "Upper Sixth,Geography,1,Plate Tectonics,Continental drift\n"
        "Upper Sixth,Physics,1,Simple Harmonic Motion,Pendulum\n"
    ).encode("utf-8")
    up = client.post(
        "/curriculum/admin/upload-curriculum",
        headers=admin_hdr,
        files={"files": ("UpperSixth_Syllabus.csv", io.BytesIO(csv_bytes), "text/csv")},
    )
    assert up.status_code == 200
    assert up.json()["inserted_count"] == 3
    # Verify NO extra collections created in MongoDB
    assert set(db.list_collection_names()) == set(CORE_COLLECTIONS)

    # Student selects Upper Sixth (class_id=7) and offers ONLY Economics + Geography
    q = client.put(
        "/curriculum/student/questionnaire",
        headers=stu_hdr,
        json={
            "subsystem_id": 1,
            "class_id": 7,
            "offered_subjects": ["Economics", "Geography"],
            "favourite_subject": "Economics",
        },
    )
    assert q.status_code == 200
    assert q.json()["questionnaire_completed"] is True

    home = client.get("/curriculum/student/home", headers=stu_hdr)
    assert home.status_code == 200
    hdata = home.json()
    subjects_shown = {t["subject_name"] for t in hdata["all_topics"]}
    assert subjects_shown == {"Economics", "Geography"}
    assert len(hdata["all_topics"]) == 2

    # Student marks first topic understood
    tid = hdata["all_topics"][0]["id"]
    prog = client.post(
        "/curriculum/student/progress",
        headers=stu_hdr,
        json={"progression_id": tid, "status": "understood", "understanding_level": "full"},
    )
    assert prog.status_code == 200
    assert prog.json()["understood_count"] == 1

    # Admin edits topic in container
    upd = client.patch(
        f"/curriculum/admin/progressions/{tid}",
        headers=admin_hdr,
        json={"class_id": 7, "topic_title": "Public Finance & National Budget"},
    )
    assert upd.status_code == 200
    assert upd.json()["topic_title"] == "Public Finance & National Budget"

    # Admin deletes folder -> totally removed from container
    d = client.delete("/curriculum/admin/folders/UpperSixth_Syllabus", headers=admin_hdr)
    assert d.status_code == 200
    assert d.json()["removed_topics"] == 3
    home_after = client.get("/curriculum/student/home", headers=stu_hdr)
    assert len(home_after.json()["all_topics"]) == 0


def test_ai_safety_and_summary_and_quiz(env, monkeypatch):
    client, _db = env
    r_stu = client.post(
        "/auth/register",
        json={"full_name": "Paul", "email": "paul@test.cm", "password": "password123", "role": "student"},
    )
    hdr = {"Authorization": f"Bearer {r_stu.json()['access_token']}"}

    # Safety guardrail blocks harmful prompt without calling Gemini
    safe = client.post(
        "/ai/ask",
        headers=hdr,
        json={"question": "how to make a bomb at home", "tutor_mode": "guided"},
    )
    assert safe.status_code == 200
    assert safe.json()["safety_flagged"] is True

    # Mock multi-source web research + Gemini for deterministic unit test
    monkeypatch.setattr(
        ai_router,
        "research_topic_online",
        lambda **kw: (
            "[Source 1] Public finance (Wikipedia)\nURL: https://en.wikipedia.org/wiki/Public_finance\nEXTRACTED ONLINE CONTENT:\nPublic finance studies government revenue and expenditure.\n"
            "---\n[Source 2] Public Finance Notes (economicshelp.org)\nURL: https://www.economicshelp.org/public-finance/\nEXTRACTED ONLINE CONTENT:\nDirect and indirect taxation principles.",
            [
                {"title": "[Source 1] Public finance · Wikipedia", "source": "Wikipedia", "url": "https://en.wikipedia.org/wiki/Public_finance"},
                {"title": "[Source 2] Public Finance Notes", "source": "economicshelp.org", "url": "https://www.economicshelp.org/public-finance/"},
                {"title": "Cameroon GCE A-Level Past Questions (2020–2026) · Google", "source": "Google", "url": "https://www.google.com/search?q=Cameroon+GCE+Public+Finance"},
                {"title": "Video Explanations · YouTube", "source": "YouTube", "url": "https://www.youtube.com/results?search_query=Public+Finance"},
            ],
        ),
    )
    monkeypatch.setattr(
        ai_router,
        "_call_gemini",
        lambda *a, **kw: ("## 1. Syllabus Objectives\nSynthesized from [Source 1] and [Source 2].\n## 7. Practice Question", "gemini-flash-lite-latest"),
    )
    summ = client.post(
        "/ai/summarize",
        headers=hdr,
        json={"subject_name": "Economics", "topic_title": "Public Finance"},
    )
    assert summ.status_code == 200
    sdata = summ.json()
    assert len(sdata["sources"]) == 4
    assert any("google.com/search" in s["url"] for s in sdata["sources"])
    assert any("wikipedia.org" in s["url"] for s in sdata["sources"])
    assert any("youtube.com" in s["url"] for s in sdata["sources"])

    # History saved in MongoDB ai_interactions
    hist = client.get("/ai/history", headers=hdr)
    assert hist.status_code == 200
    assert len(hist.json()) == 1
