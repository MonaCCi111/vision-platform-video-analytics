"""Веб-сервис учёта камер (FastAPI). Запускается вместе с ParkTrack, см. docker-compose.yml.

Страница открывается во вкладке «Учёт камер» админ-панели, Swagger — на /docs.
"""
import asyncio
import csv
import io
import logging
import os
import threading
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Literal
from uuid import UUID
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from psycopg.errors import UniqueViolation, InvalidParameterValue
from pydantic import BaseModel, Field, field_validator, model_validator
from starlette.middleware.gzip import GZipMiddleware
from starlette.concurrency import run_in_threadpool

from . import access, audit_log, checker, db, integration, labels

async def refresh_previews_periodically(interval_seconds):
    while True:
        await asyncio.sleep(min(60, interval_seconds))
        try:
            await asyncio.to_thread(checker.start_due_previews, interval_seconds)
        except Exception as error:
            logging.getLogger(__name__).warning("Preview scheduler failed: %s", type(error).__name__)


@asynccontextmanager
async def lifespan(_app):
    db.sync_thumbs()
    if os.environ.get("CAMERA_AUTOCHECK", "1").lower() not in ("0", "false", "no"):
        checker.start(checker.pending_cameras())
    interval = int(os.environ.get("CAMERA_PREVIEW_INTERVAL_SECONDS", "3600"))
    task = asyncio.create_task(refresh_previews_periodically(interval)) if interval > 0 else None
    try:
        yield
    finally:
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


db.init()
app = FastAPI(title="Учёт камер", version="0.2.0", lifespan=lifespan)
app.include_router(access.router)
app.include_router(integration.router)
app.include_router(labels.router)
app.add_middleware(GZipMiddleware, minimum_size=1000)  # JSON и страница через туннель в разы меньше

# В самой странице данных нет: она сначала открывает сессию и только потом запрашивает камеры
PUBLIC_PATHS = {"/", "/cv-ui.js", "/favicon.ico", "/api/session"}


@app.middleware("http")
async def require_access(request: Request, call_next):
    public = request.url.path in PUBLIC_PATHS
    level = access.request_level(request) or (access.VIEW if integration.authorized_media(request) else None)
    if not (public or level):
        return JSONResponse({"detail": "Войдите в ParkTrack"}, status_code=401)
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        origin = request.headers.get("origin")
        if origin and urlsplit(origin).netloc != request.headers.get("host"):
            return Response("Недопустимый Origin", status_code=403)
        if not public:
            if level != access.MANAGE:
                return JSONResponse({"detail": "Доступен только просмотр"}, status_code=403)
            try:
                request.state.audit_actor = await run_in_threadpool(access.write_actor, request)
            except HTTPException as error:
                return JSONResponse({"detail": error.detail}, status_code=error.status_code)
    request.state.access = level
    return await call_next(request)
STATIC = db.ROOT / "app" / "static"

HAS_LABEL = "EXISTS (SELECT 1 FROM camera_labels cl WHERE cl.camera_id = cameras.id AND cl.label_id = %s)"
NO_LABELS = "NOT EXISTS (SELECT 1 FROM camera_labels cl WHERE cl.camera_id = cameras.id)"
CvFilter = Literal["running", "inactive", "unknown"]
LabelRef = int | Literal["unset"]  # id метки или «не размечена»
SELECT_CAMERA = """SELECT cameras.*, COALESCE(
        (SELECT json_agg(cl.label_id ORDER BY l.sort_order, l.id)
         FROM camera_labels cl JOIN labels l ON l.id = cl.label_id WHERE cl.camera_id = cameras.id),
        '[]'::json) AS label_ids
    FROM cameras"""


def label_cond(label: LabelRef) -> tuple[str, list]:
    """SQL-условие «у камеры есть метка label»."""
    return (NO_LABELS, []) if label == "unset" else (HAS_LABEL, [label])


class CameraPatch(BaseModel):
    label_ids: list[int] | None = None  # полный набор меток камеры
    label_note: str | None = None
    roi: str | None = None  # "x1,y1,x2,y2"
    needs_review: bool | None = None  # «требует дополнительной проверки»

    lat: float | None = Field(None, ge=-90, le=90)
    lon: float | None = Field(None, ge=-180, le=180)

    @model_validator(mode="after")
    def coordinate_pair(self):
        if self.model_fields_set.intersection({"lat", "lon"}) and (self.lat is None or self.lon is None):
            raise ValueError("Укажите широту и долготу вместе")
        return self


