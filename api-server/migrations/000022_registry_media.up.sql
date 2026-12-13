ALTER TABLE camera_media_bindings ADD COLUMN origin_scope varchar(16) NOT NULL DEFAULT 'PARKING'
    CHECK (origin_scope IN ('PARKING','REGISTRY'));
ALTER TABLE camera_media_bindings ADD COLUMN registry_current boolean NOT NULL DEFAULT false;
CREATE UNIQUE INDEX registry_media_current_source_idx ON camera_media_bindings(origin_camera_id)
    WHERE origin_scope='REGISTRY' AND registry_current;
