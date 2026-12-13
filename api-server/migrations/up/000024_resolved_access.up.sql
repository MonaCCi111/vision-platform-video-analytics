ALTER TABLE camera_media_bindings ADD COLUMN resolved_source text;
ALTER TABLE camera_media_bindings ADD COLUMN source_checked_at timestamptz;
