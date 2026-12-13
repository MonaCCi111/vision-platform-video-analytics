DROP INDEX registry_media_current_source_idx;
ALTER TABLE camera_media_bindings DROP COLUMN registry_current, DROP COLUMN origin_scope;
