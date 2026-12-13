"""Registry-backed observations and bounded recognition jobs."""
import base64
import binascii
from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..database import get_db
from ..db_models import User
from ..dependencies import get_current_user, is_api_token_authenticated
from ..services import analysis_modules
from ..services.audit_log import begin_audit
from ..services.media_integration.config import MediaSettings
from ..services.media_integration.domain import IntegrationError, is_stale, source_type
from ..services.media_integration.service import _stream_url, binding_for, camera_for
from .analysis_modules import Attachment, manager, viewer

router = APIRouter(prefix="/video-analytics", tags=["Video analytics"])
Db = Annotated[Session, Depends(get_db)]
Viewer = Annotated[User, Depends(viewer)]
Manager = Annotated[User, Depends(manager)]
Fraction = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]
REVISION = """md5(jsonb_build_array(c.stream_url,c.embed_url,c.refresh_url,c.source_page,c.provider)::text)"""
PUBLIC_RUN = "id,camera_id,camera_name,city,kind,queued_at,started_at,finished_at,status,error,result,config"


class Zone(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    x1: Fraction
    y1: Fraction
    x2: Fraction
    y2: Fraction
    axis: Literal["vertical", "horizontal"]
    gate: float = Field(ge=0.15, le=0.85)
    reverse: bool = False
    capacity: int | None = Field(default=None, ge=1, le=250)

    @model_validator(mode="after")
    def valid_size(self):
        if self.x2 - self.x1 < 0.05 or self.y2 - self.y1 < 0.05:
            raise ValueError("Ширина и высота зоны должны быть не меньше 5% кадра")
        return self


class Observation(BaseModel):
    zones: list[Zone] = Field(min_length=1, max_length=4)

    @model_validator(mode="after")
    def distinct_zones(self):
        for index, zone in enumerate(self.zones):
            for other in self.zones[:index]:
                if (max(zone.x1, other.x1) < min(zone.x2, other.x2)
                        and max(zone.y1, other.y1) < min(zone.y2, other.y2)):
                    raise ValueError("Зоны не должны пересекаться")
        return self


class RunInput(BaseModel):
    kind: Literal["preview", "analysis"]


class Crossing(BaseModel):
    second: float = Field(ge=0, le=20)
    direction: Literal["in", "out"]


class ZoneResult(BaseModel):
    name: str = Field(max_length=60)
    entries: int = Field(ge=0)
    exits: int = Field(ge=0)
    occupied: int | None = Field(ge=0)
    free: int | None = Field(ge=0)
    events: list[Crossing] = Field(max_length=1500)


class Result(BaseModel):
    frames: int = Field(ge=40, le=60)
    expected_frames: Literal[60]
    zones: list[ZoneResult] = Field(min_length=1, max_length=4)


class Completion(BaseModel):
    error: Literal["SOURCE_UNAVAILABLE", "INSUFFICIENT_VIDEO", "PROCESSING_FAILED"] | None = None
    jpeg: str | None = Field(default=None, max_length=1_000_000)
    result: Result | None = None


def worker(user: Annotated[User, Depends(get_current_user)]):
    if not is_api_token_authenticated(user):
        raise HTTPException(403, "Требуется сервисный токен")
    return user


Worker = Annotated[User, Depends(worker)]


def camera_row(db, camera_id):
    row = db.execute(text(f"""SELECT c.id,c.name,c.city,c.stream_url,{REVISION} AS revision
        FROM camera_registry.cameras c WHERE c.id=:id"""), {"id": camera_id}).mappings().first()
    if row is None:
        raise HTTPException(404, "Камера отсутствует в реестре")
    return row


def verify_source(row):
    try:
        source_type(row["stream_url"] or "")
    except IntegrationError:
        raise HTTPException(422, "Для видеоаналитики нужен HLS или RTSP из реестра") from None


def linked(db, camera_id):
    return db.execute(text("""SELECT 1 FROM camera_analysis_modules
        WHERE registry_camera_id=:id AND module_code='video_analytics' AND enabled AND state='ACTIVE'"""),
        {"id": camera_id}).scalar() is not None


def expire_runs(db):
    db.execute(text("""UPDATE video_analysis_runs
        SET status='failed', finished_at=now(), error='WORKER_TIMEOUT'
        WHERE (status='queued' AND queued_at < now() - interval '3 minutes')
           OR (status='running' AND started_at < now() - interval '5 minutes')"""))


@router.get("/cameras")
def cameras(user: Viewer, db: Db, q: Annotated[str, Query(max_length=100)] = "",
            offset: Annotated[int, Query(ge=0)] = 0):
    return db.execute(text("""SELECT c.id,c.name,c.city,(o.camera_id IS NOT NULL AND COALESCE(l.enabled,false)) AS configured
        FROM camera_registry.cameras c LEFT JOIN video_observations o ON o.camera_id=c.id
        LEFT JOIN camera_analysis_modules l ON l.origin_registry_id=c.id AND l.module_code='video_analytics'
        WHERE c.stream_url IS NOT NULL AND (c.name ILIKE :q OR c.city ILIKE :q)
        ORDER BY configured DESC, (c.notes IS NOT DISTINCT FROM 'video-analytics-pilot') DESC,c.name,c.id
        LIMIT 51 OFFSET :offset"""), {"q": f"%{q}%", "offset": offset}).mappings().all()


@router.get("/cameras/{camera_id}")
def observation(camera_id: int, user: Viewer, db: Db):
    row = camera_row(db, camera_id)
    profile = db.execute(text("""SELECT config,updated_at,source_revision
        FROM video_observations WHERE camera_id=:id"""), {"id": camera_id}).mappings().first()
    return {
        "config": profile["config"] if profile else None,
        "updated_at": profile["updated_at"] if profile else None,
        "needs_review": bool(profile and (profile["source_revision"] != row["revision"] or not linked(db, camera_id))),
    }


@router.put("/cameras/{camera_id}")
def save(camera_id: int, profile: Observation, user: Manager, db: Db):
    camera_for(db, camera_id, "REGISTRY", lock=True)
    row = camera_row(db, camera_id)
    verify_source(row)
    begin_audit(db, user, "module")
    analysis_modules.attach(db, camera_id, "video_analytics", Attachment(), user, MediaSettings.from_env())
    db.execute(text("""INSERT INTO video_observations(camera_id,source_revision,config)
        VALUES (:id,:revision,CAST(:config AS jsonb)) ON CONFLICT(camera_id) DO UPDATE
        SET source_revision=EXCLUDED.source_revision,config=EXCLUDED.config,updated_at=now()"""),
        {"id": camera_id, "revision": row["revision"], "config": profile.model_dump_json()})
    db.commit()
    return {"config": profile, "needs_review": False}


@router.get("/cameras/{camera_id}/frame")
def frame(camera_id: int, user: Viewer, db: Db):
    camera = camera_row(db, camera_id)
    jpeg = db.execute(text("""SELECT jpeg FROM video_preview_frames
        WHERE camera_id=:id AND source_revision=:revision"""),
        {"id": camera_id, "revision": camera["revision"]}).scalar()
    if jpeg is None:
        raise HTTPException(404, "Запросите кадр с камеры")
    return Response(bytes(jpeg), media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@router.post("/cameras/{camera_id}/runs", status_code=202)
def enqueue(camera_id: int, request: RunInput, user: Manager, db: Db):
    camera_for(db, camera_id, "REGISTRY", lock=True)
    camera = camera_row(db, camera_id)
    verify_source(camera)
    config = None
    if request.kind == "analysis":
        config = db.execute(text("""SELECT config::text FROM video_observations
            WHERE camera_id=:id AND source_revision=:revision"""),
            {"id": camera_id, "revision": camera["revision"]}).scalar()
        if config is None or not linked(db, camera_id):
            raise HTTPException(409, "Сохраните зоны для текущего источника камеры")
    expire_runs(db)
    run = db.execute(text("""SELECT id,kind FROM video_analysis_runs
        WHERE camera_id=:id AND status IN ('queued','running')"""), {"id": camera_id}).mappings().first()
    if run:
        if run["kind"] != request.kind:
            raise HTTPException(409, "Дождитесь завершения задания на этой камере")
        db.commit()
        return {"id": run["id"]}
    identifier = uuid4()
    db.execute(text("""INSERT INTO video_analysis_runs(id,camera_id,camera_name,city,source_revision,kind,config)
        VALUES (:id,:camera,:name,:city,:revision,:kind,CAST(:config AS jsonb))"""),
        {**dict(camera), "id": identifier, "camera": camera_id, "kind": request.kind, "config": config})
    db.commit()
    return {"id": identifier}


@router.get("/runs/{run_id}")
def get_run(run_id: UUID, user: Viewer, db: Db):
    expire_runs(db)
    row = db.execute(text(f"SELECT {PUBLIC_RUN} FROM video_analysis_runs WHERE id=:id"),
                     {"id": run_id}).mappings().first()
    db.commit()
    if row is None:
        raise HTTPException(404, "Задание не найдено")
    return dict(row)


@router.get("/dashboard")
def dashboard(start: datetime, end: datetime, user: Viewer, db: Db, city: str | None = None,
              camera_id: int | None = None, offset: Annotated[int, Query(ge=0)] = 0):
    if start.tzinfo is None or end.tzinfo is None or not timedelta(0) < end - start <= timedelta(days=93):
        raise HTTPException(422, "Выберите период до 93 дней")
    params = {"start": start, "end": end, "city": city, "camera": camera_id, "offset": offset}
    where = """kind='analysis' AND queued_at>=:start AND queued_at<:end
        AND (CAST(:city AS text) IS NULL OR city=:city)
        AND (CAST(:camera AS integer) IS NULL OR camera_id=:camera)"""
    totals = db.execute(text(f"""SELECT
        count(*) FILTER(WHERE status='done') AS completed,
        count(*) FILTER(WHERE status='failed') AS failed,
        COALESCE(sum((result->>'frames')::int),0) AS frames
        FROM video_analysis_runs WHERE {where}"""), params).mappings().one()
    parking = db.execute(text(f"""WITH last_run AS (
        SELECT DISTINCT ON (camera_id) camera_id, result FROM video_analysis_runs
        WHERE status='done' AND {where} ORDER BY camera_id,queued_at DESC,id DESC
    )
    SELECT count(DISTINCT camera_id) AS cameras, sum((zone->>'occupied')::int) AS occupied,
        sum((zone->>'free')::int) AS free
    FROM last_run CROSS JOIN LATERAL jsonb_array_elements(result->'zones') AS zone
    WHERE zone->>'occupied' IS NOT NULL"""), params).mappings().one()
    daily = db.execute(text(f"""SELECT (queued_at AT TIME ZONE 'Europe/Moscow')::date AS day,
        sum((zone->>'entries')::int) AS entries, sum((zone->>'exits')::int) AS exits
        FROM video_analysis_runs CROSS JOIN LATERAL jsonb_array_elements(result->'zones') AS zone
        WHERE status='done' AND {where} GROUP BY day ORDER BY day"""), params).mappings().all()
    cities = db.execute(text("""SELECT DISTINCT city FROM video_analysis_runs
        WHERE kind='analysis' AND city IS NOT NULL ORDER BY city""")).scalars().all()
    rows = db.execute(text(f"""SELECT {PUBLIC_RUN} FROM video_analysis_runs WHERE {where}
        ORDER BY queued_at DESC,id DESC LIMIT 21 OFFSET :offset"""), params).mappings().all()
    return {"totals": dict(totals), "parking": dict(parking) if parking["cameras"] else None,
            "daily": [dict(row) for row in daily], "cities": cities,
            "runs": [dict(row) for row in rows]}


@router.post("/worker/claim")
def claim(user: Worker, db: Db):
    expire_runs(db)
    run = db.execute(text("""SELECT id,camera_id,kind,source_revision,config FROM video_analysis_runs
        WHERE status='queued' ORDER BY queued_at LIMIT 1 FOR UPDATE SKIP LOCKED""")).mappings().first()
    if run is None:
        db.commit()
        return None
    camera = db.execute(text(f"""SELECT c.stream_url,{REVISION} AS revision
        FROM camera_registry.cameras c WHERE c.id=:id"""), {"id": run["camera_id"]}).mappings().first()
    if (camera is None or camera["revision"] != run["source_revision"]
            or (run["kind"] == "analysis" and not linked(db, run["camera_id"]))):
        db.execute(text("""UPDATE video_analysis_runs SET status='failed',finished_at=now(),error='SOURCE_CHANGED'
            WHERE id=:id"""), {"id": run["id"]})
        db.commit()
        return None
    source = camera["stream_url"]
    config = MediaSettings.from_env()
    if config.enabled:
        binding = binding_for(db, run["camera_id"], "REGISTRY")
        if (binding and binding.remote_id and binding.observed == "RUNNING"
                and not is_stale(binding.checked_at, datetime.now(timezone.utc))):
            source = _stream_url(config, UUID(binding.remote_id))
    db.execute(text("UPDATE video_analysis_runs SET status='running',started_at=now() WHERE id=:id"), {"id": run["id"]})
    db.commit()
    return {"id": run["id"], "source": source, "kind": run["kind"], "config": run["config"]}


@router.put("/worker/runs/{run_id}", status_code=204)
def finish(run_id: UUID, completion: Completion, user: Worker, db: Db):
    run = db.execute(text("""SELECT camera_id,kind,status,source_revision FROM video_analysis_runs
        WHERE id=:id FOR UPDATE"""), {"id": run_id}).mappings().first()
    if run is None:
        raise HTTPException(404, "Задание не найдено")
    if run["status"] in ("done", "failed"):
        return
    if run["status"] != "running":
        raise HTTPException(409, "Задание не принято в работу")
    error = completion.error
    result = completion.result
    if not error and (not completion.jpeg or (result is None) != (run["kind"] == "preview")):
        raise HTTPException(422, "Неполный результат обработки")
    current = db.execute(text(f"""SELECT {REVISION} FROM camera_registry.cameras c
        WHERE c.id=:id"""), {"id": run["camera_id"]}).scalar()
    if current != run["source_revision"] or (run["kind"] == "analysis" and not linked(db, run["camera_id"])):
        error = "SOURCE_CHANGED"
    if not error:
        try:
            jpeg = base64.b64decode(completion.jpeg, validate=True)
        except (ValueError, binascii.Error):
            raise HTTPException(422, "Некорректный кадр") from None
        if not jpeg.startswith(b"\xff\xd8") or not jpeg.endswith(b"\xff\xd9"):
            raise HTTPException(422, "Ожидается JPEG")
        db.execute(text("""INSERT INTO video_preview_frames(camera_id,source_revision,jpeg)
           VALUES (:camera,:revision,:jpeg) ON CONFLICT(camera_id) DO UPDATE
           SET source_revision=EXCLUDED.source_revision,captured_at=now(),jpeg=EXCLUDED.jpeg"""),
           {"camera": run["camera_id"], "revision": current, "jpeg": jpeg})
    db.execute(text("""UPDATE video_analysis_runs
        SET status=:status,error=:error,result=CAST(:result AS jsonb),finished_at=now() WHERE id=:id"""),
        {"id": run_id, "status": "failed" if error else "done", "error": error,
         "result": result.model_dump_json() if result and not error else None})
    db.commit()
