CREATE TABLE camera_material_exports (
 id uuid PRIMARY KEY, artifact_ids jsonb NOT NULL, camera_ids jsonb NOT NULL,
 remote_id uuid UNIQUE, created_at timestamptz NOT NULL DEFAULT now()
);
