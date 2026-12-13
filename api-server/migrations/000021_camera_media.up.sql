-- Additive integration state; original camera sources and history stay intact.
CREATE TABLE camera_media_bindings (
    id varchar(36) PRIMARY KEY,
    camera_id integer UNIQUE REFERENCES cameras(camera_id) ON DELETE SET NULL,
    origin_camera_id integer NOT NULL,
    source text NOT NULL,
    source_type varchar(8) NOT NULL CHECK (source_type IN ('RTSP','HLS')),
    managed boolean NOT NULL DEFAULT false,
    inference_desired boolean NOT NULL DEFAULT false,
    remote_id varchar(36),
    observed varchar(32) NOT NULL DEFAULT 'PENDING',
    error_code varchar(64), checked_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE camera_training_jobs (
    id varchar(36) PRIMARY KEY,
    binding_id varchar(36) NOT NULL REFERENCES camera_media_bindings(id),
    request_hash varchar(64) NOT NULL,
    kind varchar(8) NOT NULL CHECK (kind IN ('JPEG','MP4')),
    duration_seconds integer NOT NULL CHECK (duration_seconds >= 0),
    interval_seconds integer CHECK (interval_seconds > duration_seconds),
    starts_at timestamptz NOT NULL, ends_at timestamptz,
    desired varchar(16) NOT NULL DEFAULT 'ACTIVE' CHECK (desired IN ('ACTIVE','PAUSED','STOPPED')),
    version integer NOT NULL DEFAULT 0,
    collection_id varchar(36), remote_id varchar(36),
    submission_started boolean NOT NULL DEFAULT false,
    running_status varchar(32),
    export_request_id varchar(36), export_until timestamptz,
    export_id varchar(36), export_status varchar(32), export_error varchar(64),
    observed varchar(32) NOT NULL DEFAULT 'PENDING',
    error_code varchar(64), checked_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    CHECK ((kind='JPEG' AND duration_seconds=0) OR (kind='MP4' AND duration_seconds>0)),
    CHECK (ends_at IS NULL OR (interval_seconds IS NOT NULL AND ends_at > starts_at))
);
CREATE INDEX camera_training_binding_idx ON camera_training_jobs(binding_id, id);
-- A local camera row lock serializes accepting jobs. This is the final safety net.
CREATE UNIQUE INDEX camera_training_active_plan_idx ON camera_training_jobs(binding_id,kind)
WHERE interval_seconds IS NOT NULL AND desired <> 'STOPPED'
  AND observed NOT IN ('STOPPED','COMPLETED','FAILED','CANCELLED');
