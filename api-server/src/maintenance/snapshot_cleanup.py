"""Conservative S3/DB retention; default is dry-run.

Usage: python -m src.maintenance.snapshot_cleanup [--apply] [--max-delete 500]
Run in the API container. Requires DATABASE_URL and existing S3 credentials.
"""
from __future__ import annotations

import argparse
import logging
import os
import sys
from datetime import datetime, timedelta, timezone

import boto3
from sqlalchemy import text

from src.database import SessionLocal, engine
from src.db_models import OccupancyObservation
from src.maintenance.snapshot_retention import Observation, plan
from src.maintenance.snapshot_cleanup_safety import safe_candidate_groups, is_public_snapshot_key, is_legacy_snapshot_key
from src.maintenance.snapshot_cleanup_queue import queue_snapshot_keys, lock_snapshot_keys, snapshot_key_is_referenced

LOG = logging.getLogger("snapshot_cleanup")
LOCK_ID = 741231095  # PostgreSQL session advisory lock, unique to this maintenance task


def all_referenced_keys(db, bucket: str, prefix: str) -> set[str]:
    """Protect every referenced S3 key, including partial or legacy bundles."""
    result: set[str] = set()
    # Stream records rather than loading all metadata in one query.
    query = db.query(OccupancyObservation.metadata_json).yield_per(500)
    for (metadata,) in query:
        if not isinstance(metadata, dict):
            continue
        refs = metadata.get("snapshots")
        if not isinstance(refs, dict):
            continue
        for ref in refs.values():
            if not isinstance(ref, dict) or ref.get("bucket") != bucket:
                continue
            key = ref.get("object_key") or ref.get("key")
            if isinstance(key, str) and key.startswith(prefix + "/"):
                result.add(key)
    return result