def check_url(url: str | None, schemes: tuple[str, ...] = ("http", "https")) -> str | None:
    """Ссылки на камеры: только http(s) (для потока ещё rtsp) — никаких javascript:/file:."""
    if not url:
        return None
    url = url.strip()
    parts = urlsplit(url)
    if parts.scheme.lower() not in schemes or not parts.hostname:
        raise ValueError(f"нужна ссылка вида {' / '.join(s + '://...' for s in schemes)}")
    return url


class CameraIn(BaseModel):
    request_id: UUID | None = None
    name: str
    city: str | None = None
    provider: str | None = None
    source_page: str | None = None
    stream_url: str | None = None
    embed_url: str | None = None
    refresh_url: str | None = None
    lat: float | None = Field(None, ge=-90, le=90)
    lon: float | None = Field(None, ge=-180, le=180)
    notes: str | None = None

    @field_validator("name")
    @classmethod
    def _name(cls, v):
        v = v.strip()
        if not v:
            raise ValueError("укажите название камеры")
        return v

    @field_validator("stream_url")
    @classmethod
    def _stream(cls, v):
        return check_url(v, ("http", "https", "rtsp"))

    @field_validator("embed_url", "refresh_url", "source_page")
    @classmethod
    def _links(cls, v):
        return check_url(v)


def _row(r) -> dict:
    d = dict(r)
    try:
        modified = db.thumb_path(d["id"]).stat() if d["has_thumb"] else None
    except FileNotFoundError:
        modified = None
    version = modified.st_mtime_ns if modified else None
    d["has_thumb"] = modified is not None
    d["thumb"] = f"thumbs/{d['id']}.jpg?v={version}" if modified else None
    d["thumb_small"] = f"thumbs-small/{d['id']}.jpg?v={version}" if modified else None
    d["thumbnail_at"] = datetime.fromtimestamp(modified.st_mtime, timezone.utc).isoformat() if modified else None
    return d


# ---------- страницы ----------

@app.get("/", include_in_schema=False)
def index():
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-store"})


# Превью: адрес меняется при каждом новом кадре (?v=...), поэтому браузер может кэшировать их надолго.
IMMUTABLE = {"Cache-Control": "private, max-age=31536000, immutable"}


@app.get("/thumbs/{camera_id}.jpg", include_in_schema=False)
def thumb(camera_id: int):
    path = db.thumb_path(camera_id)
    if not path.exists():
        raise HTTPException(404)
    return FileResponse(path, media_type="image/jpeg", headers=IMMUTABLE)


@app.get("/thumbs-small/{camera_id}.jpg", include_in_schema=False)
def thumb_small(camera_id: int):
    """Уменьшенное превью для сетки; для старых кадров создаётся при первом запросе."""
    full, small = db.thumb_path(camera_id), db.small_path(camera_id)
    if not full.exists():
        raise HTTPException(404)
    if not small.exists() or small.stat().st_mtime < full.stat().st_mtime:
        import cv2
        import numpy as np
        frame = cv2.imdecode(np.frombuffer(full.read_bytes(), np.uint8), cv2.IMREAD_COLOR)
        if frame is None:
            return FileResponse(full, media_type="image/jpeg", headers=IMMUTABLE)
        checker.write_small(camera_id, frame)
    return FileResponse(small, media_type="image/jpeg", headers=IMMUTABLE)


# ---------- API ----------

@app.get("/api/config")
def config(request: Request):
    return {"cv_enabled": bool(integration.BACKEND), "can_edit": request.state.access == access.MANAGE}


