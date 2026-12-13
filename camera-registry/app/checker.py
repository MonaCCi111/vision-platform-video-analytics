"""Проверка камер: жива ли камера и как выглядит кадр.

Для каждой камеры:
  0. если провайдер отдаёт готовый JPEG, берём его для превью;
  1. при недоступном JPEG для managed-камер используем общий HLS через Java;
  2. для остальных источников — прежняя проверка через адаптер и OpenCV;
  3. используем HTTP-ответ для классификации отказа в доступе или недоступного адреса;
  4. забираем один кадр через OpenCV и сохраняем превью в data/thumbs/<id>.jpg;
  5. попутно записываем формат потока: HLS/MJPEG, кодек (H.264/H.265…), fps, битрейт, звук.

Запуск: docker compose exec camera-registry python -m app.checker ...
    python -m app.checker                  # только ещё не проверенные камеры
    python -m app.checker --all            # все камеры заново
    python -m app.checker --failed         # только неудачные (рабочие не трогаем)
    python -m app.checker --city Уфа --limit 50
    python -m app.checker --ids 12 15 40
"""
import argparse
import os
import re
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from fastapi import HTTPException
from datetime import datetime, timezone

# Таймауты FFmpeg внутри OpenCV (микросекунды). Без них битый поток может висеть минутами.
os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "timeout;10000000|rw_timeout;10000000")

import cv2  # noqa: E402
import numpy as np  # noqa: E402
import requests  # noqa: E402

from . import db, providers  # noqa: E402

HTTP_TIMEOUT = 10
OPEN_TIMEOUT_MS = 15000
THUMB_WIDTH = 960


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def http_probe(url: str) -> tuple[str, str] | None:
    """Возвращает (status, error), если по HTTP уже ясно, что кадр не получить."""
    try:
        r = requests.get(url, timeout=HTTP_TIMEOUT, stream=True, headers=providers.HEADERS)
        code = r.status_code
        r.close()
    except requests.exceptions.SSLError as e:
        return "error", f"SSL: {e.__class__.__name__}"
    except requests.RequestException as e:
        return "dead", f"Нет соединения: {e.__class__.__name__}"
    if code in (401, 403):
        return "token_expired", f"HTTP {code}: источник отклонил доступ"
    if code == 404:
        return "dead", "HTTP 404: поток не найден"
    if code >= 400:
        return "dead", f"HTTP {code}"
    return None


def grab_frame(url: str) -> tuple:
    """Возвращает (кадр или None, сведения о потоке от FFmpeg: кодек и частота кадров)."""
    cap = cv2.VideoCapture(
        url, cv2.CAP_FFMPEG,
        [cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, OPEN_TIMEOUT_MS, cv2.CAP_PROP_READ_TIMEOUT_MSEC, OPEN_TIMEOUT_MS],
    )
    try:
        if not cap.isOpened():
            return None, {}
        meta = {}
        fourcc = int(cap.get(cv2.CAP_PROP_FOURCC) or 0)
        if fourcc:
            tag = "".join(chr((fourcc >> 8 * i) & 0xFF) for i in range(4)).strip().lower()
            meta["video_codec"] = FOURCC_NAMES.get(tag, tag.upper() or None)
        fps = cap.get(cv2.CAP_PROP_FPS) or 0
        if 0 < fps < 121:
            meta["fps"] = round(fps, 1)
        frame = None
        # первые кадры HLS иногда битые/серые: читаем несколько и берём последний удачный
        for _ in range(5):
            ok, f = cap.read()
            if ok and f is not None:
                frame = f
        return frame, meta
    finally:
        cap.release()


# ---------- формат потока ----------

FOURCC_NAMES = {"h264": "H.264", "avc1": "H.264", "x264": "H.264", "hevc": "H.265", "hev1": "H.265",
                "hvc1": "H.265", "h265": "H.265", "mjpg": "MJPEG", "mjpeg": "MJPEG", "mp4v": "MPEG-4"}
H264_PROFILES = {"42": "Baseline", "4d": "Main", "58": "Extended", "64": "High"}


