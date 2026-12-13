from __future__ import annotations

from io import BytesIO
from datetime import datetime, timezone
from typing import Annotated, Literal

import cv2
import numpy as np
import requests
from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import Response, StreamingResponse
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..services.audit_log import begin_audit
from ..database import get_db
from ..db_models import Camera, DataSource, GlobalRole, OccupancyObservation, Partner, User
from ..dependencies import require
from ..services.media_integration.config import MediaSettings
from ..services.media_integration.domain import IntegrationError
from ..services.media_integration import service as media_service
from ..services.snapshot_storage import (
    SnapshotInvalidError,
    SnapshotNotConfiguredError,
    SnapshotNotFoundError,
    SnapshotUnavailableError,
    read_snapshot_from_metadata,
    snapshot_reference_from_metadata,
)
from ..schemas.cameras import (
    CameraMapItemResponse,
    CameraNextResponse,
    CameraResponse,
    CreateCameraRequest,
    UpdateCameraRequest,
)

router = APIRouter(prefix="/cameras", tags=["Cameras"])


def _media_hook(operation, *args, **kwargs):
    try:
        return operation(*args, MediaSettings.from_env(), **kwargs)
    except IntegrationError as error:
        raise HTTPException(422, detail={"error_description": error.code}) from None


SNAPSHOT_IMAGE_RESPONSES = {
    200: {
        "description": "JPEG camera snapshot",
        "content": {
            "image/jpeg": {
                "schema": {"type": "string", "format": "binary"},
            }
        },
    }
}


# ---------------------------------------------------------------------------
# Serialization
# ---------------------------------------------------------------------------

def _serialize(c: Camera) -> CameraResponse:
    return CameraResponse(
        address=c.address,
        camera_id=c.camera_id,
        title=c.title,
        source=c.source,
        image_width=c.image_width,
        image_height=c.image_height,
        calib=c.calib,
        latitude=c.latitude,
        longitude=c.longitude,
        partner_id=c.partner_id,
        created_by_user_id=c.created_by_user_id,
        is_active=c.is_active,
        last_snapshot_at=c.last_snapshot_at,
        created_at=c.created_at,
        updated_at=c.updated_at,
    )


def _serialize_map(c: Camera) -> CameraMapItemResponse:
    return CameraMapItemResponse(
        camera_id=c.camera_id,
        title=c.title,
        latitude=c.latitude,
        longitude=c.longitude,
        partner_id=c.partner_id,
        is_active=c.is_active,
    )


def _serialize_next(c: Camera, resolved_source: str | None = None) -> CameraNextResponse:
    return CameraNextResponse(
        camera_id=c.camera_id,
        source=resolved_source if resolved_source is not None else c.source,
        image_width=c.image_width,
        image_height=c.image_height,
        calib=c.calib,
        partner_id=c.partner_id,
        is_active=c.is_active,
    )


# ---------------------------------------------------------------------------
# Common camera access helpers
# ---------------------------------------------------------------------------

def _get_camera_or_404(db: Session, camera_id: int) -> Camera:
    camera = db.query(Camera).filter(Camera.camera_id == camera_id).one_or_none()
    if camera is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error_description": "Camera not found"},
        )
    return camera


def _active_partner_ids(user: User) -> set[int]:
    return {
        membership.partner_id
        for membership in user.memberships
        if getattr(membership.partner, "is_active", True)
    }


def _has_global_camera_access(user: User) -> bool:
    return user.global_role in {GlobalRole.admin, GlobalRole.reviewer}


def _scope_camera_query(query, user: User):
    if _has_global_camera_access(user):
        return query

    partner_ids = _active_partner_ids(user)
    if not partner_ids:
        return query.filter(Camera.camera_id.in_([]))

    return query.filter(Camera.partner_id.in_(partner_ids))


def _ensure_camera_visible(camera: Camera, user: User):
    if _has_global_camera_access(user):
        return

    if camera.partner_id not in _active_partner_ids(user):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error_description": "Camera not found"},
        )

