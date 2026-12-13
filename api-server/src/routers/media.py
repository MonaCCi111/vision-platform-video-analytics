from datetime import datetime, timezone
from typing import Annotated, Literal
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from starlette.background import BackgroundTask
from pydantic import BaseModel, Field
from sqlalchemy import select, func, table, column
from sqlalchemy.orm import Session
from ..services.audit_log import begin_audit
from ..database import get_db
from ..db_models import Camera, User
from ..dependencies import get_current_user, is_api_token_authenticated, get_effective_permissions
from ..services.training_access import TrainingAccessPolicy, TrainingAction
from ..services.media_integration.config import MediaSettings
from ..services.media_integration.domain import CollectionRequest, IntegrationError
from ..services.media_integration.models import TrainingJob, MediaBinding
from ..services.media_integration.service import accept_job, jobs_query, public_job, binding_for, camera_for
from ..services.media_integration.domain import is_stale

router = APIRouter(prefix="/cameras", tags=["Camera training"])
registry_router = APIRouter(prefix="/registry-cameras", tags=["Registry training"])


def origin_scope(request: Request):
    return "REGISTRY" if "/registry-cameras/" in request.url.path else "PARKING"



def training_view(request: Request, user: Annotated[User, Depends(get_current_user)]):
    return TrainingAccessPolicy.require(user, TrainingAction.VIEW)


def training_manage(request: Request, user: Annotated[User, Depends(training_view)]):
    return TrainingAccessPolicy.require(user, TrainingAction.COLLECT)


def settings():
    value = MediaSettings.from_env()
    if not value.enabled:
        raise HTTPException(503, detail={"error_description": "Media integration is disabled"})
    value.validate()
    return value


def canonical_camera(db, camera_id, scope):
    if scope == "PARKING":
        from ..services.analysis_modules import linked_registry
        registry_id = linked_registry(db, camera_id)
        if registry_id is not None:
            return registry_id, "REGISTRY"
    return camera_id, scope


def camera_exists(db, camera_id, scope="PARKING"):
    if camera_for(db, camera_id, scope) is None:
        raise HTTPException(404, detail={"error_description": "Camera not found"})


class StartTraining(BaseModel):
    request_id: UUID
    kind: Literal["JPEG", "MP4"]
    duration_seconds: int = Field(default=0, ge=0)
    interval_seconds: int | None = Field(default=None, gt=0)
    starts_at: datetime
    ends_at: datetime | None = None


@router.get("/{camera_id}/media-state")
@registry_router.get("/{camera_id}/media-state")
def media_state(camera_id: int, user: Annotated[User, Depends(training_view)],
                db: Annotated[Session, Depends(get_db)], scope: Annotated[str, Depends(origin_scope)]):
    settings()
    camera_id, scope = canonical_camera(db, camera_id, scope)
    camera_exists(db, camera_id, scope)
    binding = binding_for(db, camera_id, scope)
    if binding is None or not binding.managed:
        return {"mode": "LEGACY", "status": "DIRECT", "stale": False, "checked_at": None}
    return {"owner_scope": scope, "registry_camera_id": camera_id if scope == "REGISTRY" else None,
            "mode": "MANAGED", "status": binding.observed, "checked_at": binding.checked_at,
            "stale": is_stale(binding.checked_at, datetime.now(timezone.utc)), "error_code": binding.error_code}


class ControlTraining(BaseModel):
    action: Literal["pause", "resume", "stop"]
    version: int = Field(ge=0)


@router.get("/training-capabilities")
@registry_router.get("/training-capabilities")
def capabilities(user: Annotated[User, Depends(training_view)]):
    value = MediaSettings.from_env()
    return {"enabled": value.enabled, "camera_sources": ["RTSP", "HLS"],
            "max_recording_seconds": value.max_recording_seconds,
            "source_hosts_configured": True, "allowed_actions": [action.value for action in TrainingAction if TrainingAccessPolicy.allows(user, action)]}


