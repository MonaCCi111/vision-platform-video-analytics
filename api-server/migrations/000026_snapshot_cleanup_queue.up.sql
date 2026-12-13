CREATE TABLE snapshot_cleanup_queue (
    id BIGSERIAL PRIMARY KEY,
    bucket TEXT NOT NULL,
    object_key TEXT NOT NULL,
    camera_id BIGINT,
    queued_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    not_before TIMESTAMPTZ NOT NULL DEFAULT (NOW() + INTERVAL '24 hours'),
    attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    last_error TEXT,
    deleted_at TIMESTAMPTZ,
    CONSTRAINT uq_snapshot_cleanup_object UNIQUE (bucket, object_key)
);

CREATE INDEX idx_snapshot_cleanup_pending
    ON snapshot_cleanup_queue (not_before, id)
    WHERE deleted_at IS NULL;

CREATE FUNCTION guard_snapshot_references()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
DECLARE
    r RECORD;
BEGIN
    IF jsonb_typeof(NEW.metadata -> 'snapshots') = 'object' THEN
        FOR r IN
            SELECT DISTINCT
                v.value ->> 'bucket' AS b,
                COALESCE(
                    v.value ->> 'object_key',
                    v.value ->> 'key'
                ) AS k
            FROM jsonb_each(NEW.metadata -> 'snapshots') AS v
            ORDER BY 1, 2
        LOOP
            IF r.b IS NOT NULL AND r.k IS NOT NULL THEN
                PERFORM pg_advisory_xact_lock(
                    hashtextextended(r.b || ':' || r.k, 0)
                );

                IF EXISTS (
                    SELECT 1 FROM snapshot_cleanup_queue
                    WHERE bucket = r.b AND object_key = r.k
                ) THEN
                    RAISE EXCEPTION
                        'Snapshot object is queued for deletion'
                        USING ERRCODE = '23514';
                END IF;
            END IF;
        END LOOP;
    END IF;

    RETURN NEW;
END;
$$;

CREATE TRIGGER trg_occupancy_snapshot_guard
BEFORE INSERT OR UPDATE OF metadata
ON occupancy_observations
FOR EACH ROW
EXECUTE FUNCTION guard_snapshot_references();
