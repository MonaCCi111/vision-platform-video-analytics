-- Stop the integration worker and remote plans/consumers before rollback.
-- This removes integration metadata only, never Java datasets or camera records.
DROP TABLE camera_training_jobs;
DROP TABLE camera_media_bindings;
