CREATE TABLE public.audit_events (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id integer,
    actor_name varchar(255) NOT NULL,
    actor_type varchar(12) NOT NULL CHECK (actor_type IN ('user','service','system','unknown')),
    actor_role varchar(50),
    source varchar(32) NOT NULL,
    action varchar(32) NOT NULL,
    category varchar(32) NOT NULL,
    entity_type varchar(32) NOT NULL,
    entity_id varchar(128) NOT NULL,
    entity_name varchar(255),
    description varchar(255) NOT NULL,
    changes jsonb NOT NULL DEFAULT '{}',
    metadata jsonb NOT NULL DEFAULT '{}',
    operation_id uuid NOT NULL
);

CREATE INDEX audit_events_recent ON public.audit_events (occurred_at DESC, id DESC);
CREATE INDEX audit_events_actor ON public.audit_events (actor_id, occurred_at DESC, id DESC);
CREATE INDEX audit_events_category ON public.audit_events (category, occurred_at DESC, id DESC);
CREATE INDEX audit_events_action ON public.audit_events (action, occurred_at DESC, id DESC);
CREATE INDEX audit_events_entity ON public.audit_events (entity_type, occurred_at DESC, id DESC);
CREATE INDEX audit_events_training_acceptance ON public.audit_events (entity_id, id)
    WHERE entity_type = 'training_job' AND action = 'accepted' AND source = 'api';
CREATE UNIQUE INDEX audit_events_job_stage ON public.audit_events (operation_id, action)
    WHERE source = 'media_worker';
CREATE UNIQUE INDEX audit_events_external_request ON public.audit_events (operation_id, action)
    WHERE entity_type IN ('material', 'material_export') AND source = 'api';

-- Разрешённые названия тоже поступают от пользователей. Оставляем обычный текст,
-- скрываем URL, email, служебные строки и длинные непрерывные токеноподобные значения.
CREATE FUNCTION public.audit_display_text(value text) RETURNS text
LANGUAGE sql IMMUTABLE STRICT AS $$
    SELECT CASE
        WHEN length(btrim(value)) BETWEEN 1 AND 255
         AND btrim(value) ~ '^[[:alnum:][:space:]«»"''().,№_+#–—-]+$'
         AND value !~ '[[:cntrl:]]'
         AND value !~ '[A-Za-z0-9_+-]{24,}'
         AND value !~ '[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+'
         AND value !~* '(password|passwd|secret|токен|парол|token|bearer|private[ _-]*key|api[ _-]*key)'
        THEN btrim(value)
    END
$$;

CREATE FUNCTION public.audit_append(
    context jsonb, event_action text, event_category text, event_type text, target_id text,
    target_name text, event_description text, fields jsonb, event_meta jsonb
) RETURNS void
LANGUAGE sql SET search_path = pg_catalog, public AS $$
    INSERT INTO public.audit_events (
        actor_id, actor_name, actor_type, actor_role, source, action, category,
        entity_type, entity_id, entity_name, description, changes, metadata, operation_id
    ) VALUES (
        (context->>'actor_id')::integer,
        COALESCE(public.audit_display_text(context->>'actor_name'), CASE context->>'actor_type'
            WHEN 'user' THEN 'Пользователь #' || (context->>'actor_id')
            WHEN 'service' THEN 'Служебный клиент'
            WHEN 'system' THEN 'Система'
            ELSE 'Неизвестный автор' END),
        context->>'actor_type', context->>'actor_role', context->>'source', event_action, event_category,
        event_type, target_id, public.audit_display_text(target_name),
        event_description, fields, event_meta, (context->>'operation_id')::uuid
    ) ON CONFLICT DO NOTHING
$$;

-- Только явно активированная бизнес-операция. Контекст локален для транзакции,
-- OLD/NEW предоставляются PostgreSQL после блокировки строки.
-- Аргументы: scope, category, entity_type, id field, name field, scalar fields,
-- display text fields, fields for which only the fact of change can be shown.
CREATE FUNCTION public.audit_capture_row() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, public AS $$
DECLARE
    context jsonb := nullif(current_setting('veta.audit_context', true), '')::jsonb;
    before_row jsonb := '{}';
    after_row jsonb := '{}';
    fields jsonb := '{}';
    field text;
    mode text;
    before_value jsonb;
    after_value jsonb;
    event_action text;
    event_description text;
    entity jsonb;
    event_category text := TG_ARGV[1];
    event_meta jsonb := '{}';
