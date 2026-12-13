"""Catalogue identity/lifecycle adapter. Media processing belongs to the Java service."""
import hashlib
import hmac
import os
import re
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote

import requests
from fastapi import APIRouter, HTTPException, Request, UploadFile, File, Query
from fastapi.responses import Response
from fastapi.responses import FileResponse
from . import audit_log, db, providers

router = APIRouter()
BACKEND = os.getenv('MEDIA_BACKEND_URL', '').rstrip('/')  # empty: no video backend, CV features are hidden
SERVICE_TOKEN = os.getenv("MEDIA_SERVICE_TOKEN", "")
PUBLIC = os.getenv('PUBLIC_BASE_URL', '').rstrip('/')
PREFIX = os.getenv('PATH_PREFIX', '').rstrip('/')
SECRET = os.getenv('CAMERA_REGISTRY_SECRET', '')
TTL = int(os.getenv('CV_TOKEN_TTL', '3600'))


@router.get('/cv-ui.js', include_in_schema=False)
def ui():
    return FileResponse(db.ROOT / 'app' / 'static' / 'cv-ui.js', media_type='text/javascript')


def save_link(con, camera_id, kind, fingerprint, source_id, upload_path):
    con.execute('''INSERT INTO media_links (camera_id, kind, fingerprint, source_id, upload_path)
                   VALUES (%s, %s, %s, %s, %s)
                   ON CONFLICT (camera_id) DO UPDATE SET kind = EXCLUDED.kind, fingerprint = EXCLUDED.fingerprint,
                       source_id = EXCLUDED.source_id, upload_path = EXCLUDED.upload_path''',
                (camera_id, kind, fingerprint, source_id, upload_path))


def save_event(con, camera_id, wanted_running, error):
    con.execute('''INSERT INTO media_events (camera_id, wanted_running, error) VALUES (%s, %s, %s)
                   ON CONFLICT (camera_id) DO UPDATE SET wanted_running = EXCLUDED.wanted_running,
                       error = EXCLUDED.error''',
                (camera_id, wanted_running, error))


def preview_requested(con, camera_id):
    event = con.execute('SELECT wanted_running FROM media_events WHERE camera_id=%s', (camera_id,)).fetchone()
    return bool(event and event['wanted_running'])


def sign(camera_id, expires):
    return hmac.new(SECRET.encode(), f'{camera_id}:{expires}'.encode(), hashlib.sha256).hexdigest()


def authorized_media(request):
    # A capability is restricted to GET, one catalogue camera, HLS and snapshots.
    match = re.fullmatch(r'/cv/(\d+)/(?:snapshot|hls/[A-Za-z0-9_.-]+)', request.url.path)
    if not SECRET or request.method != 'GET' or not match:
        return False
    try:
        expires = int(request.query_params.get('expires', '0'))
        return expires > time.time() and hmac.compare_digest(
            request.query_params.get('token', ''), sign(int(match[1]), expires))
    except ValueError:
        return False


class HlsSessionNotFound(HTTPException):
    def __init__(self):
        super().__init__(404, 'Трансляция ещё не создана')


def call(method, path, **kwargs):
    if not BACKEND:
        raise HTTPException(503, 'Видеобэкенд не подключён')
    try:
        headers = dict(kwargs.pop('headers', {}))
        if SERVICE_TOKEN:
            headers['Authorization'] = 'Bearer ' + SERVICE_TOKEN
        response = requests.request(method, BACKEND + path, headers=headers, timeout=kwargs.pop('timeout', (5, 120)),
                                    allow_redirects=False, **kwargs)
    except requests.RequestException:
        raise HTTPException(503, 'Видеобэкенд недоступен или не ответил вовремя') from None
    if response.status_code >= 300:
        # Never forward upstream error text: it can contain camera credentials.
        messages = {404: 'Источник не найден', 429: 'Превышен лимит обработки',
                    503: 'Источник недоступен или исчерпан лимит потоков',
                    504: 'Источник не ответил вовремя', 422: 'Неподдерживаемое видео'}
        codes = {
            'STREAM_CAPACITY_REACHED': 'Достигнут лимит одновременно работающих потоков. Остановите другую трансляцию.',
            'STREAM_EXITED': 'FFmpeg завершился до запуска HLS. Проверьте доступность источника и его токен.',
            'STREAM_START_TIMEOUT': 'Источник не подготовил HLS за отведённое время.',
            'STREAM_START_FAILED': 'Не удалось запустить FFmpeg на видеобэкенде.',
            'CAMERA_DISABLED': 'Камера отключена в видеобэкенде.',
        }
        try:
            code = response.json().get('code')
        except (ValueError, AttributeError):
            code = None
        if response.status_code == 404 and code == 'HLS_SESSION_NOT_FOUND':
            raise HlsSessionNotFound()
        raise HTTPException(response.status_code if response.status_code >= 400 else 502,
                            codes.get(code, messages.get(response.status_code, 'Ошибка обработки видео')))
    return response


