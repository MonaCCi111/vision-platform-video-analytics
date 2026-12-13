"""Process expired snapshot deletion jobs. Dry-run by default."""

import argparse
import logging
import os

import boto3
from sqlalchemy import text

from src.database import SessionLocal
from src.maintenance.snapshot_cleanup_queue import (
    try_lock_snapshot_key,
    snapshot_key_is_referenced,
)
from src.maintenance.snapshot_cleanup_safety import (
    is_legacy_snapshot_key,
    is_public_snapshot_key,
)

LOG = logging.getLogger("snapshot_cleanup_worker")

PENDING = text("""
    SELECT id, bucket, object_key
    FROM snapshot_cleanup_queue
    WHERE deleted_at IS NULL
      AND not_before <= NOW()
    ORDER BY not_before, id
    LIMIT 1
    FOR UPDATE SKIP LOCKED
""")

PREVIEW = text("""
    SELECT id, bucket, object_key
    FROM snapshot_cleanup_queue
    WHERE deleted_at IS NULL
      AND not_before <= NOW()
    ORDER BY not_before, id
    LIMIT :limit
""")

POSTPONE = text("""
    UPDATE snapshot_cleanup_queue
    SET attempts = attempts + 1,
        last_error = :error,
        not_before = NOW() + INTERVAL '24 hours'
    WHERE id = :id
""")

RETRY = text("""
    UPDATE snapshot_cleanup_queue
    SET attempts = attempts + 1,
        last_error = :error,
        not_before = NOW() + INTERVAL '1 hour'
    WHERE id = :id
""")

DONE = text("""
    UPDATE snapshot_cleanup_queue
    SET deleted_at = NOW(),
        attempts = attempts + 1,
        last_error = NULL
    WHERE id = :id
""")


def recognized(key, prefix):
    return (
        is_legacy_snapshot_key(key, prefix)
        or is_public_snapshot_key(key, prefix)
    )


def run(*, apply=False, max_delete=50):
    if max_delete < 1:
        raise ValueError("max-delete must be positive")

    prefix = os.environ.get(
        "SNAPSHOT_S3_PREFIX", "camera-snapshots"
    ).strip("/")

    if not apply:
        with SessionLocal() as db:
            rows = db.execute(
                PREVIEW, {"limit": max_delete}
            ).mappings().all()
            valid = sum(
                recognized(r["object_key"], prefix) for r in rows
            )
            referenced = sum(
                snapshot_key_is_referenced(
                    db, r["bucket"], r["object_key"]
                )
                for r in rows
                if recognized(r["object_key"], prefix)
            )
        LOG.info(
            "DRY_RUN: due=%d recognized=%d referenced=%d deleted=0",
            len(rows), valid, referenced,
        )
        return 0

    s3 = boto3.client(
        "s3",
        endpoint_url=os.environ.get("SNAPSHOT_S3_ENDPOINT_URL"),
        region_name=os.environ.get("AWS_DEFAULT_REGION", "us-east-1"),
    )
    deleted = 0
    postponed = 0
    failed = 0

    for _ in range(max_delete):
        with SessionLocal.begin() as db:
            job = db.execute(PENDING).mappings().first()
            if job is None:
                break

            job_id = job["id"]
            bucket = job["bucket"]
            key = job["object_key"]

            if not try_lock_snapshot_key(db, bucket, key):
                LOG.info('Snapshot key busy; retry next run')
                break

            if not recognized(key, prefix):
                db.execute(
                    POSTPONE,
                    {"id": job_id, "error": "unknown_key_format"},
                )
                postponed += 1
                continue

            if snapshot_key_is_referenced(db, bucket, key):
                db.execute(
                    POSTPONE,
                    {"id": job_id, "error": "still_referenced"},
                )
                postponed += 1
                continue

            try:
                s3.delete_object(Bucket=bucket, Key=key)
            except Exception as exc:
                db.execute(
                    RETRY,
                    {
                        "id": job_id,
                        "error": type(exc).__name__,
                    },
                )
                failed += 1
                LOG.warning(
                    "S3 deletion failed; job retained for retry"
                )
            else:
                db.execute(DONE, {"id": job_id})
                deleted += 1

    LOG.info(
        "Processed queue: deleted=%d postponed=%d failed=%d",
        deleted, postponed, failed,
    )
    return 0 if failed == 0 else 3


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--max-delete", type=int, default=50)
    args = parser.parse_args()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    return run(apply=args.apply, max_delete=args.max_delete)


if __name__ == "__main__":
    raise SystemExit(main())