BEGIN
    IF context IS NULL OR NOT COALESCE(context->>'scope' = ANY(string_to_array(TG_ARGV[0], ',')), false) THEN
        RETURN NULL;
    END IF;
    IF TG_OP <> 'INSERT' THEN before_row := to_jsonb(OLD); END IF;
    IF TG_OP <> 'DELETE' THEN after_row := to_jsonb(NEW); END IF;
    entity := CASE WHEN TG_OP = 'DELETE' THEN before_row ELSE after_row END;

    IF TG_OP = 'UPDATE' AND TG_ARGV[2] = 'registry_camera' THEN
        fields := COALESCE(context->'extra_changes', '{}');
    END IF;
    FOR mode, field IN
        SELECT 'scalar', unnest(string_to_array(TG_ARGV[5], ','))
        UNION ALL SELECT 'text', unnest(string_to_array(TG_ARGV[6], ','))
        UNION ALL SELECT 'hidden', unnest(string_to_array(TG_ARGV[7], ','))
    LOOP
        before_value := COALESCE(before_row->field, 'null'::jsonb);
        after_value := COALESCE(after_row->field, 'null'::jsonb);
        IF before_value IS NOT DISTINCT FROM after_value OR (mode = 'hidden' AND TG_OP <> 'UPDATE')
        THEN CONTINUE; END IF;
        IF mode = 'text' THEN
            before_value := to_jsonb(public.audit_display_text(before_row->>field));
            after_value := to_jsonb(public.audit_display_text(after_row->>field));
            IF field = 'user_role' THEN
                IF before_row->>field NOT IN ('partner_owner','partner_admin','partner_manager','partner_analyst','partner_viewer') THEN before_value := NULL; END IF;
                IF after_row->>field NOT IN ('partner_owner','partner_admin','partner_manager','partner_analyst','partner_viewer') THEN after_value := NULL; END IF;
            ELSIF field IN ('read_scope','write_scope','delete_scope') THEN
                IF before_row->>field NOT IN ('own','all','none','partner') THEN before_value := NULL; END IF;
                IF after_row->>field NOT IN ('own','all','none','partner') THEN after_value := NULL; END IF;
            END IF;
        END IF;
        fields := fields || jsonb_build_object(field,
            CASE WHEN mode = 'hidden' OR
                (mode = 'text' AND ((before_value IS NULL AND before_row->>field IS NOT NULL)
                                OR (after_value IS NULL AND after_row->>field IS NOT NULL)))
            THEN jsonb_build_object('before', NULL, 'after', NULL, 'redacted', true)
            ELSE jsonb_build_object('before', before_value, 'after', after_value)
            END);
    END LOOP;
    IF TG_OP = 'UPDATE' AND fields = '{}' THEN RETURN NULL; END IF;

    event_action := CASE WHEN TG_OP = 'INSERT' THEN 'create' ELSE lower(TG_OP) END;
    IF TG_ARGV[2] IN ('training_job', 'material_export', 'registry_stream') THEN
        event_action := 'accepted';
        event_meta := jsonb_build_object('stage', 'accepted');
        event_description := CASE
            WHEN TG_ARGV[2] = 'registry_stream' THEN CASE WHEN entity->>'wanted_running' = 'true'
                THEN 'Принят запрос на запуск предпросмотра' ELSE 'Принят запрос на остановку предпросмотра' END
            WHEN TG_ARGV[2] = 'material_export' OR fields ? 'export_request_id' THEN 'Принят запрос на экспорт материалов'
            WHEN TG_OP = 'INSERT' THEN 'Принято задание на сбор материалов'
            ELSE 'Принят запрос на изменение режима сбора материалов' END;
    ELSIF TG_OP = 'UPDATE' AND fields ?| ARRAY['global_role','user_role','read_scope','write_scope','delete_scope'] THEN
        event_action := 'permission_change';
        event_category := 'permissions';
    ELSIF TG_OP = 'UPDATE' AND fields ?| ARRAY['is_active','enabled'] THEN
        event_action := CASE WHEN COALESCE(entity->>'is_active', entity->>'enabled') = 'true'
                        THEN 'enable' ELSE 'disable' END;
    ELSIF TG_ARGV[2] = 'partner_member' AND TG_OP = 'DELETE' THEN
        event_action := 'disable';
    END IF;

    event_description := COALESCE(event_description, CASE event_action
        WHEN 'create' THEN 'Объект добавлен'
        WHEN 'update' THEN 'Изменены данные объекта'
        WHEN 'delete' THEN 'Объект удалён'
        WHEN 'permission_change' THEN 'Изменены права доступа'
        WHEN 'enable' THEN 'Объект включён'
        WHEN 'disable' THEN 'Объект отключён'
    END);

    PERFORM public.audit_append(context, event_action, event_category, TG_ARGV[2],
                               CASE WHEN TG_ARGV[2] = 'module' THEN COALESCE(public.audit_display_text(entity->>TG_ARGV[3]), '[скрыт]')
                                    ELSE entity->>TG_ARGV[3] END,
                               entity->>TG_ARGV[4], event_description, fields, event_meta);
    RETURN NULL;
END;
$$;

