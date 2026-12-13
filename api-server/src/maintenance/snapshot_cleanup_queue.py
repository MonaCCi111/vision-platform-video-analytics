"""Durable snapshot deletion queue. Does not commit transactions."""

from sqlalchemy import text

ENQUEUE = text("""
    INSERT INTO snapshot_cleanup_queue
        (bucket, object_key, camera_id, queued_at, not_before)
    VALUES
        (:bucket, :object_key, :camera_id,
         NOW(), NOW() + INTERVAL '1 hour')
    ON CONFLICT (bucket, object_key) DO NOTHING
    RETURNING id
""")


def queue_snapshot_keys(db, bucket, keys, camera_id=None):
    """Enqueue keys within the caller's PostgreSQL transaction."""
    keys = sorted(set(keys))
    lock_snapshot_keys(db, bucket, keys)
    count = 0
    for key in keys:
        if snapshot_key_is_referenced(db, bucket, key):
            continue
        result = db.execute(
            ENQUEUE,
            {
                "bucket": bucket,
                "object_key": key,
                "camera_id": camera_id,
            },
        )
        if result.scalar_one_or_none() is not None:
            count += 1
    return count


KEY_LOCK_SQL = text("""
    SELECT pg_advisory_xact_lock(hashtextextended(:resource, 0))
""")

REFERENCE_SQL = text("""
    SELECT EXISTS (
        SELECT 1
        FROM occupancy_observations AS obs
        WHERE EXISTS (
            SELECT 1
            FROM jsonb_each(
                CASE
                    WHEN jsonb_typeof(obs.metadata -> 'snapshots') = 'object'
                    THEN obs.metadata -> 'snapshots'
                    ELSE '{}'::jsonb
                END
            ) AS snapshot(variant, ref)
            WHERE snapshot.ref ->> 'bucket' = :bucket
              AND COALESCE(
                  snapshot.ref ->> 'object_key',
                  snapshot.ref ->> 'key'
              ) = :object_key
        )
    )
""")


def lock_snapshot_keys(db, bucket, keys):
    """Transaction-scoped PostgreSQL locks, ordered to avoid deadlocks."""
    for key in sorted(set(keys)):
        db.execute(KEY_LOCK_SQL, {"resource": bucket + ":" + key})


def snapshot_key_is_referenced(db, bucket, key):
    """Check all variants and all occupancy observations."""
    return bool(db.execute(
        REFERENCE_SQL,
        {"bucket": bucket, "object_key": key},
    ).scalar_one())

TRY_KEY_LOCK_SQL = text("""
    SELECT pg_try_advisory_xact_lock(
        hashtextextended(:resource, 0)
    )
""")

def try_lock_snapshot_key(db, bucket, key):
    return bool(db.execute(
        TRY_KEY_LOCK_SQL,
        {"resource": bucket + ":" + key},
    ).scalar_one())