def _normalize_partner_id_for_camera(
    body: CreateCameraRequest,
    user: User,
) -> int | None:
    if _has_global_camera_access(user):
        return body.partner_id

    partner_ids = _active_partner_ids(user)

    if body.partner_id is None:
        if len(partner_ids) == 1:
            return next(iter(partner_ids))

        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"error_description": "partner_id is required for partner camera creation"},
        )

    if body.partner_id not in partner_ids:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"error_description": "Cannot manage cameras for this partner"},
        )

    return body.partner_id


# ---------------------------------------------------------------------------
# GET /cameras
# ---------------------------------------------------------------------------

@router.get("", response_model=list[CameraResponse] | list[CameraMapItemResponse])
def list_cameras(
    current_user: Annotated[User, require("cameras.view")],
    db: Annotated[Session, Depends(get_db)],
    q: str | None = None,
    partner_id: int | None = None,
    is_active: bool | None = None,
    bbox: str | None = None,  # "min_lon,min_lat,max_lon,max_lat"
    view: str = "full",
    training: str | None = None,
):
    query = _scope_camera_query(db.query(Camera), current_user)

    if q:
        query = query.filter(Camera.title.icontains(q))

    if partner_id is not None:
        query = query.filter(Camera.partner_id == partner_id)

    if is_active is not None:
        query = query.filter(Camera.is_active == is_active)

    if bbox:
        try:
            min_lon, min_lat, max_lon, max_lat = map(float, bbox.split(","))
        except ValueError:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"error_description": "bbox must be min_lon,min_lat,max_lon,max_lat"},
            )

        query = (
            query
            .filter(Camera.longitude >= min_lon)
            .filter(Camera.latitude >= min_lat)
            .filter(Camera.longitude <= max_lon)
            .filter(Camera.latitude <= max_lat)
        )

    if training:
        from ..services.training_access import TrainingAccessPolicy, TrainingAction
        TrainingAccessPolicy.require(current_user, TrainingAction.VIEW)
    try:
        query = media_service.filter_cameras(query, training, MediaSettings.from_env(), datetime.now(timezone.utc))
    except IntegrationError as error:
        raise HTTPException(422, detail={"error_description": error.code}) from None
    cameras = query.order_by(Camera.camera_id).all()

    if view == "map":
        return [_serialize_map(c) for c in cameras]

    return [_serialize(c) for c in cameras]


# ---------------------------------------------------------------------------
# GET /cameras/next
# Должен быть ДО /{camera_id}, иначе FastAPI съедает маршрут.
# ---------------------------------------------------------------------------

_camera_cursor: dict[str, int] = {"index": 0}


@router.get("/next", response_model=CameraNextResponse)
def get_next_camera(
    current_user: Annotated[User, require("cameras.view")],
    db: Annotated[Session, Depends(get_db)],
):
    cameras = (
        _scope_camera_query(db.query(Camera), current_user)
        .filter(Camera.is_active.is_(True))
        .order_by(Camera.camera_id)
        .all()
    )

    settings = MediaSettings.from_env()
    now = datetime.now(timezone.utc)
    available = [(camera, media_service.resolve_source(db, camera, settings, now)) for camera in cameras]
    available = [(camera, source) for camera, source in available if source is not None]
    if not available:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error_description": "No cameras added"},
        )

    idx = _camera_cursor["index"] % len(available)
    camera, resolved_source = available[idx]
    _camera_cursor["index"] = idx + 1

    return _serialize_next(camera, resolved_source)


# ---------------------------------------------------------------------------
# POST /cameras/new
# ---------------------------------------------------------------------------