def camera_filters(
    status: str | None = None,
    has: list[LabelRef] = Query([], description="у камеры ЕСТЬ все эти метки (id или unset)"),
    not_: list[LabelRef] = Query([], alias="not", description="у камеры НЕТ ни одной из этих меток"),
    city: str | None = None,
    provider: str | None = None,
    stream_format: str | None = None,
    source_type: str | None = Query(None, description="тип объекта по исходной таблице; «-» — пусто"),
    video_codec: str | None = Query(None, description="кодек; «?» — ещё неизвестен"),
    q: str | None = Query(None, description="поиск по адресу"),
    with_thumb: bool = False,
    needs_review: bool = False,
    module_code: str | None = Query(None, pattern=r"^[a-z][a-z0-9_-]{0,63}$"),
) -> tuple[str, list]:
    """Общие фильтры для списка и выгрузки. Пример: ?has=1&has=2&not=3"""
    where, params = [], []
    for col, val in (("status", status), ("city", city), ("provider", provider), ("stream_format", stream_format)):
        if val:
            where.append(f"{col} = %s")
            params.append(val)
    if source_type == "-":
        where.append("source_type IS NULL")
    elif source_type:
        where.append("source_type = %s")
        params.append(source_type)
    if video_codec == "?":
        where.append("video_codec IS NULL")
    elif video_codec:
        where.append("video_codec = %s")
        params.append(video_codec)
    for l in has:
        c, p = label_cond(l)
        where.append(c)
        params += p
    for l in not_:
        c, p = label_cond(l)
        where.append(f"NOT {c}")
        params += p
    if q:
        where.append("name ILIKE %s")
        params.append(f"%{q}%")
    if with_thumb:
        where.append("has_thumb")
    if needs_review:
        where.append("needs_review")
    if module_code:
        where.append("""EXISTS (
            SELECT 1 FROM public.camera_analysis_modules AS link
            WHERE link.registry_camera_id = cameras.id AND link.module_code = %s
              AND link.enabled AND link.state = 'ACTIVE'
        )""")
        params.append(module_code)
    return (" WHERE " + " AND ".join(where) if where else ""), params


@app.get("/api/analysis-modules")
def list_modules():
    with db.connect() as con:
        return con.execute("SELECT code,name FROM public.analysis_modules ORDER BY name,code").fetchall()


def filter_by_stream(rows, cv_status):
    states = integration.catalogue_statuses(row["id"] for row in rows)
    allowed = {"running": {"RUNNING"}, "inactive": {"STOPPED", "NOT_REGISTERED"}, "unknown": {"UNKNOWN"}}
    return [row for row in rows if states[row["id"]] in allowed[cv_status]], states


@app.get("/api/stream-status")
def stream_status(ids: list[int] = Query(..., min_length=1, max_length=60)):
    return integration.catalogue_statuses(dict.fromkeys(ids)) if integration.BACKEND else {i: "UNKNOWN" for i in ids}


@app.get("/api/cameras")
def list_cameras(filters: tuple = Depends(camera_filters), limit: int = 200, offset: int = 0,
                 cv_status: CvFilter | None = None, include_cv: bool = True):
    cond, params = filters
    with db.connect() as con:
        total = con.execute(f"SELECT COUNT(*) AS n FROM cameras{cond}", params).fetchone()["n"]
        rows = con.execute(
            f"{SELECT_CAMERA}{cond} ORDER BY id" + ("" if cv_status else " LIMIT %s OFFSET %s"),
            params if cv_status else [*params, None if limit < 0 else limit, offset],
        ).fetchall()
    states = {}
    if cv_status:
        rows, states = filter_by_stream(rows, cv_status)
        total = len(rows)
        rows = rows[offset:] if limit < 0 else rows[offset:offset + limit]
    elif include_cv:
        states = integration.catalogue_statuses(r["id"] for r in rows)
    return {"total": total, "items": [dict(_row(row), cv_status=states.get(row["id"])) for row in rows]}


@app.get("/api/cameras/{camera_id}")
def get_camera(camera_id: int):
    with db.connect() as con:
        r = con.execute(f"{SELECT_CAMERA} WHERE id = %s", [camera_id]).fetchone()
    if not r:
        raise HTTPException(404, "Камера не найдена")
    return _row(r)


