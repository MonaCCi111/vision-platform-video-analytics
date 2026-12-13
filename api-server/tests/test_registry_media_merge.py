"""Merge regressions against an isolated PostgreSQL, with Java calls mocked."""
import os
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

URL = os.getenv('TEST_DATABASE_URL')
os.environ.setdefault('DATABASE_URL', URL or 'postgresql://unused:unused@localhost/unused')
from src.database import get_db
from src.db_models import GlobalRole
from src.dependencies import get_current_user
from src.routers.media import router, registry_router
from src.routers.analysis_modules import router as module_router
from src.services.media_integration.config import MediaSettings
from src.services.media_integration.domain import CollectionRequest, IntegrationError
from src.services.media_integration.service import accept_job, jobs_query, camera_for
from src.services.media_integration.models import MediaBinding, TrainingJob


@pytest.fixture
def context(monkeypatch):
    if not URL:
        pytest.skip('Set TEST_DATABASE_URL to an isolated PostgreSQL with both migration chains applied')
    engine = create_engine(URL)
    with engine.connect() as connection:
        transaction = connection.begin()
        session = Session(bind=connection)
        connection.execute(text("INSERT INTO camera_registry.cameras(id,name,stream_url) VALUES (10001,'Catalogue','rtsp://new-camera/live')"))
        monkeypatch.setenv('MEDIA_INTEGRATION_ENABLED', 'true')
        monkeypatch.setenv('MEDIA_ALLOWED_SOURCE_HOSTS', '')
        user = SimpleNamespace(global_role=GlobalRole.admin, permissions=[], memberships=[])
        app = FastAPI()
        app.include_router(router, prefix='/api/v1')
        app.include_router(registry_router, prefix='/api/v1')
        app.include_router(module_router, prefix='/api/v1')
        app.dependency_overrides[get_db] = lambda: session
        app.dependency_overrides[get_current_user] = lambda: user
        with TestClient(app) as client:
            yield client, session, user
        session.close()
        if transaction.is_active:
            transaction.rollback()
    engine.dispose()


def payload():
    return dict(request_id=str(uuid4()), kind='MP4', duration_seconds=5,
                interval_seconds=60, starts_at=datetime.now(timezone.utc).isoformat())


def test_registry_capture_and_idempotent_replay(context):
    client, db, user = context
    body = payload()
    first = client.post('/api/v1/registry-cameras/10001/training', json=body)
    assert first.status_code == 202, first.text
    replay = client.post('/api/v1/registry-cameras/10001/training', json=body)
    assert replay.json()['id'] == first.json()['id']
    assert len(db.scalars(jobs_query(10001, 'REGISTRY')).all()) == 1
    assert db.scalars(jobs_query(10001, 'PARKING')).all() == []
    row = db.get(MediaBinding, db.get(TrainingJob, first.json()['id']).binding_id)
    assert row.camera_id is None and row.registry_current
    assert row.inference_desired is False


def test_jobs_and_titles_are_scoped(context):
    client, db, user = context
    client.post('/api/v1/registry-cameras/10001/training', json=payload()).raise_for_status()
    page = client.get('/api/v1/registry-cameras/training-jobs').json()
    assert page['total'] == 1 and page['items'][0]['camera_title'] == 'Catalogue'
    assert client.get('/api/v1/cameras/training-jobs').json()['total'] == 0
    assert client.get('/api/v1/cameras/10001/training').status_code == 404


def test_catalogue_source_change_stops_old_plan(context):
    client, db, user = context
    old = client.post('/api/v1/registry-cameras/10001/training', json=payload()).json()
    db.execute(text("UPDATE camera_registry.cameras SET stream_url='rtsp://other/live' WHERE id=10001"))
    db.expire_all()
    job = db.get(TrainingJob, old['id'])
    assert job.desired == 'STOPPED' and job.version == 1
    assert not db.get(MediaBinding, job.binding_id).registry_current
    new = client.post('/api/v1/registry-cameras/10001/training', json=payload())
    assert new.status_code == 202, new.text
    assert new.json()['id'] != old['id']
    assert len(client.get('/api/v1/registry-cameras/10001/training').json()) == 2


def test_catalogue_deletion_retains_stopped_history(context):
    client, db, user = context
    result = client.post('/api/v1/registry-cameras/10001/training', json=payload()).json()
    db.execute(text('DELETE FROM camera_registry.cameras WHERE id=10001'))
    db.expire_all()
    assert db.get(TrainingJob, result['id']).desired == 'STOPPED'
    assert client.get('/api/v1/registry-cameras/10001/training').status_code == 404
    assert client.get('/api/v1/registry-cameras/training-jobs').json()['total'] == 1