CREATE TRIGGER audit_cameras AFTER INSERT OR UPDATE OR DELETE ON public.cameras
FOR EACH ROW EXECUTE FUNCTION public.audit_capture_row('camera,module','cameras','camera','camera_id','title',
    'image_width,image_height,latitude,longitude,partner_id,is_active','title','address,source,calib');
CREATE TRIGGER audit_zones AFTER INSERT OR UPDATE OR DELETE ON public.parking_zones
FOR EACH ROW EXECUTE FUNCTION public.audit_capture_row('zone','zones','zone','parking_zone_id','title',
    'camera_id,capacity,pay,zone_type,partner_id,is_active,location_type,is_private,is_accessible',
    'title','geometry,image_polygon');
CREATE TRIGGER audit_users AFTER INSERT OR UPDATE OR DELETE ON public.users
FOR EACH ROW EXECUTE FUNCTION public.audit_capture_row('user','users','user','user_id','',
    'global_role,is_active','','full_name,email,phone,hashed_password');
CREATE TRIGGER audit_partners AFTER INSERT OR UPDATE OR DELETE ON public.partners
FOR EACH ROW EXECUTE FUNCTION public.audit_capture_row('partner','partners','partner','partner_id','legal_name',
    'is_active','legal_name,slug','contact_email,contact_phone');
CREATE TRIGGER audit_members AFTER INSERT OR UPDATE OR DELETE ON public.partner_memberships
FOR EACH ROW EXECUTE FUNCTION public.audit_capture_row('member','partners','partner_member','partner_membership_id','',
    'partner_id,user_id','user_role,read_scope,write_scope,delete_scope','');
CREATE TRIGGER audit_modules AFTER INSERT OR UPDATE OR DELETE ON public.analysis_modules
FOR EACH ROW EXECUTE FUNCTION public.audit_capture_row('module','modules','module','code','name','','name','');
CREATE TRIGGER audit_module_attachments AFTER INSERT OR UPDATE OR DELETE ON public.camera_analysis_modules
FOR EACH ROW EXECUTE FUNCTION public.audit_capture_row('module','modules','module_attachment','id','',
    'registry_camera_id,parking_camera_id,enabled,state','module_code','');
CREATE TRIGGER audit_training AFTER INSERT OR UPDATE ON public.camera_training_jobs
FOR EACH ROW EXECUTE FUNCTION public.audit_capture_row('training','materials','training_job','id','',
    'desired,kind,duration_seconds,interval_seconds,starts_at,ends_at','','export_request_id');
CREATE TRIGGER audit_material_exports AFTER INSERT ON public.camera_material_exports
FOR EACH ROW EXECUTE FUNCTION public.audit_capture_row('material_export','materials','material_export','id','','','','');

-- Учитываем только подтверждённые переходы задания, принятого через журналируемый API.
-- Опрос без смены состояния и повторные RUNNING у длительного плана не создают строки.
CREATE FUNCTION public.audit_training_progress() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, public AS $$
DECLARE
    linked_operation uuid;
    event_action text;
    event_description text;
BEGIN
    IF NEW.observed IS DISTINCT FROM OLD.observed AND NEW.observed IN ('SUCCEEDED', 'COMPLETED', 'STOPPED', 'CANCELLED', 'FAILED') THEN
        event_action := CASE WHEN NEW.observed = 'FAILED' THEN 'failed' ELSE 'completed' END;
        event_description := CASE NEW.observed
            WHEN 'FAILED' THEN 'Сбор материалов завершился ошибкой'
            WHEN 'STOPPED' THEN 'Сбор материалов остановлен'
            WHEN 'CANCELLED' THEN 'Сбор материалов отменён'
            ELSE 'Сбор материалов завершён' END;
    ELSIF NEW.running_status = 'RUNNING' AND NEW.running_status IS DISTINCT FROM OLD.running_status THEN
        event_action := 'started';
        event_description := 'Медиасервис начал сбор материалов';
    ELSE
        RETURN NULL;
    END IF;
    SELECT operation_id INTO linked_operation FROM public.audit_events
     WHERE entity_type = 'training_job' AND entity_id = NEW.id AND action = 'accepted'
       AND source = 'api' AND changes ? 'kind'
     ORDER BY id LIMIT 1;
    IF linked_operation IS NOT NULL THEN
        PERFORM public.audit_append(
            jsonb_build_object('actor_type', 'system', 'actor_name', 'Медиасервис',
                               'source', 'media_worker', 'operation_id', linked_operation),
            event_action, 'materials', 'training_job', NEW.id, NULL, event_description, '{}',
            jsonb_build_object('stage', event_action));
    END IF;
    RETURN NULL;
END;
$$;

CREATE TRIGGER audit_training_progress AFTER UPDATE OF observed, running_status ON public.camera_training_jobs
FOR EACH ROW EXECUTE FUNCTION public.audit_training_progress();