@app.post("/api/cameras", status_code=201)
def add_camera(cam: CameraIn, request: Request):
    if not (cam.stream_url or cam.embed_url):
        raise HTTPException(422, "Нужна ссылка на поток или на плеер")
    data = cam.model_dump(exclude={"request_id"})
    with db.connect() as con:
        audit_log.begin_audit(con, request, "registry_camera")
        from psycopg.types.json import Jsonb
        try:
            row = con.execute("SELECT camera_registry.create_camera(%s,%s) AS id",
                              (Jsonb(data),cam.request_id)).fetchone()
        except UniqueViolation:
            raise HTTPException(409, "Такая камера уже есть") from None
        except InvalidParameterValue as error:
            code="CAMERA_ALREADY_REMOVED" if error.diag.message_primary=="CAMERA_ALREADY_REMOVED" else "IDEMPOTENCY_CONFLICT"
            raise HTTPException(409,code) from None
    if not row:
        raise HTTPException(409, "Такая камера уже есть")
    return get_camera(row["id"])


SOURCE_FIELDS = ("stream_url", "embed_url", "refresh_url", "source_page", "provider")


@app.put("/api/cameras/{camera_id}")
def edit_camera(camera_id: int, cam: CameraIn, request: Request):
    if not (cam.stream_url or cam.embed_url):
        raise HTTPException(422, "Нужна ссылка на поток или на плеер")
    data = cam.model_dump(exclude={"request_id"})
    try:
        with db.connect() as con:
            db.lock_camera(con, camera_id)
            previous = integration.camera(con, camera_id)
            audit_log.begin_audit(con, request, "registry_camera")
            con.execute("UPDATE cameras SET " + ", ".join(k + " = %s" for k in data) + " WHERE id = %s",
                        [*data.values(), camera_id])
            if any(previous[f] != data[f] for f in SOURCE_FIELDS):
                # источник сменился: прошлая проверка уже не про эту камеру
                con.execute("UPDATE cameras SET status = 'new', last_error = NULL, has_thumb=false, checked_at=NULL WHERE id = %s", (camera_id,))
            if any(previous[f] != data[f] for f in SOURCE_FIELDS):
                con.execute("DELETE FROM media_events WHERE camera_id = %s", (camera_id,))
                con.execute("DELETE FROM media_links WHERE camera_id = %s AND kind='cameras'", (camera_id,))
    except UniqueViolation:
        raise HTTPException(409, "Такая камера уже есть") from None
    return get_camera(camera_id)


@app.patch("/api/cameras/{camera_id}")
def patch_camera(camera_id: int, patch: CameraPatch, request: Request):
    # null допустим только там, где он что-то значит: label_ids → сброс меток, label_note/roi → очистить.
    # needs_review в базе NOT NULL, поэтому null для него просто игнорируем
    data = {k: v for k, v in patch.model_dump(exclude_unset=True).items()
            if v is not None or k in ("label_ids", "label_note", "roi")}
    with db.connect() as con:
        db.lock_camera(con, camera_id)
        integration.camera(con, camera_id)
        changes = {}
        if "label_ids" in data:
            label_change = labels.set_camera_labels(con, camera_id, data.pop("label_ids") or [])
            if label_change:
                changes["label_ids"] = label_change
                data["labeled_at"] = datetime.now(timezone.utc)
        if data:
            audit_log.begin_audit(con, request, "registry_camera", extra_changes=changes)
            con.execute("UPDATE cameras SET " + ", ".join(k + " = %s" for k in data) + " WHERE id = %s",
                        [*data.values(), camera_id])
    return get_camera(camera_id)


@app.post("/api/cameras/{camera_id}/check")
def recheck(camera_id: int, request: Request):
    """Перепроверить одну камеру прямо сейчас (занимает до ~30 секунд)."""
    with db.connect() as con:
        cam = con.execute("SELECT * FROM cameras WHERE id = %s", [camera_id]).fetchone()
    if not cam:
        raise HTTPException(404, "Камера не найдена")
    previous = _row(cam)["thumb"]

    def audit_result(con, camera, status):
        audit_log.record_camera_check(con, request, camera_id, camera["name"], status == "ok")

    if not checker.check_and_save(cam, force=True, on_saved=audit_result):
        raise HTTPException(409, "Камера уже проверяется или все места проверки заняты. Повторите чуть позже.")
    saved = get_camera(camera_id)
    saved["preview_changed"] = saved["thumb"] is not None and saved["thumb"] != previous
    return saved