@router.get("/training-jobs")
@registry_router.get("/training-jobs")
def list_training_jobs(
    user: Annotated[User, Depends(training_view)],
    db: Annotated[Session, Depends(get_db)], scope: Annotated[str, Depends(origin_scope)],
    camera_id: int | None = None,
    kind: Literal["JPEG", "MP4"] | None = None,
    status: str | None = None,
    offset: int = 0,
    limit: int = 100,
):
    settings()
    if offset < 0 or limit < 1 or limit > 200:
        raise HTTPException(422, detail={"error_description": "Invalid pagination"})
    catalogue = table("cameras", column("id"), column("name"), schema="camera_registry")
    title_column = catalogue.c.name if scope == "REGISTRY" else Camera.title
    query = (
        select(TrainingJob, MediaBinding.origin_camera_id, title_column)
        .join(MediaBinding, TrainingJob.binding_id == MediaBinding.id)
        .outerjoin(Camera, (Camera.camera_id == MediaBinding.origin_camera_id) & (MediaBinding.origin_scope == "PARKING"))
        .where(MediaBinding.origin_scope == scope)
    )
    if scope == "REGISTRY":
        query = query.outerjoin(catalogue, catalogue.c.id == MediaBinding.origin_camera_id)
    if camera_id is not None:
        query = query.where(MediaBinding.origin_camera_id == camera_id)
    if kind is not None:
        query = query.where(TrainingJob.kind == kind)
    if status:
        query = query.where(TrainingJob.observed == status.upper())
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.execute(
        query.order_by(TrainingJob.created_at.desc(), TrainingJob.id).offset(offset).limit(limit)
    ).all()
    now = datetime.now(timezone.utc)
    items = []
    for job, origin_id, title in rows:
        item = public_job(job, now)
        item.update({
            "camera_id": origin_id,
            "camera_title": title,
            "archive_ready": job.export_status == "SUCCEEDED" and bool(job.export_id),
            "can_export": bool(job.collection_id),
        })
        items.append(item)
    return {"items": items, "total": total, "offset": offset, "limit": limit}


@router.get("/{camera_id}/training")
@registry_router.get("/{camera_id}/training")
def list_jobs(camera_id: int, user: Annotated[User, Depends(training_view)],
              db: Annotated[Session, Depends(get_db)], scope: Annotated[str, Depends(origin_scope)], offset: int = 0):
    settings()
    camera_id, scope = canonical_camera(db, camera_id, scope)
    camera_exists(db, camera_id, scope)
    if offset < 0:
        raise HTTPException(422, detail={"error_description": "Invalid offset"})
    rows = db.scalars(jobs_query(camera_id, scope).order_by(TrainingJob.created_at.desc(), TrainingJob.id)
                      .offset(offset).limit(100)).all()
    now = datetime.now(timezone.utc)
    return [public_job(row, now) for row in rows]


@router.post("/{camera_id}/training", status_code=202)
@registry_router.post("/{camera_id}/training", status_code=202)
def start(camera_id: int, body: StartTraining, user: Annotated[User, Depends(training_manage)],
          db: Annotated[Session, Depends(get_db)], scope: Annotated[str, Depends(origin_scope)]):
    begin_audit(db, user, "training")
    config = settings()
    camera_id, scope = canonical_camera(db, camera_id, scope)
    try:
        row = accept_job(db, camera_id, str(body.request_id), CollectionRequest(
            body.kind, body.duration_seconds, body.interval_seconds, body.starts_at, body.ends_at), config, scope)
        db.commit()
        return public_job(row, datetime.now(timezone.utc))
    except IntegrationError as error:
        db.rollback()
        code = 404 if error.code == "CAMERA_NOT_FOUND" else 409 if error.code in (
            "IDEMPOTENCY_CONFLICT", "PLAN_ALREADY_EXISTS", "CAMERA_INACTIVE") else 422
        raise HTTPException(code, detail={"error_description": error.code}) from None


