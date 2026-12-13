"""Local use cases. No remote calls and no commits: caller owns the transaction."""
from datetime import datetime, timezone
import hashlib
import json
from uuid import UUID, uuid4
from sqlalchemy import select, exists, and_, or_, text, table, column
from ...db_models import Camera
from .config import MediaSettings
from .domain import CollectionRequest, IntegrationError, source_type, iso, is_stale
from .models import MediaBinding, TrainingJob


def camera_for(db, camera_id, scope="PARKING", *, lock=False):
    if scope == "PARKING":
        query = select(Camera).where(Camera.camera_id == camera_id)
        return db.scalar(query.with_for_update() if lock else query)
    from types import SimpleNamespace
    # Shares the catalogue row lock with its CRUD and the lifecycle trigger.
    if lock:
        db.execute(text("SELECT pg_advisory_xact_lock(7173, :id)"), {"id": camera_id})
    row = db.execute(text("SELECT id, name, stream_url FROM camera_registry.cameras WHERE id=:id" +
                          (" FOR UPDATE" if lock else "")), {"id": camera_id}).mappings().first()
    if row is None:
        return None
    return SimpleNamespace(camera_id=row["id"], title=row["name"], source=row["stream_url"] or "", is_active=True)


def binding_for(db, camera_id, scope="PARKING"):
    if scope == "PARKING":
        from ..analysis_modules import linked_registry
        registry_id = linked_registry(db, camera_id)
        if registry_id is not None:
            return binding_for(db, registry_id, "REGISTRY")
    condition = MediaBinding.camera_id == camera_id if scope == "PARKING" else and_(
        MediaBinding.origin_camera_id == camera_id, MediaBinding.registry_current.is_(True))
    return db.scalar(select(MediaBinding).where(MediaBinding.origin_scope == scope, condition))


def new_binding(db, camera, settings, *, managed=False, scope="PARKING"):
    kind = source_type(camera.source)
    binding = MediaBinding(id=str(uuid4()), camera_id=camera.camera_id if scope == "PARKING" else None, origin_camera_id=camera.camera_id,
                           origin_scope=scope, registry_current=scope == "REGISTRY", source=camera.source, source_type=kind, managed=managed,
                           inference_desired=managed and camera.is_active)
    if scope == "REGISTRY":
        # Reuse the catalogue adapter's existing Java network source if present.
        binding.remote_id = db.execute(text("SELECT source_id FROM camera_registry.media_links "
            "WHERE camera_id=:id AND kind='cameras'"), {"id": camera.camera_id}).scalar()
    db.add(binding)
    db.flush()
    return binding


def parking_creation_payload(body, user_id):
    return {"name": body.title,"stream_url":body.source,"lat":body.latitude,"lon":body.longitude,
            "notes":body.address,"parking":body.model_dump(exclude={"request_id"}),"creator":user_id}


def parking_creation_replay(db,request_id,payload):
    if request_id is None: return None
    db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended('camera-create:' || CAST(:id AS text),0))"),{"id":request_id})
    row=db.execute(text("SELECT camera_id,payload FROM camera_registry.creation_requests WHERE request_id=:id"),{"id":request_id}).mappings().first()
    if row is None: return None
    if row['payload']!=payload: raise IntegrationError("IDEMPOTENCY_CONFLICT")
    parking_id=db.execute(text("SELECT parking_camera_id FROM camera_analysis_modules WHERE origin_registry_id=:id AND module_code='parking'"),{"id":row['camera_id']}).scalar()
    if parking_id is None: raise IntegrationError("CAMERA_ALREADY_REMOVED")
    return db.get(Camera,parking_id)


def on_created(db, camera, settings, *, request_id=None, creation_payload=None):
    try:
        kind = source_type(camera.source)
    except IntegrationError:
        if settings.enabled:
            raise
        # Preserve main's legacy file/image creation and editing contract.
        return
    payload = {"name": camera.title, "stream_url": camera.source,
               "lat": camera.latitude, "lon": camera.longitude, "notes": camera.address}
    registry_id = db.execute(text("SELECT camera_registry.create_camera(CAST(:data AS jsonb),CAST(:request AS uuid))"),
                             {"data": json.dumps(creation_payload or payload),"request":request_id}).scalar_one()
    db.execute(text("UPDATE camera_registry.cameras SET resolution=:resolution,stream_format=:kind WHERE id=:id"),
               {"id": registry_id, "resolution": f"{camera.image_width}x{camera.image_height}", "kind": kind})
    db.execute(text("INSERT INTO camera_analysis_modules(id,registry_camera_id,origin_registry_id,module_code,parking_camera_id) "
                    "VALUES (:key,:id,:id,'parking',:parking)"),
               {"key": str(uuid4()), "id": registry_id, "parking": camera.camera_id})
    if settings.enabled:
        origin = camera_for(db,registry_id,"REGISTRY",lock=True)
        new_binding(db, origin, settings, managed=True, scope="REGISTRY")