@app.post("/api/check")
def check_batch(request: Request, all: bool = False):
    """Запустить проверку в фоне: по умолчанию новые камеры и рабочие без превью, all=true — все."""
    if all:
        with db.connect() as con:
            cams = con.execute("SELECT * FROM cameras ORDER BY id").fetchall()
    else:
        cams = checker.pending_cameras()
    if not cams:
        return {"queued": 0, "run_id": None}
    run_id = checker.start(cams)
    if not run_id:
        raise HTTPException(409, "Проверка уже идёт")
    with db.connect() as con:
        audit_log.record_check(con, request, run_id, len(cams), "Принят запрос на пакетную проверку камер")
    return {"queued": len(cams), "run_id": run_id}


@app.post("/api/refresh_thumbs")
def refresh_thumbs(request: Request, filters: tuple = Depends(camera_filters), cv_status: CvFilter | None = None):
    """Переснять превью выбранной группы; скрыть старый кадр при неудачном обновлении."""
    cond, params = filters
    with db.connect() as con:
        cams = con.execute(f"SELECT * FROM cameras{cond} ORDER BY id", params).fetchall()
    if cv_status:
        cams, _ = filter_by_stream(cams, cv_status)
    if not cams:
        return {"queued": 0, "run_id": None}
    run_id = checker.start(cams, refresh=True, force=True)
    if not run_id:
        raise HTTPException(409, "Проверка уже идёт")
    with db.connect() as con:
        audit_log.record_check(con, request, run_id, len(cams), "Принят запрос на обновление превью камер")
    return {"queued": len(cams), "run_id": run_id}


@app.get("/api/check/status")
def check_status():
    return checker.progress.copy()


def label_counts(con) -> dict:
    counts = {str(r["label_id"]): r["n"] for r in con.execute(
        "SELECT label_id, COUNT(*) AS n FROM camera_labels GROUP BY label_id")}
    counts["unset"] = con.execute(f"SELECT COUNT(*) AS n FROM cameras WHERE {NO_LABELS}").fetchone()["n"]
    return counts


@app.get("/api/stats")
def stats():
    with db.connect() as con:
        def count(where="TRUE"):
            return con.execute(f"SELECT COUNT(*) AS n FROM cameras WHERE {where}").fetchone()["n"]

        def group(col):
            return {r["value"] or "—": r["n"] for r in con.execute(
                f"SELECT {col} AS value, COUNT(*) AS n FROM cameras GROUP BY {col} ORDER BY n DESC")}
        return {
            "total": count(),
            "with_thumb": count("has_thumb"),
            "needs_review": count("needs_review"),
            "by_status": group("status"),
            "by_label": label_counts(con),
            "by_city": group("city"),
            "by_provider": group("provider"),
            "by_source_type": group("source_type"),
            "by_codec": {r["value"] or "?": r["n"] for r in con.execute(
                "SELECT video_codec AS value, COUNT(*) AS n FROM cameras WHERE status = 'ok' "
                "GROUP BY video_codec ORDER BY n DESC")},
        }


EXPORT_COLS = ["id", "name", "city", "provider", "source_type", "label", "needs_review", "status", "resolution",
               "stream_format", "video_codec", "fps", "bitrate_kbps", "audio_codec",
               "stream_url", "embed_url", "refresh_url", "source_page", "lat", "lon", "roi", "label_note"]
LABEL_NAMES = """(SELECT string_agg(l.name, ', ' ORDER BY l.sort_order, l.id)
    FROM camera_labels cl JOIN labels l ON l.id = cl.label_id WHERE cl.camera_id = cameras.id) AS label"""


STATUS_RU = {"new": "не проверена", "ok": "работает", "token_expired": "протух токен", "dead": "не отвечает",
             "unsupported": "не поддерживается", "error": "ошибка"}