def _codecs(codecs: str) -> dict:
    """"avc1.4d0028,mp4a.40.2" -> {"video_codec": "H.264 Main", "audio_codec": "AAC"}"""
    out = {}
    for c in (x.strip().lower() for x in codecs.split(",") if x.strip()):
        if c.startswith(("avc1", "avc3")):
            prof = H264_PROFILES.get(c[5:7], "")
            out["video_codec"] = ("H.264 " + prof).strip()
        elif c.startswith(("hvc1", "hev1")):
            out["video_codec"] = "H.265"
        elif c.startswith("mp4a"):
            out["audio_codec"] = "AAC"
        elif c.startswith(("ac-3", "ec-3")):
            out["audio_codec"] = c.upper()
        elif c.startswith("opus"):
            out["audio_codec"] = "Opus"
    return out


def stream_info(url: str) -> dict:
    """Формат потока по ссылке и, для HLS, по мастер-плейлисту (кодеки, разрешение, fps, битрейт)."""
    low = url.lower().split("?")[0]
    if low.endswith(".m3u8"):
        info = {"stream_format": "HLS"}
        try:
            r = requests.get(url, timeout=HTTP_TIMEOUT, headers=providers.HEADERS)
            text = r.text if r.status_code == 200 else ""
        except requests.RequestException:
            text = ""
        best = None
        for line in text.splitlines():
            if line.startswith("#EXT-X-STREAM-INF:"):
                attrs = dict(re.findall(r'([A-Z0-9-]+)=("[^"]*"|[^,]*)', line.split(":", 1)[1]))
                attrs = {k: v.strip('"') for k, v in attrs.items()}
                bw = int(attrs.get("BANDWIDTH", "0") or 0)
                if best is None or bw > int(best.get("BANDWIDTH", "0") or 0):
                    best = attrs
        if best:
            info.update(_codecs(best.get("CODECS", "")))
            if best.get("FRAME-RATE"):
                info["fps"] = round(float(best["FRAME-RATE"]), 1)
            bw = best.get("AVERAGE-BANDWIDTH") or best.get("BANDWIDTH")
            if bw:
                info["bitrate_kbps"] = int(bw) // 1000
            if best.get("RESOLUTION"):
                info["stream_resolution"] = best["RESOLUTION"]
        return info
    if "mjpg" in low or "mjpeg" in low:
        return {"stream_format": "MJPEG", "video_codec": "MJPEG"}
    if low.endswith((".jpg", ".jpeg")):
        return {"stream_format": "JPEG-снимки"}
    if low.startswith("rtsp"):
        return {"stream_format": "RTSP"}
    return {}


def _publish(path,content):
    temporary=path.with_name(path.name+'.'+uuid.uuid4().hex+'.part')
    try:
        temporary.write_bytes(content)
        os.replace(temporary,path)
    finally:
        temporary.unlink(missing_ok=True)


CONFIGURATION_FIELDS=('stream_url','embed_url','refresh_url','source_page','provider')


def configuration(camera):
    return tuple(camera.get(key) for key in CONFIGURATION_FIELDS)


def save_thumb(camera_id: int, frame) -> bool:
    h, w = frame.shape[:2]
    if w > THUMB_WIDTH:
        frame = cv2.resize(frame, (THUMB_WIDTH, int(h * THUMB_WIDTH / w)), interpolation=cv2.INTER_AREA)
    # cv2.imwrite на Windows молча не пишет файлы по путям с кириллицей («Учёба»),
    # поэтому кодируем JPEG в память и пишем средствами Python
    ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 85])
    if not ok:
        raise RuntimeError("Не удалось закодировать JPEG")
    content = buf.tobytes()
    path = db.thumb_path(camera_id)
    try:
        if path.read_bytes() == content:
            return False
    except FileNotFoundError:
        pass
    _publish(path, content)
    write_small(camera_id, frame)
    return True


def write_small(camera_id: int, frame) -> None:
    """Уменьшенная копия превью для сетки галереи (в ~4 раза легче)."""
    h, w = frame.shape[:2]
    if w > db.SMALL_WIDTH:
        frame = cv2.resize(frame, (db.SMALL_WIDTH, int(h * db.SMALL_WIDTH / w)), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 80])
    if ok:
        _publish(db.small_path(camera_id),buf.tobytes())


