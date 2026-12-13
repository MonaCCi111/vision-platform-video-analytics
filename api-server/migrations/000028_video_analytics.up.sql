INSERT INTO analysis_modules(code, name) VALUES ('video_analytics', 'Видеоаналитика');

CREATE TABLE video_observations (
    camera_id integer PRIMARY KEY,
    source_revision text NOT NULL,
    config jsonb NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE video_analysis_runs (
    id uuid PRIMARY KEY,
    camera_id integer NOT NULL,
    camera_name text NOT NULL,
    city text,
    source_revision text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('preview','analysis')),
    config jsonb,
    queued_at timestamptz NOT NULL DEFAULT now(),
    started_at timestamptz,
    finished_at timestamptz,
    status text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','running','done','failed')),
    error text,
    result jsonb
);
CREATE UNIQUE INDEX video_one_pending_per_camera ON video_analysis_runs(camera_id)
    WHERE status IN ('queued','running');
CREATE INDEX video_runs_period ON video_analysis_runs(queued_at DESC);
CREATE INDEX video_runs_camera_period ON video_analysis_runs(camera_id, queued_at DESC);

CREATE TABLE video_preview_frames (
    camera_id integer PRIMARY KEY,
    source_revision text NOT NULL,
    captured_at timestamptz NOT NULL DEFAULT now(),
    jpeg bytea NOT NULL
);
