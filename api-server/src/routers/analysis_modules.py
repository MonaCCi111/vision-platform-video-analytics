"""Module attachments and authenticated material references for the camera catalogue."""
from typing import Annotated
from uuid import UUID
import re
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, Header, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session
from ..services.audit_log import begin_audit
from ..database import get_db
from ..db_models import User
from ..dependencies import get_current_user, get_effective_permissions, is_api_token_authenticated
from ..schemas.cameras import CreateCameraRequest
from ..services import analysis_modules as service
from ..services.camera_access import CameraAccessPolicy, CameraAction
from ..services.media_integration.models import TrainingJob
from ..services.media_integration.domain import IntegrationError, is_stale
from ..services.media_integration.service import camera_for, binding_for, jobs_query, public_job
from .media import settings, archive
from ..services.training_access import TrainingAccessPolicy, TrainingAction

router = APIRouter(tags=["Camera analysis modules"])


def viewer(user: Annotated[User, Depends(get_current_user)]):
    if is_api_token_authenticated(user) or "admin.camera_registry.view" not in get_effective_permissions(user):
        raise HTTPException(403, "Camera registry view permission required")
    return user


def manager(user: Annotated[User, Depends(viewer)]):
    if "admin.camera_registry.manage" not in get_effective_permissions(user):
        raise HTTPException(403, "Camera registry manage permission required")
    return user


class ModuleInput(BaseModel):
    code: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,63}$")
    name: str = Field(min_length=1, max_length=200)


class ParkingSettings(CreateCameraRequest):
    # Source always comes from the catalogue, never from the request body.
    source: str = ""


class Attachment(BaseModel):
    parking: ParkingSettings | None = None


@router.get("/analysis-modules")
def modules(user: Annotated[User, Depends(viewer)], db: Annotated[Session, Depends(get_db)]):
    return [dict(row) for row in db.execute(text("SELECT code,name FROM analysis_modules ORDER BY name")).mappings()]


@router.post("/analysis-modules", status_code=201)
def register_module(body: ModuleInput, user: Annotated[User, Depends(manager)], db: Annotated[Session, Depends(get_db)]):
    begin_audit(db, user, "module")
    existing = db.execute(text("INSERT INTO analysis_modules(code,name) VALUES (:code,:name) "
                               "ON CONFLICT(code) DO UPDATE SET name=analysis_modules.name RETURNING name"), body.model_dump()).scalar()
    if existing != body.name:
        db.rollback()
        raise HTTPException(409, "Module code already registered with another name")
    db.commit()
    return body


@router.get("/registry-cameras/{camera_id}/module-context")
def module_context(camera_id: int, user: Annotated[User, Depends(viewer)], db: Annotated[Session, Depends(get_db)]):
    row = db.execute(text("SELECT id,name,city,lat,lon,resolution FROM camera_registry.cameras WHERE id=:id"), {"id": camera_id}).mappings().first()
    if row is None:
        raise HTTPException(404, "Camera not found")
    return dict(row)


@router.get("/registry-cameras/{camera_id}/modules")
def attachments(camera_id: int, user: Annotated[User, Depends(viewer)], db: Annotated[Session, Depends(get_db)]):
    if camera_for(db, camera_id, "REGISTRY") is None:
        raise HTTPException(404, "Camera not found")
    return [dict(row) for row in db.execute(text("""SELECT l.*,m.name FROM camera_analysis_modules l
       JOIN analysis_modules m ON m.code=l.module_code WHERE origin_registry_id=:id ORDER BY m.name"""), {"id": camera_id}).mappings()]


@router.put("/registry-cameras/{camera_id}/modules/{module_code}")
def attach(camera_id: int, module_code: str, body: Attachment, user: Annotated[User, Depends(manager)],
           db: Annotated[Session, Depends(get_db)]):
    if module_code == "parking" and not CameraAccessPolicy.allows(user.global_role, CameraAction.TRAIN):
        raise HTTPException(403, "Parking administration permission required")
    try:
        begin_audit(db, user, "module")
        result = service.attach(db, camera_id, module_code, body, user, settings())
        db.commit()
        return result
    except IntegrationError as error:
        db.rollback()
        raise HTTPException(404 if error.code.endswith("NOT_FOUND") else 422, error.code) from None


@router.delete("/registry-cameras/{camera_id}/modules/{module_code}", status_code=204)
def detach(camera_id: int, module_code: str, user: Annotated[User, Depends(manager)], db: Annotated[Session, Depends(get_db)]):
    if module_code == "parking" and not CameraAccessPolicy.allows(user.global_role, CameraAction.TRAIN):
        raise HTTPException(403, "Parking administration permission required")
    try:
        begin_audit(db, user, "module")
        service.detach(db, camera_id, module_code, settings())
        db.commit()
    except IntegrationError as error:
        db.rollback()
        raise HTTPException(404, error.code) from None