def grab_snapshot(url: str):
    """Готовый JPEG от API провайдера: быстрее и надёжнее, чем декодировать видео."""
    try:
        with requests.get(url, timeout=(3, 5), headers={**providers.HEADERS, "Cache-Control": "no-cache"}, stream=True) as response:
            if response.status_code != 200:
                return None
            body = bytearray()
            for chunk in response.iter_content(65536):
                body.extend(chunk)
                if len(body) > 8 * 1024 * 1024:
                    return None
        return cv2.imdecode(np.frombuffer(body, np.uint8), cv2.IMREAD_COLOR) if body else None
    except requests.RequestException:
        return None


INFO_KEYS = ("stream_format", "video_codec", "audio_codec", "fps", "bitrate_kbps")


def _ok(result: dict, cam, frame, info: dict) -> dict:
    h, w = frame.shape[:2]
    return {**result, **info, "status": "ok", "resolution": f"{w}x{h}", "has_thumb": 1, "_frame":frame}


def _backend_frame(remote_id, timeout):
    from . import integration
    response = integration.call('GET', f'/api/cameras/{remote_id}/snapshot', timeout=timeout)
    return cv2.imdecode(np.frombuffer(response.content, np.uint8), cv2.IMREAD_COLOR)


def _ready_hls_frame(camera_id):
    from . import integration
    with db.connect() as con:
        row = integration.playback_source(con, camera_id)
    if not row or not row.get('shared_hls') or not row['source_id']:
        return None
    try:
        state = integration.shared_state(row)
        if state and state['running']:
            return _backend_frame(row['source_id'], (2, 12))
    except (HTTPException, ValueError, cv2.error):
        pass
    return None


def check_camera(cam, *, prefer_live=False) -> dict:
    result = {"_configuration":configuration(cam), "id": cam["id"], "status": "error", "last_error": None, "resolution": None, "has_thumb": 0,
              **{k: None for k in INFO_KEYS}}
    from . import integration
    from urllib.parse import urlsplit
    parts=urlsplit(cam['stream_url'] or '')
    managed_format = parts.scheme == "rtsp" or (parts.scheme in ("http", "https") and parts.path.lower().endswith(".m3u8"))
    media_info = {"stream_format": "RTSP" if parts.scheme == "rtsp" else "HLS"}
    if prefer_live and integration.BACKEND and managed_format:
        frame = _ready_hls_frame(cam["id"])
        if frame is not None:
            return _ok(result, cam, frame, media_info)

    # Explicit and scheduled refreshes need a live frame: provider JPEG endpoints can
    # return a cached image for hours even with Cache-Control: no-cache.
    try:
        snapshot_url = None if prefer_live and integration.BACKEND and managed_format else providers.snapshot_url(cam)
        provider_frame = grab_snapshot(snapshot_url) if snapshot_url else None
        if provider_frame is not None:
            return _ok(result, cam, provider_frame, {})
    except (providers.Unsupported, requests.RequestException, RuntimeError, ValueError, cv2.error):
        pass

    if integration.BACKEND and managed_format:
        try:
            deadline = time.monotonic() + 35
            while True:
                with db.connect() as con:
                    db.lock_camera(con, cam['id'])
                    current = integration.camera(con, cam['id'])
                    if configuration(current) != result["_configuration"]:
                        return {**result, "last_error": "Источник изменён во время проверки"}
                    managed = integration.network_binding(con, current)
                if managed and managed['remote_id']:
                    break
                if time.monotonic() >= deadline:
                    return {**result, "last_error": "Общий медиапоток подготавливается"}
                time.sleep(0.5)
            # The shared stream may need the configured 45-second startup window
            # plus up to 15 seconds to extract its first JPEG.
            frame = _backend_frame(managed['remote_id'], (3, 65))
        except HTTPException as error:
            return {**result, "last_error": f"Кадр из общего медиапотока недоступен (HTTP {error.status_code})"}
        except (cv2.error, ValueError):
            frame = None
        if frame is None:
            return {**result, "last_error": "Общий медиапоток не вернул JPEG"}
        return _ok(result, cam, frame, media_info)
    # 1. свежая ссылка на поток (нужна и для сведений о формате)
    url, resolve_error = None, None
    try:
        url = providers.resolve(cam)
    except providers.Unsupported as e:
        return {**result, "status": "unsupported", "last_error": str(e)}
    except Exception as e:  # адаптер упал: сеть, формат ответа и т.п.
        resolve_error = "Не удалось обновить ссылку у провайдера"

    info = {}
    if url and url.startswith("http"):
        try:
            info = stream_info(url)
        except Exception:
            info = {}
    info = {k: v for k, v in info.items() if k in INFO_KEYS}

    if resolve_error:
        return {**result, "last_error": resolve_error}

    # 3. видеопоток через OpenCV
    if url.startswith("http"):
        probe = http_probe(url)
        if probe:
            return {**result, "status": probe[0], "last_error": probe[1]}

    frame, meta = grab_frame(url)
    if frame is None:
        return {**result, "status": "dead", "last_error": "Поток открылся, но кадр не получен"}
    for k, v in meta.items():  # из плейлиста сведения точнее, FFmpeg — запасной вариант
        info.setdefault(k, v)
    return _ok(result, cam, frame, info)