def camera(con, camera_id):
    row = con.execute('SELECT * FROM cameras WHERE id=%s', (camera_id,)).fetchone()
    if not row:
        raise HTTPException(404, 'Камера не найдена')
    return row


def link(con, camera_id):
    return con.execute('SELECT * FROM media_links WHERE camera_id=%s', (camera_id,)).fetchone()


def playback_sources(con, camera_ids):
    """Select one current playback source for badges, controls and media reads."""
    camera_ids = tuple(camera_ids)
    selected = set(camera_ids)
    links = {row['camera_id']: dict(row) for row in con.execute(
        'SELECT * FROM media_links WHERE camera_id=ANY(%s)', (list(camera_ids),))
        if row['camera_id'] in selected and row['source_id']}
    shared = con.execute("SELECT to_regclass('public.camera_media_bindings') AS name").fetchone()['name']
    if shared:
        bindings = con.execute(
            "SELECT origin_camera_id,remote_id,inference_desired FROM public.camera_media_bindings "
            "WHERE origin_scope='REGISTRY' AND registry_current AND origin_camera_id=ANY(%s)",
            (list(camera_ids),))
        for binding in bindings:
            camera_id = binding['origin_camera_id']
            # Explicit MP4 preview remains separate from the configured network camera.
            if links.get(camera_id, {}).get('kind') != 'videos':
                links[camera_id] = {'camera_id': camera_id, 'kind': 'cameras',
                                    'source_id': binding['remote_id'], 'shared_hls': True,
                                    'analysis_requested': binding['inference_desired']}
    return links


def playback_source(con, camera_id):
    return playback_sources(con, (camera_id,)).get(camera_id)


def remove_source(row):
    if row and row['source_id']:
        with db.connect() as check:
            # Retain a source referenced by durable capture/export history.
            if check.execute("SELECT to_regclass('public.camera_media_bindings') AS name").fetchone()['name']:
                used = check.execute("SELECT 1 FROM public.camera_media_bindings WHERE remote_id=%s",
                                     (row['source_id'],)).fetchone()
                if used:
                    # The durable worker handles unbind/retry even while Java is unavailable.
                    return
        try:
            call('DELETE', f"/api/{row['kind']}/{row['source_id']}")
        except HTTPException as exc:
            if exc.status_code != 404:
                raise


def network_binding(con,cam):
    camera_id=cam['id']; source=cam['stream_url'] or ''
    shared = con.execute("SELECT remote_id FROM public.camera_media_bindings WHERE origin_scope='REGISTRY' "
                         "AND origin_camera_id=%s AND registry_current", (camera_id,)).fetchone()
    if not shared:
        from urllib.parse import urlsplit
        parts = urlsplit(source)
        kind = 'RTSP' if parts.scheme == 'rtsp' else 'HLS' if parts.scheme in ('http','https') and parts.path.lower().endswith('.m3u8') else None
        if kind is None:
            raise HTTPException(422, 'Общий медиапоток поддерживает RTSP и прямой HLS (.m3u8)')
        con.execute("INSERT INTO public.camera_media_bindings(id,origin_camera_id,origin_scope,registry_current,source,source_type,managed,inference_desired,observed,created_at) "
                    "VALUES (%s,%s,'REGISTRY',true,%s,%s,true,false,'PENDING',now())",
                    (str(uuid.uuid4()),camera_id,source,kind))
    return shared