# заголовки и ширины колонок для Excel (для людей); в CSV остаются машинные названия
XLSX_COLS = {
    "id": ("ID", 7), "name": ("Камера / адрес", 45), "city": ("Город", 24), "provider": ("Провайдер", 16),
    "source_type": ("Категория подборки", 26), "label": ("Метки", 26), "needs_review": ("Доп. проверка", 14), "status": ("Статус", 15),
    "resolution": ("Разрешение", 12), "stream_format": ("Формат", 10), "video_codec": ("Кодек", 13),
    "fps": ("Кадр/с", 9), "bitrate_kbps": ("Битрейт, кбит/с", 15), "audio_codec": ("Звук", 8), "stream_url": ("Поток", 40), "embed_url": ("Плеер", 30),
    "refresh_url": ("Обновление ссылки", 30), "source_page": ("Страница камеры", 40),
    "lat": ("Широта", 11), "lon": ("Долгота", 11), "roi": ("ROI", 10), "label_note": ("Комментарий", 30),
}
ExportFmt = Literal["xlsx", "csv"]


def _export_rows(cond: str, params: list) -> list:
    columns = ", ".join(LABEL_NAMES if c == "label" else c for c in EXPORT_COLS)
    with db.connect() as con:
        return con.execute(f"SELECT {columns} FROM cameras{cond} ORDER BY label, city, id", params).fetchall()


def _csv_response(rows: list, name: str) -> StreamingResponse:
    buf = io.StringIO()
    buf.write("﻿")  # BOM, чтобы Excel открыл кириллицу правильно
    w = csv.writer(buf, delimiter=";")
    w.writerow(EXPORT_COLS)
    w.writerows([r[c] for c in EXPORT_COLS] for r in rows)
    return StreamingResponse(
        iter([buf.getvalue()]), media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{name}.csv"'},
    )


def _xlsx_response(rows: list, name: str) -> Response:
    """Excel для людей: русские заголовки, ширина колонок под текст, фильтры, закреплённая шапка, ссылки."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = "Камеры"
    ws.append([XLSX_COLS[c][0] for c in EXPORT_COLS])
    for r in rows:
        d = dict(r)
        d["needs_review"] = "да" if d["needs_review"] else ""
        d["status"] = STATUS_RU.get(d["status"], d["status"])
        ws.append([d[c] for c in EXPORT_COLS])

    header_fill = PatternFill("solid", fgColor="DDE4F0")
    for cell in ws[1]:
        cell.font = Font(bold=True)
        cell.fill = header_fill
        cell.alignment = Alignment(vertical="center", wrap_text=True)
    for i, col in enumerate(EXPORT_COLS, 1):
        letter = get_column_letter(i)
        # ширина: по самому длинному значению, но не уже заданного минимума и не шире 60 символов
        longest = max((len(str(c.value)) for c in ws[letter][1:] if c.value is not None), default=0)
        ws.column_dimensions[letter].width = min(max(XLSX_COLS[col][1], longest + 2, len(XLSX_COLS[col][0]) + 2), 60)
        if col in ("stream_url", "embed_url", "refresh_url", "source_page"):
            for c in ws[letter][1:]:
                if c.value:
                    c.hyperlink = c.value
                    c.font = Font(color="1F4FBF", underline="single")
    ws.freeze_panes = "C2"          # шапка и колонки ID/адрес всегда видны
    ws.auto_filter.ref = ws.dimensions

    buf = io.BytesIO()
    wb.save(buf)
    return Response(
        buf.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{name}.xlsx"'},
    )


def _export(cond: str, params: list, name: str, fmt: str):
    rows = _export_rows(cond, params)
    return _xlsx_response(rows, name) if fmt == "xlsx" else _csv_response(rows, name)


@app.get("/api/export.csv")
def export_csv(label: list[int] = Query(..., description="id одной или нескольких меток (ИЛИ)"),
               fmt: ExportFmt = "csv"):
    """Камеры, у которых есть хотя бы одна из меток: /api/export.csv?label=1&label=3&fmt=xlsx"""
    cond = (" WHERE EXISTS (SELECT 1 FROM camera_labels cl "
            "WHERE cl.camera_id = cameras.id AND cl.label_id = ANY(%s))")
    return _export(cond, [label], "cameras_by_label", fmt)


@app.get("/api/export_filtered.csv")
def export_filtered(filters: tuple = Depends(camera_filters), fmt: ExportFmt = "csv"):
    """Выгрузить ровно то, что сейчас отфильтровано в галерее (те же параметры, что у /api/cameras)."""
    cond, params = filters
    return _export(cond, params, "cameras_selection", fmt)


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    return Response(status_code=204)
