DROP TRIGGER registry_training_lifecycle ON camera_registry.cameras;
CREATE OR REPLACE FUNCTION camera_registry.stop_obsolete_training() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_OP='DELETE' OR (NEW.stream_url,NEW.embed_url,NEW.refresh_url,NEW.source_page,NEW.provider) IS DISTINCT FROM (OLD.stream_url,OLD.embed_url,OLD.refresh_url,OLD.source_page,OLD.provider) THEN
  UPDATE public.camera_training_jobs SET desired='STOPPED', version=version+1
   WHERE binding_id IN (SELECT id FROM public.camera_media_bindings
      WHERE origin_scope='REGISTRY' AND origin_camera_id=OLD.id AND registry_current);
  UPDATE public.camera_media_bindings SET registry_current=false, inference_desired=false
   WHERE origin_scope='REGISTRY' AND origin_camera_id=OLD.id AND registry_current;
 END IF;
 IF TG_OP='DELETE' THEN RETURN OLD; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER registry_training_lifecycle BEFORE DELETE OR UPDATE OF stream_url,embed_url,refresh_url,source_page,provider
 ON camera_registry.cameras FOR EACH ROW EXECUTE FUNCTION camera_registry.stop_obsolete_training();

DROP TRIGGER registry_analysis_lifecycle ON camera_registry.cameras;
CREATE OR REPLACE FUNCTION camera_registry.invalidate_analysis_modules() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_OP='DELETE' OR (NEW.stream_url,NEW.embed_url,NEW.refresh_url,NEW.source_page,NEW.provider) IS DISTINCT FROM (OLD.stream_url,OLD.embed_url,OLD.refresh_url,OLD.source_page,OLD.provider) THEN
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
CREATE TRIGGER registry_analysis_lifecycle BEFORE DELETE OR UPDATE OF stream_url,embed_url,refresh_url,source_page,provider
 ON camera_registry.cameras FOR EACH ROW EXECUTE FUNCTION camera_registry.invalidate_analysis_modules();