def run(*, apply: bool, max_delete: int, min_age_hours: int, keep: int,
        sweep_orphans: bool = False, strict_keep: bool = False) -> int:
    if max_delete < 1 or min_age_hours < 2 or keep < 2:
        raise ValueError("max-delete >= 1, min-age-hours >= 2, keep >= 2 required")
    bucket = os.environ["SNAPSHOT_S3_BUCKET"]
    prefix = os.environ.get("SNAPSHOT_S3_PREFIX", "camera-snapshots").strip("/")
    if not prefix or not bucket:
        raise ValueError("bucket and prefix must not be empty")
    s3 = boto3.client("s3", endpoint_url=os.environ.get("SNAPSHOT_S3_ENDPOINT_URL"),
                      region_name=os.environ.get("AWS_DEFAULT_REGION", "us-east-1"))
    cutoff = datetime.now(timezone.utc) - timedelta(hours=min_age_hours)
    db = SessionLocal()
    lock_connection = None
    try:
        if apply:
            # Hold a dedicated PostgreSQL connection so the session-scoped
            # advisory lock cannot be accidentally returned to the pool.
            lock_connection = engine.connect()
            got_lock = bool(lock_connection.execute(
                text("SELECT pg_try_advisory_lock(:id)"), {"id": LOCK_ID}
            ).scalar())
            if not got_lock:
                LOG.error("Another cleanup process is running")
                return 2
        # This is bounded by the number of history rows. Later optimize if needed.
        rows = [Observation(row.observation_id, row.camera_id, row.observed_at,
                            row.metadata_json)
                for row in db.query(OccupancyObservation).yield_per(500)]
        retained, candidates, incomplete = plan(
            rows, bucket=bucket, prefix=prefix, now=datetime.now(timezone.utc),
            keep=keep, min_age=timedelta(hours=min_age_hours), strict_keep=strict_keep)
        # Protect keys referenced by ANY other observation, including
        # candidate groups not selected in this run.
        safe = safe_candidate_groups(rows, candidates, bucket)
        LOG.info("mode=%s rows=%d retained_groups=%d eligible_groups=%d safe_groups=%d incomplete_rows=%d",
                 "APPLY" if apply else "DRY_RUN", len(rows), len(retained), len(candidates), len(safe), incomplete)
        # Limit per execution and use exact observation IDs, not timestamp-only matching.
        chosen = safe[:min(max_delete, 100)]
        if not apply:
            LOG.info("Would remove %d bundles / up to %d S3 objects. No changes made.",
                     len(chosen), len(chosen) * 3)
        else:
            for group in chosen:
                # Metadata-first: never advertise a key that we're about to delete.
                # Orphan sweep below will retry objects if S3 deletion fails/crashes.
                try:
                    db.rollback()  # end any read-only transaction before row locks
                    lock_snapshot_keys(db, bucket, group.keys)
                    selected = (db.query(OccupancyObservation)
                                .filter(OccupancyObservation.observation_id.in_(group.observation_ids))
                                .with_for_update(skip_locked=True).all())
                    if len(selected) != len(group.observation_ids):
                        db.rollback()
                        continue
                    from src.maintenance.snapshot_retention import snapshot_keys
                    if any(snapshot_keys(row.metadata_json, bucket, prefix) != group.keys for row in selected):
                        db.rollback()
                        continue
                    for row in selected:
                        updated = dict(row.metadata_json)
                        updated.pop("snapshots", None)
                        row.metadata_json = updated
                    db.flush()
                    if any(snapshot_key_is_referenced(db, bucket, key)
                           for key in group.keys):
                        db.rollback()
                        continue
                    queue_snapshot_keys(db, bucket, group.keys, group.camera_id)
                    db.commit()
                    # Never delete S3 objects immediately after detaching DB
                    # references. The age-gated orphan sweep handles them.

                except Exception:
                    db.rollback()
                    LOG.exception("Failed to clean bundle for camera %s", group.camera_id)
                    return 3
            LOG.info("Processed %d candidate bundles", len(chosen))

        if not sweep_orphans:
            LOG.info("Orphan sweep disabled (use --sweep-orphans to enable it).")
            return 0

        # Detect old orphan objects, including objects from failed uploads/crashed jobs.
        # Only scan keys within the configured snapshot prefix, never internal RustFS files.
        refs = all_referenced_keys(db, bucket, prefix)
        orphan_count = 0
        orphan_bytes = 0
        queued = 0
        limit_left = max_delete  # independent per-run bound for orphan objects
        queued_keys = set()
        if apply:
            db.rollback()
            queued_keys = set(db.execute(
                text("SELECT object_key FROM snapshot_cleanup_queue WHERE bucket = :bucket"),
                {"bucket": bucket},
            ).scalars())
        paginator = s3.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=bucket, Prefix=prefix + "/"):
            if apply and limit_left > 0:
                # Refresh references after concurrent occupancy commits.
                db.rollback()
                refs = all_referenced_keys(db, bucket, prefix)
            for obj in page.get("Contents", []):
                key = obj["Key"]
                if not (is_public_snapshot_key(key, prefix) or is_legacy_snapshot_key(key, prefix)):
                    continue
                if key in refs or obj["LastModified"].astimezone(timezone.utc) >= cutoff:
                    continue
                orphan_count += 1
                orphan_bytes += obj.get("Size", 0)
                if apply and limit_left > 0 and key not in queued_keys:
                    queued += queue_snapshot_keys(db, bucket, (key,))
                    db.commit()
                    queued_keys.add(key)
                    limit_left -= 1
        LOG.info("Old unreferenced objects: %d (~%.1f MiB); queued: %d",
                 orphan_count, orphan_bytes / 1048576, queued)
        return 0
    finally:
        if lock_connection is not None:
            try:
                lock_connection.execute(
                    text("SELECT pg_advisory_unlock(:id)"), {"id": LOCK_ID}
                )
            except Exception:
                LOG.exception("Could not release advisory lock")
            finally:
                lock_connection.close()
        db.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Actually remove eligible data")
    parser.add_argument("--max-delete", type=int, default=100,
                        help="Maximum bundles AND orphan objects per run")
    parser.add_argument("--min-age-hours", type=int, default=24)
    parser.add_argument("--keep", type=int, default=2)
    parser.add_argument("--sweep-orphans", action="store_true",
                        help="Also find and (with --apply) remove unreferenced S3 objects")
    parser.add_argument("--strict-keep", action="store_true", help="Remove complete bundles beyond the last two without an age delay")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        return run(apply=args.apply, max_delete=args.max_delete,
                   min_age_hours=args.min_age_hours, keep=args.keep,
                   sweep_orphans=args.sweep_orphans, strict_keep=args.strict_keep)
    except Exception:
        LOG.exception("Cleanup stopped; inspect error before retrying")
        return 1


if __name__ == "__main__":
    sys.exit(main())
