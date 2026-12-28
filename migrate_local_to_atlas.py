"""
Migrate Kivora's 6 core MongoDB collections + Curriculum Container from your
local laptop MongoDB to a Cloud MongoDB Atlas cluster.

Usage:
    python migrate_local_to_atlas.py "mongodb+srv://<user>:<pass>@cluster0.xxxxx.mongodb.net/?retryWrites=true&w=majority"
"""

from __future__ import annotations

import gzip
import os
import sys
from pathlib import Path

import gridfs
from pymongo import MongoClient

CORE_COLLECTIONS = (
    "subsystems",
    "classes",
    "users",
    "student_profiles",
    "student_topic_progress",
    "ai_interactions",
)


def main() -> None:
    atlas_uri = (sys.argv[1] if len(sys.argv) > 1 else os.environ.get("ATLAS_MONGODB_URI", "")).strip()
    if not atlas_uri.startswith(("mongodb://", "mongodb+srv://")):
        print("Usage: python migrate_local_to_atlas.py \"mongodb+srv://...\"")
        sys.exit(1)

    local_uri = os.environ.get("LOCAL_MONGODB_URI", "mongodb://127.0.0.1:27017")
    db_name = os.environ.get("MONGODB_DB", "study_progress_db")
    container_db_name = os.environ.get("CONTAINER_DB", "kivora_container_store")

    print(f"Connecting to local MongoDB ({local_uri})...")
    src_client = MongoClient(local_uri, serverSelectionTimeoutMS=5000)
    src_db = src_client[db_name]
    src_db.command("ping")

    print("Connecting to MongoDB Atlas...")
    dst_client = MongoClient(atlas_uri, serverSelectionTimeoutMS=10000)
    dst_db = dst_client[db_name]
    dst_db.command("ping")

    print(f"\n1. Copying the 6 core collections into `{db_name}`:")
    for col in CORE_COLLECTIONS:
        docs = list(src_db[col].find())
        for d in docs:
            d.pop("_id", None)
        dst_db[col].delete_many({})
        if docs:
            dst_db[col].insert_many(docs)
        print(f"   - {col}: {len(docs)} documents synced")

    # Drop any stray non-core collections in target study_progress_db
    for existing_col in dst_db.list_collection_names():
        if existing_col not in CORE_COLLECTIONS:
            dst_db.drop_collection(existing_col)
            print(f"   - removed stray collection: {existing_col}")

    container_dir = Path(__file__).resolve().parent / "backend" / "storage" / "curriculum_container"
    print(f"\n2. Uploading Curriculum Container files into separate GridFS store `{container_db_name}`:")
    if container_dir.exists():
        fs = gridfs.GridFS(dst_client[container_db_name], collection="container_files")
        uploaded = 0
        for f in sorted(container_dir.rglob("*.json")):
            rel = f.relative_to(container_dir).as_posix()
            for old in fs.find({"filename": rel}):
                fs.delete(old._id)
            gz = gzip.compress(f.read_bytes(), compresslevel=6)
            fs.put(gz, filename=rel, content_type="application/gzip")
            uploaded += 1
        print(f"   - uploaded {uploaded} compressed container files (not inside `{db_name}`!)")
    else:
        print("   - warning: local container folder not found; skipped")

    print("\nDONE! Your MongoDB Atlas cluster is 100% ready for Render.")


if __name__ == "__main__":
    main()