def on_changed(db, camera, values, settings):
    from ..analysis_modules import parking_change
    if parking_change(db, camera, values, settings):
        return
    if not settings.enabled:
        return
    binding = binding_for(db, camera.camera_id)
    if binding is None:
        return  # A legacy edit never implicitly migrates a camera.
    source_changed = "source" in values and values["source"] != camera.source
    jobs = db.scalars(select(TrainingJob).where(TrainingJob.binding_id == binding.id)).all()
    if source_changed:
        # Validate before making any local changes. The original binding survives
        # as a tombstone so the worker can stop its consumer and old plans.
        kind = source_type(values["source"]) if binding.managed else None
        for job in jobs:
            job.desired = "STOPPED"
            job.version += 1
        binding.camera_id = None
        binding.inference_desired = False
        db.flush()
        if binding.managed:
            db.add(MediaBinding(id=str(uuid4()), camera_id=camera.camera_id, origin_camera_id=camera.camera_id,
                                source=values["source"], source_type=kind, managed=True,
                                inference_desired=values.get("is_active", camera.is_active)))
    elif "is_active" in values:
        binding.inference_desired = binding.managed and values["is_active"]
        if not values["is_active"]:
            for job in jobs:
                if job.desired == "ACTIVE":
                    job.desired = "PAUSED" if job.interval_seconds is not None else "STOPPED"
                    job.version += 1
        # Reactivation does not silently resume plans paused by a user.


def on_deleted(db, camera, settings):
    from ..analysis_modules import parking_deleted
    if parking_deleted(db, camera, settings):
        return
    if not settings.enabled:
        return
    binding = binding_for(db, camera.camera_id)
    if binding:
        binding.camera_id = None
        binding.inference_desired = False
        for job in db.scalars(select(TrainingJob).where(TrainingJob.binding_id == binding.id)):
            job.desired = "STOPPED"
            job.version += 1


def accept_job(db, camera_id: int, identifier: str, request: CollectionRequest, settings: MediaSettings, scope="PARKING"):
    request.validate(settings.max_recording_seconds)
    # Same lock is taken by source updates/deletion, so a request cannot attach
    # to an obsolete source while an edit commits.
    camera = camera_for(db, camera_id, scope, lock=True)
    if camera is None:
        raise IntegrationError("CAMERA_NOT_FOUND")
    payload = {"camera_id": camera_id, "kind": request.kind, "duration": request.duration_seconds,
               "interval": request.interval_seconds, "starts": iso(request.starts_at),
               "ends": iso(request.ends_at) if request.ends_at else None}
    if scope != "PARKING":
        payload["scope"] = scope
    fingerprint = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
    existing = db.get(TrainingJob, identifier)
    if existing:
        if existing.request_hash != fingerprint:
            raise IntegrationError("IDEMPOTENCY_CONFLICT")
        return existing
    if not camera.is_active:
        raise IntegrationError("CAMERA_INACTIVE")
    binding = binding_for(db, camera_id, scope) or new_binding(db, camera, settings, scope=scope)
    if request.interval_seconds is not None:
        duplicate = db.scalar(select(TrainingJob.id).where(
            TrainingJob.binding_id == binding.id, TrainingJob.kind == request.kind,
            TrainingJob.interval_seconds.is_not(None), TrainingJob.desired != "STOPPED",
            TrainingJob.observed.not_in(("STOPPED", "COMPLETED", "FAILED", "CANCELLED"))))
        if duplicate:
            raise IntegrationError("PLAN_ALREADY_EXISTS")
    job = TrainingJob(id=identifier, binding_id=binding.id, request_hash=fingerprint, kind=request.kind,
                      duration_seconds=request.duration_seconds, interval_seconds=request.interval_seconds,
                      starts_at=request.starts_at, ends_at=request.ends_at)
    db.add(job)
    db.flush()
    return job


def jobs_query(camera_id, scope="PARKING"):
    # Historical bindings remain visible after source changes.
    return select(TrainingJob).join(MediaBinding).where(MediaBinding.origin_camera_id == camera_id, MediaBinding.origin_scope == scope)


