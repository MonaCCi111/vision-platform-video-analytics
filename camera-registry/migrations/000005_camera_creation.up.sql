CREATE TABLE camera_registry.creation_requests (
 request_id uuid PRIMARY KEY, payload jsonb NOT NULL,
 camera_id integer NOT NULL
);
CREATE FUNCTION camera_registry.create_camera(data jsonb, request_id uuid) RETURNS integer
LANGUAGE plpgsql AS $$
DECLARE existing_request camera_registry.creation_requests; result integer;
BEGIN
 IF request_id IS NOT NULL THEN
  PERFORM pg_advisory_xact_lock(hashtextextended('camera-create:' || request_id::text,0));
  SELECT * INTO existing_request FROM camera_registry.creation_requests r WHERE r.request_id=create_camera.request_id;
  IF FOUND THEN
   IF existing_request.payload<>data THEN RAISE EXCEPTION 'IDEMPOTENCY_CONFLICT' USING ERRCODE='22023'; END IF;
   IF NOT EXISTS(SELECT 1 FROM camera_registry.cameras WHERE id=existing_request.camera_id) THEN
    RAISE EXCEPTION 'CAMERA_ALREADY_REMOVED' USING ERRCODE='22023';
   END IF;
   RETURN existing_request.camera_id;
  END IF;
 END IF;
 INSERT INTO camera_registry.cameras(name,city,provider,source_type,source_page,stream_url,embed_url,refresh_url,lat,lon,notes)
 VALUES (data->>'name',data->>'city',data->>'provider',data->>'source_type',data->>'source_page',
         data->>'stream_url',data->>'embed_url',data->>'refresh_url',(data->>'lat')::float8,(data->>'lon')::float8,data->>'notes')
 RETURNING id INTO result;
 IF request_id IS NOT NULL THEN INSERT INTO camera_registry.creation_requests VALUES (request_id,data,result); END IF;
 RETURN result;
END $$;
