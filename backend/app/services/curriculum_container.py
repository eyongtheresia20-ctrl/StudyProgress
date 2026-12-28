"""
=============================================================================
FILE: curriculum_container.py
PURPOSE: System File Container for Kivora Programs & Progressions
=============================================================================
Stores ALL Admin-uploaded programs & topics in a structured system container
(`backend/storage/curriculum_container/`) — NEVER inside the 6 database
collections of `study_progress_db`:
  - manifest.json                  : active folders, counts, next_id
  - classes/class_<class_id>.json  : complete topic list per class
  - folders/<slug>_meta.json       : per-folder summary metadata

Cloud Durability (Render + MongoDB Atlas):
  - Mirrors gzipped container blobs into a separate GridFS bucket in
    `kivora_container_store` (outside `study_progress_db`) so Admin uploads,
    edits, and deletions survive Render container restarts.
  - Keeps fast in-memory cache invalidated automatically on every write.
=============================================================================
"""

from __future__ import annotations

import datetime
import gzip
import json
import logging
import os
import re
from collections import defaultdict
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)

CONTAINER_DIR = (
    Path("/tmp/kivora_curriculum_container")
    if os.environ.get("VERCEL")
    else Path(__file__).resolve().parents[2] / "storage" / "curriculum_container"
)

_manifest_cache: Optional[dict[str, Any]] = None
_class_cache: dict[int, list[dict[str, Any]]] = {}
_gridfs_hydrated: bool = False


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


def _get_gridfs():
    try:
        import gridfs
        from app.database import get_container_database

        cdb = get_container_database()
        return gridfs.GridFS(cdb, collection="container_files")
    except Exception:
        return None


def _sync_put_gridfs(rel_name: str, raw_bytes: bytes) -> None:
    fs = _get_gridfs()
    if fs is None:
        return
    try:
        for old in fs.find({"filename": rel_name}):
            fs.delete(old._id)
        gz = gzip.compress(raw_bytes, compresslevel=6)
        fs.put(gz, filename=rel_name, content_type="application/gzip")
    except Exception as exc:
        logger.debug("GridFS put skipped for %s: %s", rel_name, exc)


def _sync_delete_gridfs(rel_name: str) -> None:
    fs = _get_gridfs()
    if fs is None:
        return
    try:
        for old in fs.find({"filename": rel_name}):
            fs.delete(old._id)
    except Exception as exc:
        logger.debug("GridFS delete skipped for %s: %s", rel_name, exc)


def hydrate_from_gridfs(force: bool = False) -> int:
    """Pull container files from GridFS into local CONTAINER_DIR if missing."""
    global _gridfs_hydrated, _manifest_cache
    if _gridfs_hydrated and not force:
        return 0
    _gridfs_hydrated = True
    if _manifest_path().exists() and not force:
        return 0
    fs = _get_gridfs()
    if fs is None:
        return 0
    restored = 0
    try:
        for gf in fs.find():
            rel = str(gf.filename or "").lstrip("/")
            if not rel or ".." in rel:
                continue
            target = CONTAINER_DIR / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            raw = gf.read()
            if raw[:2] == b"\x1f\x8b":
                raw = gzip.decompress(raw)
            target.write_bytes(raw)
            restored += 1
        if restored:
            _manifest_cache = None
            _class_cache.clear()
    except Exception as exc:
        logger.debug("GridFS hydrate skipped: %s", exc)
    return restored


def push_all_local_to_gridfs() -> int:
    """Upload all local container JSON files to the separate GridFS container store."""
    if not CONTAINER_DIR.exists():
        return 0
    count = 0
    for f in sorted(CONTAINER_DIR.rglob("*.json")):
        rel = f.relative_to(CONTAINER_DIR).as_posix()
        _sync_put_gridfs(rel, f.read_bytes())
        count += 1
    return count


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    path.write_bytes(raw)
    try:
        rel = path.relative_to(CONTAINER_DIR).as_posix()
        _sync_put_gridfs(rel, raw)
    except Exception:
        pass


def invalidate_cache() -> None:
    global _manifest_cache
    _manifest_cache = None
    _class_cache.clear()


