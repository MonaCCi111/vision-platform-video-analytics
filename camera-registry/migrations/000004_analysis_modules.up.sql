ALTER TABLE public.camera_analysis_modules ADD CONSTRAINT camera_analysis_registry_fk
 FOREIGN KEY (registry_camera_id) REFERENCES camera_registry.cameras(id) ON DELETE SET NULL;
CREATE FUNCTION camera_registry.invalidate_analysis_modules() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_OP='DELETE' OR NEW.stream_url IS DISTINCT FROM OLD.stream_url THEN
  UPDATE public.cameras SET is_active=false, updated_at=now()
   WHERE camera_id IN (SELECT parking_camera_id FROM public.camera_analysis_modules
                       WHERE registry_camera_id=OLD.id);
  UPDATE public.camera_analysis_modules SET enabled=false,
   state=CASE WHEN TG_OP='DELETE' THEN 'CAMERA_DELETED' ELSE 'SOURCE_CHANGED' END
   WHERE registry_camera_id=OLD.id;
 END IF;
 IF TG_OP='DELETE' THEN RETURN OLD; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER registry_analysis_lifecycle BEFORE DELETE OR UPDATE OF stream_url
 ON camera_registry.cameras FOR EACH ROW EXECUTE FUNCTION camera_registry.invalidate_analysis_modules();