def ensure(con, camera_id):
    cam = camera(con, camera_id)
    row = link(con, camera_id)
    video = row and row['kind'] == 'videos'
    source = cam['stream_url'] or ''
    fingerprint = row['fingerprint'] if video else hashlib.sha256(source.encode()).hexdigest()
    if not video:
        # Network identity is owned by the durable binding, including preview-only cameras.
        # Worker provisions Java after this transaction commits; no HTTP under the row lock.
        network_binding(con, cam)
        return playback_source(con, camera_id)
    if row and row['fingerprint'] != fingerprint:
        remove_source(row)
        con.execute('DELETE FROM media_links WHERE camera_id=%s', (camera_id,))
        row = None
    remote = None
    if row and row['source_id']:
        try:
            remote = call('GET', f"/api/{row['kind']}/{row['source_id']}").json()
            if video or call('GET', stream_path(row) + '/status').json().get('running'):
                return row
        except HTTPException as exc:
            if exc.status_code != 404:
                raise
            remote = None
    kind = 'videos' if video else 'cameras'
    namespace = con.execute("SELECT value FROM integration_config WHERE key='namespace'").fetchone()['value']
    resolved_fingerprint = fingerprint if video else hashlib.sha256(source.encode()).hexdigest()
    key = f'catalogue-{namespace}-{camera_id}-{resolved_fingerprint}'
    if remote:
        if remote.get('name') == key:
            return row
        remove_source(row)
        con.execute('DELETE FROM media_links WHERE camera_id=%s', (camera_id,))
        row = None
    # Recover even if POST committed in Java but its response/database commit was lost.
    field = 'originalFilename' if video else 'name'
    name = key + '.mp4' if video else key
    existing = [x for x in call('GET', f'/api/{kind}').json() if x.get(field) == name]
    if len(existing) > 1:
        raise HTTPException(409, 'Обнаружены дубликаты источника: требуется проверка администратора')
    if existing:
        result = existing[0]
    elif video:
        path = db.DATA_DIR / row['upload_path']
        if not path.is_file():
            raise HTTPException(409, 'Исходный MP4 утрачен; загрузите файл повторно')
        with path.open('rb') as file:
            result = call('POST', '/api/videos', files={'file': (name, file, 'video/mp4')}).json()
    else:
        result = call('POST', '/api/cameras', json={'name': name,
                      'sourceType': 'RTSP' if source.lower().startswith('rtsp:') else 'HLS',
                      'sourceUrl': source}).json()
    source_id = str(uuid.UUID(result['id']))
    save_link(con, camera_id, kind, fingerprint, source_id, row['upload_path'] if video else None)
    return link(con, camera_id)


def stream_path(row):
    suffix = 'simulation' if row['kind'] == 'videos' else 'hls'
    return f"/api/{row['kind']}/{row['source_id']}/{suffix}"


def shared_state(row, action=None):
    """Preview owns one consumer; stopping it cannot stop analysis/capture consumers."""
    if row['kind'] != 'cameras':
        return None
    if not row.get('shared_hls'):
        # Control can receive a legacy media_links row without playback metadata.
        with db.connect() as con:
            if not con.execute("SELECT to_regclass('public.camera_media_bindings') AS name").fetchone()['name']:
                return None
            shared = con.execute(
                "SELECT 1 FROM public.camera_media_bindings WHERE remote_id=%s AND origin_scope='REGISTRY'",
                (row['source_id'],),
            ).fetchone()
        if not shared:
            return None
    path = f"/api/hls/CAMERA/{row['source_id']}"
    if action:
        method = 'PUT' if action == 'start' else 'DELETE'
        value = call(method, path+f"/consumers/registry.{row['camera_id']}.preview", timeout=(2, 18)).json()
        if action == 'stop' and value and value.get('observed') == 'RUNNING':
            # DELETE returns the session without actual playlist readiness.
            value = call('GET', path, timeout=(2, 5)).json()
    else:
        try:
            value = call('GET', path, timeout=(2, 5)).json()
        except HlsSessionNotFound:
            value = None
    value = value or {}
    running = value.get('observed') == 'RUNNING' and value.get('ready', False)
    return {'status': value.get('observed', 'STOPPED'), 'running': running, 'error': value.get('errorCode'),
            **({'retryAt': value['retryAt']} if value.get('retryAt') else {})}


def catalogue_statuses(camera_ids):
    """Read live process state; a backend failure must never mean STOPPED."""
    camera_ids = tuple(camera_ids)
    states = dict.fromkeys(camera_ids, 'NOT_REGISTERED')
    with db.connect() as con:
        sources = playback_sources(con, camera_ids)
    rows = []
    for row in sources.values():
        if row['source_id']:
            rows.append(row)
        else:
            states[row['camera_id']] = 'UNKNOWN'

    def read(row):
        try:
            state = shared_state(row) or call('GET', stream_path(row) + '/status', timeout=(2, 5)).json()
            value = 'RUNNING' if state.get('running') else (
                'STOPPED' if state.get('status') == 'STOPPED' else 'UNKNOWN')
        except HTTPException as exc:
            value = 'NOT_REGISTERED' if exc.status_code == 404 else 'UNKNOWN'
        except (ValueError, AttributeError):
            value = 'UNKNOWN'
        return row['camera_id'], value

    if rows:
        with ThreadPoolExecutor(max_workers=8) as pool:
            states.update(pool.map(read, rows))
    return states