def load_manifest() -> dict[str, Any]:
    global _manifest_cache
    if _manifest_cache is not None:
        return dict(_manifest_cache)
    hydrate_from_gridfs()
    p = _manifest_path()
    if p.exists():
        try:
            _manifest_cache = json.loads(p.read_text(encoding="utf-8"))
            return dict(_manifest_cache)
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
    global _manifest_cache
    manifest["updated_at"] = _now_iso()
    _write_json(_manifest_path(), manifest)
    _manifest_cache = dict(manifest)


def load_class_topics(class_id: int) -> list[dict[str, Any]]:
    if class_id in _class_cache:
        return list(_class_cache[class_id])
    hydrate_from_gridfs()
    p = _class_path(class_id)
    if not p.exists():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        topics = data.get("topics") if isinstance(data, dict) else []
        result = list(topics) if isinstance(topics, list) else []
        _class_cache[class_id] = result
        return list(result)
    except Exception:
        return []


def _save_class_topics(class_id: int, class_name: str, topics: list[dict[str, Any]]) -> None:
    p = _class_path(class_id)
    if not topics:
        _class_cache.pop(class_id, None)
        if p.exists():
            p.unlink()
        _sync_delete_gridfs(f"classes/class_{class_id}.json")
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
    _class_cache[class_id] = list(topics)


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
    hydrate_from_gridfs()
    if class_id_hint:
        for t in load_class_topics(class_id_hint):
            if int(t.get("id") or 0) == topic_id:
                return dict(t)
    classes_dir = CONTAINER_DIR / "classes"
    if not classes_dir.exists():
        return None
    for f in sorted(classes_dir.glob("class_*.json")):
        m = re.match(r"class_(\d+)\.json$", f.name)
        if not m:
            continue
        cid = int(m.group(1))
        for t in load_class_topics(cid):
            if int(t.get("id") or 0) == topic_id:
                return dict(t)
    return None


def list_all_topics(limit: int = 300) -> list[dict[str, Any]]:
    hydrate_from_gridfs()
    classes_dir = CONTAINER_DIR / "classes"
    if not classes_dir.exists():
        return []
    out: list[dict[str, Any]] = []
    for f in sorted(classes_dir.glob("class_*.json")):
        m = re.match(r"class_(\d+)\.json$", f.name)
        if not m:
            continue
        for t in load_class_topics(int(m.group(1))):
            out.append(dict(t))
            if len(out) >= limit:
                return out
    return out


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


def add_single_topic_to_container(item: dict[str, Any]) -> dict[str, Any]:
    """Add a single manual topic directly into the Curriculum Container."""
    manifest = load_manifest()
    next_id = int(manifest.get("next_id") or 1)
    cid = int(item["class_id"])
    topic = {
        "id": next_id,
        "folder_slug": "manual_admin_entries",
        "folder_name": "Manual Admin Entries",
        "subsystem_id": int(item["subsystem_id"]),
        "subsystem_name": str(item.get("subsystem_name") or ""),
        "class_id": cid,
        "class_name": str(item.get("class_name") or ""),
        "subject_name": str(item.get("subject_name") or "").strip(),
        "topic_title": str(item.get("topic_title") or "").strip(),
        "subtopics": str(item.get("subtopics") or ""),
        "week_number": int(item.get("week_number") or 1),
        "start_date": str(item.get("start_date") or ""),
        "end_date": str(item.get("end_date") or ""),
        "study_days": str(item.get("study_days") or "Mon - Wed"),
    }
    existing = load_class_topics(cid)
    existing.append(topic)
    _save_class_topics(cid, topic["class_name"], existing)

    class_counts = dict(manifest.get("class_counts") or {})
    class_counts[str(cid)] = len(existing)
    manifest["next_id"] = next_id + 1
    manifest["class_counts"] = class_counts
    manifest["total_topics"] = sum(int(v) for v in class_counts.values())
    save_manifest(manifest)
    return topic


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
    _sync_delete_gridfs(f"folders/{slug}_meta.json")

    manifest["folders"] = [
        f for f in (manifest.get("folders") or [])
        if f.get("slug") != slug
        and str(f.get("folder_name") or "").strip().lower() != folder_name.strip().lower()
    ]
    manifest["class_counts"] = class_counts
    manifest["total_topics"] = sum(int(v) for v in class_counts.values())
    save_manifest(manifest)
    return removed_total
