CREATE TRIGGER audit_registry_cameras AFTER INSERT OR UPDATE OR DELETE ON camera_registry.cameras
FOR EACH ROW EXECUTE FUNCTION public.audit_capture_row('registry_camera','registry','registry_camera','id','name',
    'lat,lon,needs_review','name,city,provider,source_type',
    'stream_url,embed_url,refresh_url,source_page,notes,label_note,roi');
CREATE TRIGGER audit_registry_labels AFTER INSERT OR UPDATE OR DELETE ON camera_registry.labels
FOR EACH ROW EXECUTE FUNCTION public.audit_capture_row('registry_label','registry','registry_label','id','name',
    'is_exclusive','name,color','');
CREATE TRIGGER audit_registry_video AFTER INSERT OR UPDATE OR DELETE ON camera_registry.media_links
FOR EACH ROW EXECUTE FUNCTION public.audit_capture_row('registry_video','registry','registry_video','camera_id','',
    'kind','','fingerprint');
CREATE TRIGGER audit_registry_stream AFTER INSERT OR UPDATE ON camera_registry.media_events
FOR EACH ROW EXECUTE FUNCTION public.audit_capture_row('registry_stream','registry','registry_stream','camera_id','',
    'wanted_running','','');