@router.post("/new", status_code=status.HTTP_201_CREATED, response_model=CameraResponse)
def create_camera(
    body: CreateCameraRequest,
    current_user: Annotated[User, require("cameras.create")],
    db: Annotated[Session, Depends(get_db)],
):
    begin_audit(db, current_user, "camera")
    creation_payload=media_service.parking_creation_payload(body,current_user.user_id)
    try:
        replay=media_service.parking_creation_replay(db,body.request_id,creation_payload)
    except IntegrationError as error:
        raise HTTPException(409,detail={"error_description":error.code}) from None
    if replay is not None:
        _ensure_camera_visible(replay,current_user)
        return _serialize(replay)
    if db.query(Camera).filter(Camera.title == body.title).one_or_none():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"error_description": "Camera with this title already exists"},
        )

    partner_id = _normalize_partner_id_for_camera(body, current_user)

    if partner_id is not None:
        partner = db.query(Partner).filter(Partner.partner_id == partner_id).one_or_none()
        if partner is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"error_description": "Partner not found"},
            )

    camera = Camera(
        title=body.title,
        address=body.address,
        source=body.source,
        image_width=body.image_width,
        image_height=body.image_height,
        calib=body.calib,
        latitude=body.latitude,
        longitude=body.longitude,
        partner_id=partner_id,
        created_by_user_id=current_user.user_id,
        is_active=True,
    )

    try:
        db.add(camera)
        db.flush()

        source = DataSource(
            partner_id=camera.partner_id,
            created_by_user_id=current_user.user_id,
            source_type="camera_stream",
            entity_type="camera",
            entity_id=camera.camera_id,
            title=camera.title,
            status="active",
            is_active=True,
        )

        db.add(source)
        _media_hook(media_service.on_created, db, camera, request_id=body.request_id, creation_payload=creation_payload)
        db.commit()
        db.refresh(camera)
    except IntegrityError:
        db.rollback()
        raise HTTPException(409,detail={"error_description":"Camera already exists or creation conflicts with current data"}) from None

    return _serialize(camera)


# ---------------------------------------------------------------------------
# GET /cameras/{camera_id}
# ---------------------------------------------------------------------------

@router.get("/{camera_id}", response_model=CameraResponse)
def get_camera(
    camera_id: int,
    current_user: Annotated[User, require("cameras.view")],
    db: Annotated[Session, Depends(get_db)],
    source_view: Literal["configured", "analysis"] = "configured",
):
    camera = _get_camera_or_404(db, camera_id)
    _ensure_camera_visible(camera, current_user)
    response = _serialize(camera)
    if source_view == "analysis":
        source = media_service.resolve_live_source(db, camera, MediaSettings.from_env())
        if source is None:
            raise HTTPException(503, detail={"error_description": "Managed camera stream is not ready"})
        return response.model_copy(update={"source": source})
    return response


# ---------------------------------------------------------------------------
# PUT /cameras/{camera_id}
# ---------------------------------------------------------------------------

@router.put("/{camera_id}", response_model=CameraResponse)
def update_camera(
    camera_id: int,
    body: UpdateCameraRequest,
    current_user: Annotated[User, require("cameras.update")],
    db: Annotated[Session, Depends(get_db)],
):
    begin_audit(db, current_user, "camera")
    camera = _get_camera_or_404(db, camera_id)
    _ensure_camera_visible(camera, current_user)

    from ..services.analysis_modules import lock_parking_origin
    lock_parking_origin(db, camera_id)
    db.refresh(camera, with_for_update=True)
    update_data = body.model_dump(exclude_none=True)
    _media_hook(media_service.on_changed, db, camera, update_data)

    if "partner_id" in update_data and not _has_global_camera_access(current_user):
        if update_data["partner_id"] not in _active_partner_ids(current_user):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"error_description": "Cannot manage cameras for this partner"},
            )

    for field, value in update_data.items():
        setattr(camera, field, value)

    db.commit()
    db.refresh(camera)
    from ..services.live_snapshots import invalidate_camera
    invalidate_camera(camera_id)

    return _serialize(camera)


# ---------------------------------------------------------------------------
# DELETE /cameras/{camera_id}
# ---------------------------------------------------------------------------

@router.delete("/{camera_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_camera(
    camera_id: int,
    current_user: Annotated[User, require("cameras.delete")],
    db: Annotated[Session, Depends(get_db)],
):
    begin_audit(db, current_user, "camera")
    camera = _get_camera_or_404(db, camera_id)
    _ensure_camera_visible(camera, current_user)

    from ..services.analysis_modules import lock_parking_origin
    lock_parking_origin(db, camera_id)
    db.refresh(camera, with_for_update=True)
    _media_hook(media_service.on_deleted, db, camera)
    db.delete(camera)
    db.commit()
    from ..services.live_snapshots import invalidate_camera
    invalidate_camera(camera_id)

    return None


# ---------------------------------------------------------------------------
# Snapshot helpers
# ---------------------------------------------------------------------------

def _read_frame_from_video(source: str):
    cap = cv2.VideoCapture(source)

    try:
        if not cap.isOpened():
            return None

        ret, frame = cap.read()
        if not ret or frame is None:
            return None

        return frame

    finally:
        cap.release()