def test_reviewer_cannot_access_training(context):
    client, db, user = context
    user.global_role = GlobalRole.reviewer
    assert client.get('/api/v1/registry-cameras/10001/training').status_code == 403
    assert client.post('/api/v1/registry-cameras/10001/training', json=payload()).status_code == 403
    assert client.get(f'/api/v1/registry-cameras/10001/training/{uuid4()}/archive').status_code == 403


def test_detector_token_cannot_enter_registry_training(context):
    client, db, user = context
    user._authenticated_via_api_token = True
    assert client.get('/api/v1/registry-cameras/10001/training').status_code == 403


def test_existing_registry_java_source_is_reused(context):
    client, db, user = context
    remote = str(uuid4())
    db.execute(text("INSERT INTO camera_registry.media_links(camera_id,kind,fingerprint,source_id) VALUES (10001,'cameras','hash',:id)"), {'id': remote})
    result = client.post('/api/v1/registry-cameras/10001/training', json=payload())
    assert result.status_code == 202, result.text
    binding = db.get(MediaBinding, db.get(TrainingJob, result.json()['id']).binding_id)
    assert binding.remote_id == remote


def test_reused_request_id_cannot_move_between_namespaces(context):
    client, db, user = context
    body = payload()
    client.post('/api/v1/registry-cameras/10001/training', json=body).raise_for_status()
    body['duration_seconds'] = 6
    assert client.post('/api/v1/registry-cameras/10001/training', json=body).status_code == 409


def test_invalid_source_has_no_partial_job(context):
    client, db, user = context
    db.execute(text("UPDATE camera_registry.cameras SET stream_url='https://camera/page' WHERE id=10001"))
    result = client.post('/api/v1/registry-cameras/10001/training', json=payload())
    assert result.status_code == 422
    assert db.scalars(jobs_query(10001, 'REGISTRY')).all() == []


def test_same_numeric_id_keeps_parking_and_catalogue_jobs_separate(context):
    client, db, user = context
    db.execute(text("INSERT INTO public.cameras(camera_id,title,source,image_width,image_height,latitude,longitude) "
                    "VALUES (10001,'Parking','rtsp://parking/live',1280,720,55,37)"))
    registry = client.post('/api/v1/registry-cameras/10001/training', json=payload())
    parking = client.post('/api/v1/cameras/10001/training', json=payload())
    assert registry.status_code == parking.status_code == 202
    assert client.get('/api/v1/registry-cameras/10001/training').json()[0]['id'] == registry.json()['id']
    assert client.get('/api/v1/cameras/10001/training').json()[0]['id'] == parking.json()['id']
    wrong_path = f"/api/v1/cameras/10001/training/{registry.json()['id']}/control"
    assert client.post(wrong_path, json={'action': 'stop', 'version': 0}).status_code == 404


def test_registry_control_and_export_use_common_pipeline(context):
    client, db, user = context
    result = client.post('/api/v1/registry-cameras/10001/training', json=payload()).json()
    path = f"/api/v1/registry-cameras/10001/training/{result['id']}"
    paused = client.post(path+'/control', json={'action': 'pause', 'version': 0})
    assert paused.status_code == 202 and paused.json()['desired'] == 'PAUSED'
    assert client.post(path+'/control', json={'action': 'resume', 'version': 0}).status_code == 409
    job = db.get(TrainingJob, result['id'])
    job.collection_id = str(uuid4())
    db.flush()
    key = {'request_id': str(uuid4())}
    export = client.post(path+'/export', json=key)
    assert export.status_code == 202 and export.json()['export_status'] == 'PENDING'
    assert client.post(path+'/export', json=key).status_code == 202
    assert client.get(path+'/archive').status_code == 409


def test_completed_registry_archive_streams_through_authenticated_api(context, monkeypatch):
    import io
    from parktrack_media.transport import UrllibTransport
    client, db, user = context
    result = client.post('/api/v1/registry-cameras/10001/training', json=payload()).json()
    job = db.get(TrainingJob, result['id'])
    job.export_id = str(uuid4())
    job.export_status = 'SUCCEEDED'
    db.flush()
    class Archive(io.BytesIO):
        status = 200
    monkeypatch.setattr(UrllibTransport, 'request', lambda *args: Archive(b'PK\x03\x04archive'))
    response = client.get(f"/api/v1/registry-cameras/10001/training/{result['id']}/archive")
    assert response.status_code == 200
    assert response.headers['content-type'] == 'application/zip'
    assert response.content == b'PK\x03\x04archive'
    assert 'attachment;' in response.headers['content-disposition']