def save_result(res: dict, *, force=False, on_saved=None) -> tuple[bool, bool]:
    with db.connect() as con:
        db.lock_camera(con,res['id'])
        current=con.execute('SELECT * FROM cameras WHERE id=%s',(res['id'],)).fetchone()
        if current is None or ('_configuration' in res and configuration(current)!=res['_configuration']):
            return False, False
        changed = res.get('_frame') is not None and save_thumb(res['id'], res['_frame'])
        con.execute(
            """UPDATE cameras SET status = %(status)s, last_error = %(last_error)s, checked_at = %(checked_at)s,
                   resolution = COALESCE(%(resolution)s, resolution),
                   stream_format = COALESCE(%(stream_format)s, stream_format),
                   video_codec = COALESCE(%(video_codec)s, video_codec),
                   audio_codec = COALESCE(%(audio_codec)s, audio_codec),
                   fps = COALESCE(%(fps)s, fps),
                   bitrate_kbps = COALESCE(%(bitrate_kbps)s, bitrate_kbps),
                   has_thumb = %(show_thumb)s
               WHERE id = %(id)s""",
            {**{k: None for k in INFO_KEYS}, **{key:value for key,value in res.items() if not key.startswith("_")}, "checked_at": _now(), "show_thumb": changed or (not force and current["has_thumb"])},
        )
        if on_saved is not None:
            on_saved(con, current, res["status"])

    return True, changed


def select_cameras(args) -> list:
    where, params = [], []
    if args.ids:
        where.append("id = ANY(%s)")
        params.append(args.ids)
    elif args.failed:
        # только неудачные: рабочие камеры не трогаем (удобно при смене сети/VPN)
        where.append("status IN ('dead', 'token_expired', 'error')")
    elif not args.all:
        # новые + рабочие, у которых почему-то нет превью
        where.append(f"({PENDING_SQL})")
    if args.city:
        where.append("city ILIKE %s")
        params.append(f"%{args.city}%")
    if args.provider:
        where.append("provider ILIKE %s")
        params.append(f"%{args.provider}%")
    sql = "SELECT * FROM cameras" + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY id"
    if args.limit:
        sql += f" LIMIT {int(args.limit)}"
    with db.connect() as con:
        return con.execute(sql, params).fetchall()


PENDING_SQL = "status = 'new' OR (status = 'ok' AND NOT has_thumb)"
# прогресс текущего прогона (читает веб-интерфейс)
progress = {"running": False, "done": 0, "total": 0, "mode": "check", "failed": 0}


def pending_cameras() -> list:
    with db.connect() as con:
        return con.execute(f"SELECT * FROM cameras WHERE {PENDING_SQL} ORDER BY id").fetchall()


# Share the same concurrency budget between manual and batch checks in this process.
MAX_CHECKS = max(1, min(3, int(os.getenv("CAMERA_PREVIEW_MAX_CONCURRENT", "3"))))
_check_slots = threading.BoundedSemaphore(MAX_CHECKS)
_active_ids: set[int] = set()
_active_lock = threading.Lock()
_run_lock = threading.Lock()


def check_and_save(cam, *, refresh=False, force=False, wait=False, on_saved=None):
    """Save a manual result or report successful photo publication for a batch item."""
    camera_id = cam["id"]
    with _active_lock:
        if camera_id in _active_ids:
            return False
        _active_ids.add(camera_id)
    try:
        if not _check_slots.acquire(blocking=wait):
            return False
        try:
            try:
                result = check_camera(cam, prefer_live=refresh or not wait)
            except Exception:
                result = {"_configuration": configuration(cam), "id": camera_id, "status": "error",
                          "last_error": "Не удалось проверить камеру", "resolution": None, "has_thumb": 0}
            save_options = {"force": force}
            if on_saved is not None:
                save_options["on_saved"] = on_saved
            saved, changed = save_result(result, **save_options)
            if refresh:
                return saved and changed
            # A single recheck returns the saved error state as well as a successful result.
            return saved and (not wait or result["status"] == "ok")
        finally:
            _check_slots.release()
    finally:
        with _active_lock:
            _active_ids.remove(camera_id)


