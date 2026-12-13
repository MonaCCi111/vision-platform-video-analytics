import concurrent.futures
import uuid

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import access, db, integration as adapter


class Reply:
    def __init__(self, value=None, content=b''):
        self.value, self.content = value, content
        self.text = content.decode(errors='replace')
    def json(self):
        return self.value


@pytest.fixture
def service(clean_db, tmp_path, monkeypatch):
    monkeypatch.setattr(db, 'DATA_DIR', tmp_path)
    monkeypatch.setattr(db, 'THUMBS_DIR', tmp_path / 'thumbs')
    monkeypatch.setattr(db, 'SMALL_DIR', tmp_path / 'thumbs' / 'small')
    db.init()
    monkeypatch.setattr(access, 'CONTROL_TOKEN', 'test-secret')
    monkeypatch.setattr(adapter, 'SECRET', 'signing-secret')
    monkeypatch.setattr(adapter, 'PUBLIC', 'http://testserver')
    monkeypatch.setenv('CAMERA_AUTOCHECK', '0')
    from app import main
    with db.connect() as con:
        con.execute("INSERT INTO cameras(name,stream_url) VALUES ('test','rtsp://user:password@camera/live')")
    records, running, calls = {}, set(), []
    consumers = {}
    def call(method, path, **kwargs):
        calls.append((method, path))
        parts = path.strip('/').split('/')
        if parts[0] == 'streams':
            body = b'#EXTM3U\n#EXTINF:2,\nsegment_000001.ts\n' if path.endswith('m3u8') else b'segment'
            return Reply(content=body)
        if parts[:2]==['api','hls']:
            source_id=parts[3]
            if source_id not in records: raise HTTPException(404)
            group=consumers.setdefault(source_id,set())
            if len(parts)>4:
                if method=='PUT': group.add(parts[-1]); running.add(source_id)
                if method=='DELETE':
                    group.discard(parts[-1])
                    if not group: running.discard(source_id)
            return Reply({'observed':'RUNNING' if source_id in running else 'STOPPED','ready':source_id in running})
        kind = parts[1]
        if len(parts) == 2:
            if method == 'GET':
                return Reply([r for r in records.values() if r['kind'] == kind])
            data = kwargs.get('json', {'originalFilename': kwargs.get('files', {}).get('file', [''])[0]})
            source_id = str(uuid.uuid4())
            records[source_id] = dict(data, id=source_id, kind=kind, sourceUrl='rtsp://***:***@camera/live')
            return Reply(records[source_id])
        source_id = parts[2]
        if source_id not in records:
            raise HTTPException(404)
        if method == 'DELETE':
            del records[source_id]; running.discard(source_id)
            return Reply()
        if path.endswith('/snapshot'):
            return Reply(content=b'\xff\xd8jpeg')
        if len(parts) > 3:
            if parts[-1] == 'start': running.add(source_id)
            if parts[-1] == 'stop': running.discard(source_id)
            return Reply({'status': 'RUNNING' if source_id in running else 'STOPPED', 'running': source_id in running})
        return Reply(records[source_id])
    monkeypatch.setattr(adapter, 'call', call)
    client = TestClient(main.app)
    client.headers['Authorization'] = 'Bearer test-secret'
    def provision():
        # Simulated durable worker: this fixture validates DB/API contracts, not actual media processes.
        with db.connect() as con:
            rows=con.execute("SELECT * FROM public.camera_media_bindings ORDER BY id FOR UPDATE").fetchall()
            for row in rows:
                if row['registry_current'] and not row['remote_id']:
                    identifier=str(uuid.uuid4())
                    records[identifier]={'id':identifier,'kind':'cameras','sourceUrl':'rtsp://***:***@camera/live'}
                    con.execute("UPDATE public.camera_media_bindings SET remote_id=%s WHERE id=%s",(identifier,row['id']))
                elif not row['registry_current'] and row['remote_id']:
                    group=consumers.setdefault(row['remote_id'],set()); group.discard(f"registry.{row['origin_camera_id']}.preview")
                    if not group: running.discard(row['remote_id'])
    client.provision=provision
    return client, records, running, calls


def start(client,camera_id=1):
    response=client.post(f'/api/integrations/cameras/{camera_id}/stream/start')
    assert response.status_code==200,response.text
    if response.json()['sourceId'] is None:
        client.provision()
        response=client.post(f'/api/integrations/cameras/{camera_id}/stream/start')
    assert response.status_code==200,response.text
    return response.json()