def result(request, camera_id, row, status, *, wanted=False):
    base = PUBLIC or str(request.base_url).rstrip('/') + PREFIX
    expires = int(time.time()) + TTL
    query = f'expires={expires}&token={sign(camera_id, expires)}'
    return {'cameraId': camera_id, 'sourceId': row['source_id'] if row else None,
            'status': status['status'], 'running': status.get('running', False),
            'previewRequested': wanted, 'analysisRequested': bool(row and row.get('analysis_requested')),
            'sourceKind': row['kind'] if row else None,
            'hlsUrl': f'{base}/cv/{camera_id}/hls/index.m3u8?{query}' if row and status.get('running') else None,
            'snapshotUrl': f'{base}/cv/{camera_id}/snapshot?{query}' if row and row['source_id'] else None,
            'expiresAt': expires, 'error': status.get('error'), 'retryAt': status.get('retryAt')}


@router.post('/api/integrations/cameras/{camera_id}/stream/{action}')
def control(camera_id: int, action: str, request: Request):
    if action not in ('start', 'stop'):
        raise HTTPException(404)
    with db.connect() as con:
        # Cross-worker/process serialization; registration is committed before starting FFmpeg.
        db.lock_camera(con, camera_id)
        camera(con, camera_id)
        row = ensure(con, camera_id) if action == 'start' else playback_source(con, camera_id)
        wanted = action == 'start'
        if wanted != preview_requested(con, camera_id):
            audit_log.begin_audit(con, request, "registry_stream")
        save_event(con, camera_id, wanted, None)
    if not row or not row['source_id']:
        preparing = row and (wanted or row.get('analysis_requested'))
        return result(request, camera_id, row, {'status': 'STARTING' if preparing else 'STOPPED'}, wanted=wanted)
    try:
        state = shared_state(row, action) or call('POST', stream_path(row)+'/'+action, timeout=(2, 18)).json()
    except HTTPException as exc:
        if exc.status_code == 503 and row.get('shared_hls'):
            state = {'status': 'UNKNOWN', 'error': 'Команда сохранена. Ожидаем ответа медиасервиса.'}
        elif action == 'stop' and exc.status_code == 404:
            state = {'status': 'STOPPED'}
        else:
            raise
    with db.connect() as con:
        db.lock_camera(con,camera_id)
        current=playback_source(con,camera_id)
        unchanged = bool(current and current['source_id'] == row['source_id'])
        wanted = preview_requested(con, camera_id)
    if not unchanged:
        # The source was replaced/deleted while remote control was in flight.
        if action=='start': shared_state(row,'stop')
        raise HTTPException(409,'Источник изменён во время запуска; обновите камеру')
    return result(request, camera_id, current, state, wanted=wanted)



@router.get('/api/integrations/cameras/{camera_id}/stream/status')
def status(camera_id: int, request: Request):
    with db.connect() as con:
        camera(con, camera_id)
        row = playback_source(con, camera_id)
        wanted = preview_requested(con, camera_id)
    state = {'status': ('STARTING' if wanted or row.get('analysis_requested') else 'STOPPED')
             if row else 'NOT_REGISTERED'}
    if row and row['source_id']:
        try:
            state = shared_state(row) or call('GET', stream_path(row) + '/status').json()
        except HTTPException as exc:
            if exc.status_code != 404:
                raise
            state = {'status': 'MISSING', 'error': 'Источник утрачен; нажмите «Запустить» для восстановления'}
    return result(request, camera_id, row, state, wanted=wanted)


@router.get('/cv/{camera_id}/snapshot')
def snapshot(camera_id: int, second: float = Query(0, ge=0, allow_inf_nan=False)):
    with db.connect() as con:
        camera(con, camera_id)
        row = playback_source(con, camera_id)
        if not row or not row['source_id']:
            raise HTTPException(409, 'Сначала зарегистрируйте источник запуском трансляции')
    response = call('GET', f"/api/{row['kind']}/{row['source_id']}/snapshot", params={'second': second})
    return Response(response.content, media_type='image/jpeg', headers={'Cache-Control': 'no-store'})