def _read_frame_from_image_url(source: str):
    try:
        response = requests.get(source, timeout=5)
    except requests.RequestException:
        return None

    if response.status_code != 200:
        return None

    content_type = response.headers.get("content-type", "")

    if not content_type.startswith("image/"):
        return None

    image_bytes = np.frombuffer(response.content, dtype=np.uint8)
    frame = cv2.imdecode(image_bytes, cv2.IMREAD_COLOR)

    if frame is None:
        return None

    return frame


def _encode_frame_to_jpeg_response(frame) -> StreamingResponse:
    success, buffer = cv2.imencode(".jpg", frame)

    if not success:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"error_description": "Snapshot service unavailable"},
        )

    out = BytesIO(buffer.tobytes())
    out.seek(0)

    return StreamingResponse(
        out,
        media_type="image/jpeg",
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "X-Snapshot-Variant": "raw",
        },
    )


def _get_live_raw_snapshot_response(camera: Camera) -> StreamingResponse:
    frame = _read_frame_from_video(camera.source)

    if frame is None:
        frame = _read_frame_from_image_url(camera.source)

    if frame is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error_description": "Camera snapshot not available"},
        )

    return _encode_frame_to_jpeg_response(frame)


def _stored_snapshot_response(
    db: Session,
    camera_id: int,
    requested_variants: tuple[str, ...],
    detection_run_id: int | None = None,
) -> Response:
    query = db.query(OccupancyObservation).filter(
        OccupancyObservation.camera_id == camera_id
    )
    query = query.filter(or_(*[
        OccupancyObservation.metadata_json["snapshots"].has_key(variant)  # noqa: W601
        for variant in requested_variants
    ]))
    if detection_run_id is not None:
        query = query.filter(OccupancyObservation.observation_id == detection_run_id)

    observations = query.order_by(
        OccupancyObservation.observed_at.desc(),
        OccupancyObservation.observation_id.desc(),
    ).limit(1).all()

    selected: tuple[OccupancyObservation, str] | None = None
    for observation in observations:
        for variant in requested_variants:
            if snapshot_reference_from_metadata(observation.metadata_json, variant) is not None:
                selected = observation, variant
                break
        if selected is not None:
            break

    if selected is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error_description": "Camera snapshot not available"},
        )

    observation, variant = selected
    try:
        artifact = read_snapshot_from_metadata(
            observation.metadata_json,
            camera_id=camera_id,
            variant=variant,
        )
    except SnapshotNotFoundError as exception:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error_description": "Camera snapshot not available"},
        ) from exception
    except (SnapshotNotConfiguredError, SnapshotUnavailableError) as exception:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"error_description": "Snapshot storage is unavailable"},
        ) from exception
    except SnapshotInvalidError as exception:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail={"error_description": "Camera snapshot is invalid"},
        ) from exception

    return Response(
        content=artifact.content,
        media_type=artifact.content_type,
        headers={
            "Content-Disposition": f'inline; filename="{artifact.filename}"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "X-Detection-Run-Id": str(observation.observation_id),
            "X-Snapshot-Captured-At": artifact.captured_at,
            "X-Snapshot-Variant": variant,
        },
    )


# ---------------------------------------------------------------------------
# GET /cameras/{camera_id}/snapshot
# ---------------------------------------------------------------------------

def _legacy_get_snapshot(
    camera_id: int,
    current_user: Annotated[User, require("cameras.view")],
    db: Annotated[Session, Depends(get_db)],
    annotated: bool = False,
    last_detection: bool = False,
    fallback_to_raw: bool = False,
    detection_run_id: int | None = Query(None, ge=1),
):
    camera = _get_camera_or_404(db, camera_id)
    _ensure_camera_visible(camera, current_user)

    if annotated:
        variants = ("annotated", "raw") if fallback_to_raw else ("annotated",)
        return _stored_snapshot_response(
            db,
            camera_id,
            variants,
            detection_run_id=detection_run_id,
        )

    if last_detection or detection_run_id is not None:
        return _stored_snapshot_response(
            db,
            camera_id,
            ("raw",),
            detection_run_id=detection_run_id,
        )

    return _get_live_raw_snapshot_response(camera)