def test_cv_gallery_live_filter_and_pagination(service, monkeypatch):
    client, records, running, calls = service
    with db.connect() as con:
        con.execute("INSERT INTO cameras(name,stream_url) VALUES ('second','rtsp://second/live')")
    assert client.get('/api/cameras').json()['items'][0]['cv_status'] == 'NOT_REGISTERED'
    start(client,2)
    page = client.get('/api/cameras?cv_status=running&limit=1').json()
    assert page['total'] == 1
    assert page['items'][0]['id'] == 2  # Filter before pagination, not after.
    assert page['items'][0]['cv_status'] == 'RUNNING'
    assert client.get('/api/cameras?cv_status=inactive').json()['total'] == 1
    running.clear()  # Process stopped independently of the catalogue.
    assert client.get('/api/cameras?cv_status=running').json()['total'] == 0
    assert client.get('/api/cameras').json()['items'][1]['cv_status'] == 'STOPPED'
    def unavailable(*args, **kwargs):
        raise HTTPException(503)
    monkeypatch.setattr(adapter, 'call', unavailable)
    assert client.get('/api/cameras?cv_status=inactive').json()['total'] == 1
    unknown = client.get('/api/cameras?cv_status=unknown').json()
    assert unknown['total'] == 1
    assert unknown['items'][0]['id'] == 2
    assert unknown['items'][0]['cv_status'] == 'UNKNOWN'


def test_repeat_concurrent_restart_and_lost_mapping(service):
    client, records, running, calls = service
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: start(client), range(4)))
    assert len({x['sourceId'] for x in results}) == 1
    assert len(records) == 1
    with db.connect() as con:
        con.execute('DELETE FROM media_links')
    assert start(client)['sourceId'] == results[0]['sourceId']
    assert len(records) == 1
    running.clear()  # Java restart, persistent source still exists
    assert client.get('/api/integrations/cameras/1/stream/status').json()['status'] == 'STOPPED'
    start(client)
    records.clear()
    assert client.get('/api/integrations/cameras/1/stream/status').json()['status'] == 'MISSING'
    assert client.post('/api/integrations/cameras/1/stream/start').status_code==404
    assert not records  # A reset Java database requires an operator reset of the linked dev environment.


def test_change_delete_and_masked_url(service):
    client, records, running, calls = service
    old = start(client)['sourceId']
    with db.connect() as con:
        con.execute("UPDATE cameras SET stream_url='rtsp://new:secret@camera/live' WHERE id=1")
    new = start(client)['sourceId']
    client.provision()
    assert new!=old and old in records and old not in running
    assert len(records)==2
    assert client.delete('/api/cameras/1').status_code == 204
    client.provision()
    assert records and not running  # Source history is retained; active consumers are stopped.
    assert client.get('/api/integrations/cameras/1/stream/status').status_code == 404


def test_readonly_tokens_playlist_and_auth(service):
    client, records, running, calls = service
    data = start(client)
    client.headers.pop('Authorization')
    assert client.get('/api/cameras').status_code == 401
    assert client.post('/api/integrations/cameras/1/stream/start').status_code == 401
    playlist = client.get(data['hlsUrl'])
    assert playlist.status_code == 200
    segment = playlist.text.splitlines()[-1]
    assert 'token=' in segment
    assert client.get(data['hlsUrl'].split('index.m3u8')[0] + segment).content == b'segment'
    assert client.get(data['snapshotUrl']).content.startswith(b'\xff\xd8')
    assert client.get(data['snapshotUrl'].replace('/cv/1/', '/cv/2/')).status_code == 401
    assert client.get(data['snapshotUrl'] + 'x').status_code == 401
    assert client.get('/cv/1/snapshot?expires=1&token=' + adapter.sign(1, 1)).status_code == 401


def test_video_repeat_restore_stop_and_snapshot(service):
    client, records, running, calls = service
    for _ in range(2):
        assert client.post('/api/integrations/cameras/1/video', files={'file': ('a.mp4', b'mp4')}).status_code == 200
    assert len(records) == 1
    data = start(client)
    assert any(path.endswith('/simulation/start') for _, path in calls)
    records.clear()
    assert start(client)['sourceId'] != data['sourceId']
    assert client.get('/cv/1/snapshot?second=12.5').status_code == 200
    assert client.get('/cv/1/snapshot?second=-1').status_code == 422
    assert client.post('/api/integrations/cameras/1/stream/stop').json()['status'] == 'STOPPED'