@router.post("/{camera_id}/training/{job_id}/control", status_code=202)
@registry_router.post("/{camera_id}/training/{job_id}/control", status_code=202)
def control(camera_id: int, job_id: UUID, body: ControlTraining,
            user: Annotated[User, Depends(training_manage)], db: Annotated[Session, Depends(get_db)], scope: Annotated[str, Depends(origin_scope)]):
    begin_audit(db, user, "training")
    settings()
    camera_id, scope = canonical_camera(db, camera_id, scope)
    camera = camera_for(db, camera_id, scope, lock=True)
    if camera is None:
        raise HTTPException(404, detail={"error_description": "Camera not found"})
    row = db.scalar(jobs_query(camera_id, scope).where(TrainingJob.id == str(job_id)).with_for_update(of=TrainingJob))
    if row is None:
        raise HTTPException(404, detail={"error_description": "Training job not found"})
    if row.version != body.version:
        raise HTTPException(409, detail={"error_description": "VERSION_CONFLICT"})
    if row.desired == "STOPPED" or row.observed in ("SUCCEEDED", "FAILED", "CANCELLED", "STOPPED", "COMPLETED"):
        raise HTTPException(409, detail={"error_description": "JOB_TERMINAL"})
    if body.action != "stop" and row.interval_seconds is None:
        raise HTTPException(409, detail={"error_description": "ONCE_CANNOT_PAUSE"})
    if body.action == "resume" and not camera.is_active:
        raise HTTPException(409, detail={"error_description": "CAMERA_INACTIVE"})
    row.desired = {"pause": "PAUSED", "resume": "ACTIVE", "stop": "STOPPED"}[body.action]
    row.version += 1
    db.commit()
    return public_job(row, datetime.now(timezone.utc))


class ExportTraining(BaseModel):
    request_id: UUID


@router.post("/{camera_id}/training/{job_id}/export", status_code=202)
@registry_router.post("/{camera_id}/training/{job_id}/export", status_code=202)
def export(camera_id: int, job_id: UUID, body: ExportTraining,
           user: Annotated[User, Depends(training_manage)], db: Annotated[Session, Depends(get_db)], scope: Annotated[str, Depends(origin_scope)]):
    begin_audit(db, user, "training")
    settings()
    camera_id, scope = canonical_camera(db, camera_id, scope)
    camera_exists(db, camera_id, scope)
    row = db.scalar(jobs_query(camera_id, scope).where(TrainingJob.id == str(job_id)).with_for_update(of=TrainingJob))
    if row is None:
        raise HTTPException(404, detail={"error_description": "Training job not found"})
    if row.export_request_id == str(body.request_id):
        return public_job(row, datetime.now(timezone.utc))
    if not row.collection_id:
        raise HTTPException(409, detail={"error_description": "COLLECTION_NOT_READY"})
    if row.export_status in ("PENDING", "QUEUED", "RUNNING", "UNKNOWN"):
        raise HTTPException(409, detail={"error_description": "EXPORT_ALREADY_PENDING"})
    row.export_request_id = str(body.request_id)
    row.export_until = datetime.now(timezone.utc)
    row.export_id = None
    row.export_status = "PENDING"
    row.export_error = None
    db.commit()
    return public_job(row, datetime.now(timezone.utc))


@router.get("/{camera_id}/training/{job_id}/archive")
@registry_router.get("/{camera_id}/training/{job_id}/archive")
def archive(camera_id: int, job_id: UUID, user: Annotated[User, Depends(training_manage)],
            db: Annotated[Session, Depends(get_db)], scope: Annotated[str, Depends(origin_scope)]):
    config = settings()
    camera_id, scope = canonical_camera(db, camera_id, scope)
    camera_exists(db, camera_id, scope)
    row = db.scalar(jobs_query(camera_id, scope).where(TrainingJob.id == str(job_id)))
    if row is None or row.export_status != "SUCCEEDED" or not row.export_id:
        raise HTTPException(409, detail={"error_description": "ARCHIVE_NOT_READY"})
    identifier = str(UUID(row.export_id))
    db.rollback()  # Release transaction before reading the remote file.
    from parktrack_media.transport import UrllibTransport
    try:
        response = UrllibTransport().request("GET", f"{config.control_url}/api/exports/{identifier}/content",
            {"Authorization": f"Bearer {config.token}"} if config.token else {}, None, 30)
    except Exception:
        raise HTTPException(503, detail={"error_description": "ARCHIVE_UNAVAILABLE"}) from None
    if response.status != 200:
        response.close()
        raise HTTPException(503, detail={"error_description": "ARCHIVE_UNAVAILABLE"})
    def chunks():
        try:
            while chunk := response.read(65536):
                yield chunk
        finally:
            response.close()
    return StreamingResponse(chunks(), media_type="application/zip", background=BackgroundTask(response.close),
        headers={"Content-Disposition": f'attachment; filename="training-{job_id}.zip"',
                 "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})