@router.get('/cv/{camera_id}/hls/{filename}')
def media(camera_id: int, filename: str, request: Request):
    if not re.fullmatch(r'(index\.m3u8|[A-Za-z0-9_-]+\.ts)', filename):
        raise HTTPException(404)
    with db.connect() as con:
        camera(con, camera_id)
        row = playback_source(con, camera_id)
        if not row or not row['source_id']:
            raise HTTPException(404)
    response = call('GET', f"/streams/{row['kind']}/{row['source_id']}/{filename}")
    body = response.content
    if filename.endswith('.m3u8'):
        query = '&'.join(f'{k}={quote(request.query_params[k])}' for k in ('expires', 'token') if k in request.query_params)
        lines = []
        for line in response.text.splitlines():
            if line and not line.startswith('#'):
                if not re.fullmatch(r'[A-Za-z0-9_-]+\.ts', line):
                    raise HTTPException(502, 'Некорректный HLS-плейлист')
                line += '?' + query if query else ''
            lines.append(line)
        body = '\n'.join(lines).encode()
    return Response(body, media_type='application/vnd.apple.mpegurl' if filename.endswith('.m3u8') else 'video/mp2t',
                    headers={'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer'})


@router.post('/api/integrations/cameras/{camera_id}/video')
def upload(camera_id: int, request: Request, file: UploadFile = File(...)):
    if not (file.filename or '').lower().endswith('.mp4'):
        raise HTTPException(415, 'Выберите MP4')
    directory = db.DATA_DIR / 'uploads'
    directory.mkdir(exist_ok=True)
    path = directory / f'{uuid.uuid4()}.mp4'
    digest = hashlib.sha256()
    size = 0
    try:
        with path.open('wb') as target:
            while chunk := file.file.read(1024 * 1024):
                size += len(chunk)
                if size > 500 * 1024 * 1024:
                    raise HTTPException(413, 'Максимальный размер MP4: 500 MB')
                digest.update(chunk)
                target.write(chunk)
        if not size:
            raise HTTPException(422, 'Пустой файл')
        with db.connect() as con:
            db.lock_camera(con, camera_id)
            camera(con, camera_id)
            old = link(con, camera_id)
            if old and old['kind'] == 'videos' and old['fingerprint'] == digest.hexdigest():
                return {'cameraId': camera_id, 'sourceId': ensure(con, camera_id)['source_id']}
            audit_log.begin_audit(con, request, 'registry_video')
            save_link(con, camera_id, 'videos', digest.hexdigest(), None, str(path.relative_to(db.DATA_DIR)))
            # Validate/register the replacement before stopping a working source.
            # A failed upload rolls back the mapping; retry adopts its stable remote identity.
            row = ensure(con, camera_id)
            remove_source(old)
            con.execute('DELETE FROM media_events WHERE camera_id=%s', (camera_id,))
            return {'cameraId': camera_id, 'sourceId': row['source_id']}
    finally:
        # Keep original files referenced by the catalogue, including failed remote uploads.
        with db.connect() as con:
            used = con.execute('SELECT 1 FROM media_links WHERE upload_path=%s',
                               (str(path.relative_to(db.DATA_DIR)),)).fetchone()
        if not used:
            path.unlink(missing_ok=True)


@router.delete('/api/cameras/{camera_id}', status_code=204)
def delete(camera_id: int, request: Request):
    with db.connect() as con:
        db.lock_camera(con, camera_id)
        camera(con, camera_id)
        remove_source(link(con, camera_id))
        con.execute('DELETE FROM media_links WHERE camera_id=%s', (camera_id,))
        con.execute('DELETE FROM media_events WHERE camera_id=%s', (camera_id,))
        audit_log.begin_audit(con, request, 'registry_camera')
        con.execute('DELETE FROM cameras WHERE id=%s', (camera_id,))
    # Catalogue thumbnails and retained original MP4s are deliberately not purged.


@router.delete('/api/integrations/cameras/{camera_id}/video', status_code=204)
def use_catalogue_stream(camera_id: int, request: Request):
    with db.connect() as con:
        db.lock_camera(con, camera_id)
        camera(con, camera_id)
        row = link(con, camera_id)
        if row and row['kind'] == 'videos':
            remove_source(row)
            audit_log.begin_audit(con, request, 'registry_video')
            con.execute('DELETE FROM media_links WHERE camera_id=%s', (camera_id,))
            con.execute('DELETE FROM media_events WHERE camera_id=%s', (camera_id,))


@router.get('/api/integrations/cameras/{camera_id}/resolved-source')
def resolved_source(camera_id: int, request: Request, refresh: bool = False):
    from . import access
    if not access.has_control_token(request):
        raise HTTPException(403, 'Internal resolver credential required')
    with db.connect() as con:
        cam = dict(camera(con,camera_id))
    # Provider HTTP occurs after releasing the database transaction.
    try:
        url = providers.resolve(cam, refresh=True) if refresh else providers.resolve(cam)
    except (providers.Unsupported, requests.RequestException, RuntimeError, ValueError, KeyError):
        raise HTTPException(503, 'Provider source resolution unavailable') from None
    return {'configured_source': cam['stream_url'] or '', 'url': url}