def test_catalogue_delete_persists_stop_intent_while_java_is_unavailable(service,monkeypatch):
    client,records,running,calls=service
    old=start(client)['sourceId']
    def failed(*args,**kwargs): raise HTTPException(503,'unavailable')
    monkeypatch.setattr(adapter,'call',failed)
    assert client.delete('/api/cameras/1').status_code==204
    assert client.get('/api/cameras/1').status_code==404
    client.provision()
    assert old in records and old not in running


def test_origin_and_unsupported_source(service):
    client, *_ = service
    assert client.post('/api/integrations/cameras/1/stream/start', headers={'Origin': 'https://evil.example'}).status_code == 403
    with db.connect() as con:
        con.execute("UPDATE cameras SET stream_url='file:///secret'")
    assert client.post('/api/integrations/cameras/1/stream/start').status_code == 422


def test_failed_replacement_preserves_live_source(service, monkeypatch):
    client, records, running, calls = service
    old = start(client)['sourceId']
    original = adapter.call
    def fail_video(method, path, **kwargs):
        if method == 'POST' and path == '/api/videos':
            raise HTTPException(422, 'Неподдерживаемое видео')
        return original(method, path, **kwargs)
    monkeypatch.setattr(adapter, 'call', fail_video)
    assert client.post('/api/integrations/cameras/1/video', files={'file': ('broken.mp4', b'bad')}).status_code == 422
    assert old in running
    assert start(client)['sourceId'] == old


def test_put_invalidates_source_and_video_detach(service):
    client, records, running, calls = service
    old = start(client)['sourceId']
    assert client.put('/api/cameras/1', json={'name': 'renamed', 'stream_url': 'rtsp://other/live'}).status_code == 200
    client.provision()
    assert old in records and old not in running
    current = start(client)['sourceId']
    assert current != old
    upload = client.post('/api/integrations/cameras/1/video', files={'file': ('a.mp4', b'mp4')})
    assert upload.status_code == 200
    assert upload.json()['sourceId'] != current
    assert client.delete('/api/integrations/cameras/1/video').status_code == 204
    restored = client.get('/api/integrations/cameras/1/stream/status').json()
    assert restored['sourceId'] == current
    assert restored['running'] is True
    assert start(client)['sourceId'] == current


def test_upstream_errors_are_redacted(monkeypatch):
    monkeypatch.setattr(adapter, 'BACKEND', 'http://backend')
    def fail(*args, **kwargs):
        raise adapter.requests.ConnectionError('rtsp://secret:password@host')
    monkeypatch.setattr(adapter.requests, 'request', fail)
    with pytest.raises(HTTPException) as error:
        adapter.call('GET', '/api/cameras')
    assert error.value.status_code == 503
    assert 'password' not in error.value.detail


def test_provider_refresh_is_internal_and_preview_reuses_source_identity(service,monkeypatch):
    client,records,running,calls=service
    resolved=[]
    def resolve(cam):
        resolved.append(True)
        return 'https://camera/live.m3u8?token='+str(len(resolved))
    monkeypatch.setattr(adapter.providers,'resolve',resolve)
    first=start(client)
    client.post('/api/integrations/cameras/1/stream/stop').raise_for_status()
    assert start(client)['sourceId']==first['sourceId']
    assert not resolved
    response=client.get('/api/integrations/cameras/1/resolved-source')
    assert response.status_code==200 and response.json()['url'].endswith('token=1')
    assert len(records)==1


def test_provider_forbidden_is_redacted_at_internal_resolver(service,monkeypatch):
    client,*_=service
    def forbidden(cam):
        response=adapter.requests.Response(); response.status_code=403
        raise adapter.requests.HTTPError('secret-token',response=response)
    monkeypatch.setattr(adapter.providers,'resolve',forbidden)
    response=client.get('/api/integrations/cameras/1/resolved-source')
    assert response.status_code==503 and 'secret-token' not in response.text
    client.headers.pop('Authorization')
    assert client.get('/api/integrations/cameras/1/resolved-source').status_code==401