def public_job(job, now):
    return {"id": job.id, "kind": job.kind, "duration_seconds": job.duration_seconds,
            "interval_seconds": job.interval_seconds, "starts_at": job.starts_at, "ends_at": job.ends_at,
            "desired": job.desired, "status": job.observed, "version": job.version,
            "running_status": job.running_status,
            "export_status": job.export_status, "export_error": job.export_error,
            "error_code": job.error_code, "checked_at": job.checked_at,
            "stale": is_stale(job.checked_at, now), "created_at": job.created_at}


def resolve_source(db, camera, settings, now):
    if not settings.enabled:
        return camera.source
    binding = binding_for(db, camera.camera_id)
    if binding is None or not binding.managed:
        return camera.source
    if not binding.remote_id or binding.observed != "RUNNING" or is_stale(binding.checked_at, now):
        return None
    return _stream_url(settings, UUID(binding.remote_id))


def _stream_url(settings, remote_id: UUID) -> str:
    return f"{settings.stream_url}/streams/cameras/{remote_id}/index.m3u8"


def resolve_live_source(db, camera, settings) -> str | None:
    """Use Java readiness for a single live read after releasing the read transaction."""
    configured_source = camera.source
    binding = binding_for(db, camera.camera_id) if settings.enabled else None
    managed = binding is not None and binding.managed
    remote_id = binding.remote_id if managed and camera.is_active else None
    db.rollback()

    if not managed:
        return configured_source
    if not remote_id:
        return None

    from parktrack_media import MediaError, TransportError
    try:
        source_id = UUID(remote_id)
        state = settings.client(timeout=2, retries=0).hls_status(str(source_id))
    except (MediaError, TransportError, ValueError):
        return None
    if isinstance(state, dict) and state.get("observed") == "RUNNING" and state.get("ready") is True:
        return _stream_url(settings, source_id)
    return None


def filter_cameras(query, training, settings, now):
    if not training:
        return query
    if not settings.enabled:
        raise IntegrationError("MEDIA_DISABLED")
    from datetime import timedelta
    allowed = {"JPEG", "MP4", "ANY", "BOTH", "RUNNING_JPEG", "RUNNING_MP4", "RUNNING_ANY", "UNKNOWN"}
    if training not in allowed:
        raise IntegrationError("INVALID_TRAINING_FILTER")
    def matches(kind=None, running=False, unknown=False):
        links = table("camera_analysis_modules", column("parking_camera_id"), column("origin_registry_id"))
        shared_origin = exists(select(1).select_from(links).where(
            links.c.parking_camera_id == Camera.camera_id,
            links.c.origin_registry_id == MediaBinding.origin_camera_id)).correlate(Camera, MediaBinding)
        same_camera = or_(and_(MediaBinding.origin_scope == "PARKING", MediaBinding.origin_camera_id == Camera.camera_id),
                          and_(MediaBinding.origin_scope == "REGISTRY", shared_origin))
        conditions = [same_camera, TrainingJob.binding_id == MediaBinding.id]
        if kind:
            conditions.append(TrainingJob.kind == kind)
        if unknown:
            conditions.extend([TrainingJob.desired != "STOPPED",
                               TrainingJob.observed.not_in(("SUCCEEDED", "FAILED", "CANCELLED", "COMPLETED", "STOPPED")),
                               or_(TrainingJob.checked_at.is_(None), TrainingJob.checked_at < now-timedelta(seconds=60),
                                   TrainingJob.observed == "UNKNOWN")])
        else:
            conditions.extend([TrainingJob.checked_at >= now-timedelta(seconds=60), TrainingJob.observed != "UNKNOWN"])
            if running:
                conditions.append(TrainingJob.running_status.in_(("RUNNING", "CANCELLING", "FINALIZING")))
            else:
                conditions.extend([TrainingJob.interval_seconds.is_not(None), TrainingJob.desired == "ACTIVE",
                                   TrainingJob.observed == "ACTIVE"])
        return exists(select(1).select_from(MediaBinding, TrainingJob).where(*conditions).correlate(Camera))
    if training == "UNKNOWN":
        expression = matches(unknown=True)
    elif training == "BOTH":
        expression = and_(matches("JPEG"), matches("MP4"))
    elif training.startswith("RUNNING_"):
        kind = training.removeprefix("RUNNING_")
        expression = matches(None if kind == "ANY" else kind, running=True)
    else:
        expression = matches(None if training == "ANY" else training)
    return query.filter(expression)