def material_user(camera_id: int, user, db, module_code):
    if is_api_token_authenticated(user):
        if not module_code or not db.execute(text("SELECT 1 FROM camera_analysis_modules WHERE registry_camera_id=:id AND module_code=:code AND enabled"),
                                            {"id": camera_id, "code": module_code}).scalar():
            raise HTTPException(403, "An active module link and X-Analysis-Module header are required")
    elif "admin.camera_registry.view" not in get_effective_permissions(user):
        raise HTTPException(403, "Camera registry view permission required")
    if camera_for(db, camera_id, "REGISTRY") is None:
        raise HTTPException(404, "Camera not found")


@router.get("/registry-cameras/{camera_id}/materials")
def materials(camera_id: int, request: Request, user: Annotated[User, Depends(get_current_user)],
              db: Annotated[Session, Depends(get_db)], module_code: Annotated[str | None, Header(alias="X-Analysis-Module")] = None):
    material_user(camera_id, user, db, module_code)
    base = f"/api/v1/registry-cameras/{camera_id}/materials"
    binding = binding_for(db, camera_id, "REGISTRY")
    now = datetime.now(timezone.utc)
    can_download = TrainingAccessPolicy.allows(user, TrainingAction.DOWNLOAD)
    jobs = db.scalars(jobs_query(camera_id, "REGISTRY").order_by(TrainingJob.created_at.desc()).limit(100)).all() if can_download else []
    return {"version": 1, "camera_id": camera_id, "authentication": "Bearer JWT or service API_TOKEN with X-Analysis-Module",
            "stream": {"url": base+"/stream/index.m3u8", "content_type": "application/vnd.apple.mpegurl",
                       "ready": bool(binding and binding.remote_id and binding.observed == "RUNNING" and not is_stale(binding.checked_at, now))},
            "snapshot": {"url": base+"/snapshot.jpg", "content_type": "image/jpeg"},
            "archives": [{"job_id": job.id,"kind": job.kind,"status": job.export_status,
                "url": base+f"/archives/{job.id}" if can_download and job.export_id and job.export_status == "SUCCEEDED" else None,
                "content_type": "application/zip"} for job in jobs]}


def remote_material(db, camera_id, path, content_type):
    config = settings()
    binding = binding_for(db, camera_id, "REGISTRY")
    if not binding or not binding.remote_id:
        raise HTTPException(409, "Media source is being prepared; attach the camera to a module first")
    identifier = str(UUID(binding.remote_id))
    db.rollback()
    from parktrack_media.transport import UrllibTransport
    try:
        response = UrllibTransport().request("GET", config.control_url+path.format(id=identifier),
            {"Authorization": "Bearer "+config.token} if config.token else {}, None, 15)
        try:
            if response.status != 200:
                raise HTTPException(503, "Camera material is temporarily unavailable")
            body = response.read(32 * 1024 * 1024 + 1)
            if len(body) > 32 * 1024 * 1024:
                raise HTTPException(502, "Media fragment exceeds the transfer limit")
        finally:
            response.close()
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(503, "Media service unavailable") from None
    return Response(body, media_type=content_type, headers={"Cache-Control": "no-store"})


@router.get("/registry-cameras/{camera_id}/materials/snapshot.jpg")
def snapshot(camera_id: int, user: Annotated[User, Depends(get_current_user)], db: Annotated[Session, Depends(get_db)],
             module_code: Annotated[str | None, Header(alias="X-Analysis-Module")] = None):
    material_user(camera_id, user, db, module_code)
    return remote_material(db, camera_id, "/api/cameras/{id}/snapshot", "image/jpeg")


@router.get("/registry-cameras/{camera_id}/materials/stream/{filename}")
def stream(camera_id: int, filename: str, user: Annotated[User, Depends(get_current_user)], db: Annotated[Session, Depends(get_db)],
           module_code: Annotated[str | None, Header(alias="X-Analysis-Module")] = None):
    material_user(camera_id, user, db, module_code)
    if not re.fullmatch(r"(?:index\.m3u8|[A-Za-z0-9_-]+\.ts)", filename):
        raise HTTPException(404)
    return remote_material(db, camera_id, "/streams/cameras/{id}/"+filename,
                           "application/vnd.apple.mpegurl" if filename.endswith('.m3u8') else "video/mp2t")


@router.get("/registry-cameras/{camera_id}/materials/archives/{job_id}")
def download(camera_id: int, job_id: UUID, user: Annotated[User, Depends(get_current_user)], db: Annotated[Session, Depends(get_db)],
             module_code: Annotated[str | None, Header(alias="X-Analysis-Module")] = None):
    material_user(camera_id, user, db, module_code)
    TrainingAccessPolicy.require(user, TrainingAction.DOWNLOAD)
    return archive(camera_id, job_id, user, db, "REGISTRY")
