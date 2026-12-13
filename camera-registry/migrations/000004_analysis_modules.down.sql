DROP TRIGGER registry_analysis_lifecycle ON camera_registry.cameras;
DROP FUNCTION camera_registry.invalidate_analysis_modules();
ALTER TABLE public.camera_analysis_modules DROP CONSTRAINT camera_analysis_registry_fk;