def test_backend_capacity_and_exit_are_distinguished(monkeypatch):
    monkeypatch.setattr(adapter, 'BACKEND', 'http://backend')
    for code, text in [('STREAM_CAPACITY_REACHED', 'лимит'), ('STREAM_EXITED', 'FFmpeg')]:
        response = adapter.requests.Response()
        response.status_code = 503
        response._content = ('{"code":"' + code + '","message":"secret-token"}').encode()
        monkeypatch.setattr(adapter.requests, 'request', lambda *a, **kw: response)
        with pytest.raises(HTTPException) as error:
            adapter.call('POST', '/api/cameras/id/hls/start')
        assert text in error.value.detail and 'secret-token' not in error.value.detail


def test_provider_map_domain_is_preserved():
    page, number = adapter.providers._ufanet_section({'source_page': 'http://maps.vltele.com/mo_moskow#1596705242', 'stream_url': None})
    assert page == 'http://maps.vltele.com/mo_moskow'
    assert number == '1596705242'



def test_cancel_pending_preview_does_not_wait_for_java(service):
    from src.services.media_integration.repository import SqlCheckpoints

    client, _, running, calls = service
    base = '/api/integrations/cameras/1/stream'
    started = client.post(base + '/start')
    assert started.status_code == 200
    assert started.json()['previewRequested'] is True
    assert started.json()['sourceId'] is None
    assert started.json()['status'] == 'STARTING'
    assert SqlCheckpoints().bindings()[0]['preview_desired'] is True

    stopped = client.post(base + '/stop')
    assert stopped.status_code == 200
    assert stopped.json()['previewRequested'] is False
    assert stopped.json()['status'] == 'STOPPED'
    assert SqlCheckpoints().bindings()[0]['preview_desired'] is False
    assert client.get(base + '/status').json()['previewRequested'] is False
    assert not calls and not running



def test_preview_route_only_publishes_new_content_and_hides_manual_failure(service, monkeypatch):
    import numpy as np
    from app import checker

    client, _, _, _ = service
    color = 60

    def frame(cam, **kwargs):
        result = {"id": cam["id"], "status": "ok", "resolution": "16x12", "last_error": None}
        if color is None:
            return {**result, "status": "error", "last_error": "no frame"}
        return {**result, "_frame": np.full((12, 16, 3), color, dtype=np.uint8)}

    monkeypatch.setattr(checker, "check_camera", frame)
    first = client.post("/api/cameras/1/check").json()
    assert first["preview_changed"]
    pixels = client.get("/" + first["thumb_small"]).content

    repeated = client.post("/api/cameras/1/check").json()
    assert not repeated["preview_changed"] and repeated["thumb"] is None
    assert client.get("/api/cameras/1").json()["thumb"] is None

    color = 160
    updated = client.post("/api/cameras/1/check").json()
    assert updated["preview_changed"] and updated["thumb"] != first["thumb"]
    assert client.get("/" + updated["thumb_small"]).content != pixels

    color = None
    with db.connect() as con:
        camera = con.execute("SELECT * FROM cameras WHERE id=1").fetchone()
    assert not checker.check_and_save(camera, refresh=True, wait=True)
    assert client.get("/api/cameras/1").json()["thumb"] == updated["thumb"]

    failure = client.post("/api/cameras/1/check").json()
    assert not failure["preview_changed"] and failure["thumb"] is None
    assert failure["last_error"] == "no frame"



def test_card_map_saves_initial_point_and_replaces_it_without_editing_source(service, monkeypatch):
    client, _, _, calls = service
    endpoint = "/api/cameras/1"
    initial = client.get(endpoint).json()
    assert initial["lat"] is None and initial["lon"] is None

    first = client.patch(endpoint, json={"lat": 55.7558, "lon": 37.6176})
    assert first.status_code == 200
    assert (first.json()["lat"], first.json()["lon"]) == (55.7558, 37.6176)

    updated = client.patch(endpoint, json={"lat": 54.73515, "lon": 55.958736})
    assert updated.status_code == 200
    persisted = client.get(endpoint).json()
    assert (persisted["lat"], persisted["lon"]) == (54.73515, 55.958736)
    assert persisted["stream_url"] == initial["stream_url"]
    assert persisted["label_ids"] == initial["label_ids"]

    for invalid in ({"lat": 99, "lon": 20}, {"lat": 60}, {"lat": None, "lon": 20}):
        assert client.patch(endpoint, json=invalid).status_code == 422

    monkeypatch.setattr(access, "request_level", lambda request: access.VIEW)
    assert client.patch(endpoint, json={"lat": 0, "lon": 0}).status_code == 403
    assert client.get(endpoint).json()["lat"] == persisted["lat"]
    assert not calls