def _begin(cameras, refresh):
    if not _run_lock.acquire(blocking=False):
        return None
    run_id = uuid.uuid4().hex
    progress.update(running=True, done=0, total=len(cameras), mode="refresh" if refresh else "check",
                    failed=0, run_id=run_id, phase="check", retry_done=0, retry_total=0)
    return run_id


def _locked_run(cameras, workers, refresh, force=False):
    try:
        updated = failed = 0
        retry = []
        with ThreadPoolExecutor(max_workers=min(workers, MAX_CHECKS)) as pool:
            futures = {pool.submit(check_and_save, cam, refresh=refresh, force=force, wait=True): cam for cam in cameras}
            for count, future in enumerate(as_completed(futures), 1):
                try:
                    success = future.result()
                except Exception:
                    success = False
                updated += int(success)
                failed += int(not success)
                if not success:
                    retry.append(futures[future])
                progress.update(done=count, failed=failed)
        if refresh and retry:
            # Drain the main queue before one sequential retry. Cold HLS startup
            # and JPEG extraction can temporarily exhaust a small server's budget.
            # Read current source settings after the first pass, outside media I/O.
            with db.connect() as con:
                current = {cam["id"]: cam for cam in con.execute(
                    "SELECT * FROM cameras WHERE id = ANY(%s)", ([cam["id"] for cam in retry],)
                ).fetchall()}
            progress.update(phase="retry", retry_total=len(retry))
            for count, previous in enumerate(retry, 1):
                cam = current.get(previous["id"])
                try:
                    success = bool(cam) and check_and_save(cam, refresh=True, force=force, wait=True)
                except Exception:
                    success = False
                updated += int(success)
                failed -= int(success)
                progress.update(retry_done=count, failed=failed)
        return {"ok": updated, "failed": failed}
    finally:
        progress["running"] = False
        _run_lock.release()


def run(cameras, workers=MAX_CHECKS, refresh=False):
    if not _begin(cameras, refresh):
        return {}
    return _locked_run(cameras, workers, refresh)


def start(cameras, workers=MAX_CHECKS, refresh=False, *, force=False):
    if not cameras:
        return None
    run_id = _begin(cameras, refresh)
    if run_id:
        threading.Thread(target=_locked_run, args=(cameras, workers, refresh, force), daemon=True).start()
    return run_id


def start_due_previews(interval_seconds):
    with db.connect() as con:
        cameras = con.execute(
            "SELECT * FROM cameras WHERE checked_at IS NULL OR checked_at <= now() - make_interval(secs => %s) "
            "ORDER BY checked_at NULLS FIRST, id",
            (interval_seconds,),
        ).fetchall()
    return start(cameras, workers=max(1, MAX_CHECKS - 1), refresh=True)


def main() -> None:
    p = argparse.ArgumentParser(description="Проверка камер и снятие превью")
    p.add_argument("--all", action="store_true", help="проверить все камеры, а не только новые")
    p.add_argument("--failed", action="store_true",
                   help="перепроверить только неудачные (не отвечает / протух токен / ошибка)")
    p.add_argument("--ids", type=int, nargs="*", help="проверить только эти id")
    p.add_argument("--city", help="фильтр по городу (подстрока)")
    p.add_argument("--provider", help="фильтр по провайдеру (подстрока)")
    p.add_argument("--limit", type=int, help="не больше N камер")
    p.add_argument("--workers", type=int, choices=range(1, MAX_CHECKS + 1), default=MAX_CHECKS,
                   help="сколько камер проверять параллельно")
    args = p.parse_args()

    db.init()
    cameras = select_cameras(args)
    if not cameras:
        print("Нечего проверять. Используйте --all, чтобы перепроверить все камеры.")
        return
    print(f"Проверяем камер: {len(cameras)} (потоков: {args.workers})\n")
    run(cameras, args.workers)


if __name__ == "__main__":
    main()
