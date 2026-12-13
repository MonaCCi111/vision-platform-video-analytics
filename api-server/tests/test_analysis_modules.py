import io
from datetime import datetime, timezone
from uuid import uuid4
from unittest.mock import Mock

import pytest
from sqlalchemy import text
from src.db_models import GlobalRole, Camera
from src.services.media_integration.config import MediaSettings
from src.services.media_integration.domain import IntegrationError
from src.services.media_integration.models import MediaBinding, TrainingJob
from src.services.media_integration.service import binding_for, resolve_source, on_changed, on_deleted
from src.services.media_integration.reconcile import Reconciler
from test_registry_media_merge import context, payload


@pytest.fixture
def module_context(context):
    client, db, user = context
    user.user_id = db.execute(text("INSERT INTO users(full_name,email,hashed_password) VALUES ('Admin','module-test@example.com','unused') RETURNING user_id")).scalar()
    return client, db, user


def parking_body():
    return {'parking': {'title': 'Parking from registry', 'address': 'Test street',
                        'image_width': 1280, 'image_height': 720, 'latitude': 55, 'longitude': 37}}


def attach_parking(client):
    response = client.put('/api/v1/registry-cameras/10001/modules/parking', json=parking_body())
    assert response.status_code == 200, response.text
    return response.json()


def test_parking_link_is_idempotent_and_preserves_registry_identity(module_context):
    client, db, user = module_context
    link = attach_parking(client)
    repeated = attach_parking(client)
    assert repeated['id'] == link['id']
    assert repeated['parking_camera_id'] == link['parking_camera_id']
    camera = db.get(Camera, link['parking_camera_id'])
    assert camera.source == 'rtsp://new-camera/live' and camera.image_width == 1280
    assert db.execute(text("SELECT count(*) FROM data_sources WHERE entity_id=:id AND entity_type='camera'"), {'id': camera.camera_id}).scalar() == 1
    binding = binding_for(db, 10001, 'REGISTRY')
    assert binding_for(db, camera.camera_id).id == binding.id
    assert binding.managed and binding.inference_desired
    assert db.execute(text("SELECT count(*) FROM camera_media_bindings WHERE camera_id=:id"), {'id': camera.camera_id}).scalar() == 0


def test_missing_parking_fields_are_rejected_without_partial_camera(module_context):
    client, db, user = module_context
    assert client.put('/api/v1/registry-cameras/10001/modules/parking', json={}).status_code == 422
    assert db.execute(text('SELECT count(*) FROM camera_analysis_modules')).scalar() == 0


def test_one_camera_can_feed_two_modules_and_detach_independently(module_context):
    client, db, user = module_context
    link = attach_parking(client)
    assert client.post('/api/v1/analysis-modules', json={'code': 'research', 'name': 'Research'}).status_code == 201
    assert client.put('/api/v1/registry-cameras/10001/modules/research', json={}).status_code == 200
    assert len(client.get('/api/v1/registry-cameras/10001/modules').json()) == 2
    assert client.delete('/api/v1/registry-cameras/10001/modules/parking').status_code == 204
    db.expire_all()
    assert not db.get(Camera, link['parking_camera_id']).is_active
    assert binding_for(db, 10001, 'REGISTRY').inference_desired
    assert client.delete('/api/v1/registry-cameras/10001/modules/research').status_code == 204
    assert not binding_for(db, 10001, 'REGISTRY').inference_desired


def test_training_entry_points_share_jobs(module_context):
    client, db, user = module_context
    link = attach_parking(client)
    body = payload()
    registry = client.post('/api/v1/registry-cameras/10001/training', json=body)
    parking = client.post(f"/api/v1/cameras/{link['parking_camera_id']}/training", json=body)
    assert registry.status_code == parking.status_code == 202
    assert registry.json()['id'] == parking.json()['id']
    assert len(client.get(f"/api/v1/cameras/{link['parking_camera_id']}/training").json()) == 1


def test_source_change_disables_modules_and_requires_explicit_relink(module_context):
    client, db, user = module_context
    link = attach_parking(client)
    task = client.post('/api/v1/registry-cameras/10001/training', json=payload()).json()
    db.execute(text("UPDATE camera_registry.cameras SET stream_url='rtsp://replacement/live' WHERE id=10001"))
    db.expire_all()
    assert not db.get(Camera, link['parking_camera_id']).is_active
    assert client.get('/api/v1/registry-cameras/10001/modules').json()[0]['state'] == 'SOURCE_CHANGED'
    assert db.get(TrainingJob, task['id']).desired == 'STOPPED'
    assert client.delete('/api/v1/registry-cameras/10001/modules/parking').status_code == 204
    camera = db.get(Camera, link['parking_camera_id'])
    on_changed(db, camera, {'is_active': False}, MediaSettings.from_env())
    with pytest.raises(IntegrationError, match='REATTACH_CAMERA_FROM_REGISTRY'):
        on_changed(db, camera, {'is_active': True}, MediaSettings.from_env())
    updated = attach_parking(client)
    assert updated['parking_camera_id'] == link['parking_camera_id']
    assert db.get(Camera, link['parking_camera_id']).source == 'rtsp://replacement/live'


def test_catalogue_delete_keeps_parking_history_and_disables_inference(module_context):
    client, db, user = module_context
    link = attach_parking(client)
    db.execute(text('DELETE FROM camera_registry.cameras WHERE id=10001'))
    db.expire_all()
    assert not db.get(Camera, link['parking_camera_id']).is_active
    row = db.execute(text('SELECT * FROM camera_analysis_modules WHERE id=:id'), {'id': link['id']}).mappings().one()
    assert row['registry_camera_id'] is None and row['state'] == 'CAMERA_DELETED'


def test_parking_only_edits_and_deletion_do_not_remove_other_consumers(module_context):
    client, db, user = module_context
    link = attach_parking(client)
    camera = db.get(Camera, link['parking_camera_id'])
    with pytest.raises(Exception, match='EDIT_SOURCE_IN_CAMERA_REGISTRY'):
        on_changed(db, camera, {'source': 'rtsp://private/new'}, MediaSettings.from_env())
    on_deleted(db, camera, MediaSettings.from_env())
    assert camera_for_registry_exists(db)
    assert binding_for(db, 10001, 'REGISTRY') is not None


def camera_for_registry_exists(db):
    return db.execute(text('SELECT count(*) FROM camera_registry.cameras WHERE id=10001')).scalar() == 1


def test_material_references_are_stable_and_do_not_expose_source(module_context):
    client, db, user = module_context
    attach_parking(client)
    result = client.get('/api/v1/registry-cameras/10001/materials')
    assert result.status_code == 200
    assert result.json()['stream']['url'].endswith('/materials/stream/index.m3u8')
    assert 'rtsp://' not in result.text
    assert 'new-camera' not in result.text
    assert client.get('/api/v1/registry-cameras/10001/materials/stream/private.mp4').status_code == 404


def test_module_service_access_requires_enabled_link_and_header(module_context):
    client, db, user = module_context
    attach_parking(client)
    user._authenticated_via_api_token = True
    assert client.get('/api/v1/registry-cameras/10001/materials').status_code == 403
    headers = {'X-Analysis-Module': 'parking'}
    assert client.get('/api/v1/registry-cameras/10001/materials', headers=headers).status_code == 200
    assert client.get('/api/v1/registry-cameras/10001/modules').status_code == 403
    user._authenticated_via_api_token = False
    client.delete('/api/v1/registry-cameras/10001/modules/parking').raise_for_status()
    user._authenticated_via_api_token = True
    assert client.get('/api/v1/registry-cameras/10001/materials', headers=headers).status_code == 403


def test_reviewer_cannot_attach_or_download_training_materials(module_context):
    client, db, user = module_context
    attach_parking(client)
    user.global_role = GlobalRole.reviewer
    assert client.get('/api/v1/registry-cameras/10001/modules').status_code == 200
    assert client.put('/api/v1/registry-cameras/10001/modules/parking', json=parking_body()).status_code == 403
    assert client.get(f'/api/v1/registry-cameras/10001/materials/archives/{uuid4()}').status_code == 403


def test_worker_and_parking_resolver_use_ready_registry_hls(module_context):
    client, db, user = module_context
    link = attach_parking(client)
    binding = binding_for(db, 10001, 'REGISTRY')
    binding.remote_id = str(uuid4())
    binding.observed = 'RUNNING'
    binding.checked_at = datetime.now(timezone.utc)
    db.flush()
    camera = db.get(Camera, link['parking_camera_id'])
    assert resolve_source(db, camera, MediaSettings.from_env(), datetime.now(timezone.utc)).endswith(f'/{binding.remote_id}/index.m3u8')
    sdk, store = Mock(), Mock()
    sdk.bind_hls.return_value = {'observed': 'RUNNING', 'ready': True}
    row = {column.key: getattr(binding, column.key) for column in binding.__table__.columns}
    assert Reconciler(sdk, store, lambda: datetime.now(timezone.utc)).binding(row) == binding.remote_id
    sdk.bind_hls.assert_called_once()


def test_parking_training_filter_includes_shared_registry_plan(module_context):
    from src.services.media_integration.service import filter_cameras
    client, db, user = module_context
    link = attach_parking(client)
    result = client.post('/api/v1/registry-cameras/10001/training', json=payload()).json()
    job = db.get(TrainingJob, result['id'])
    job.observed = 'ACTIVE'
    job.checked_at = datetime.now(timezone.utc)
    db.flush()
    selected = filter_cameras(db.query(Camera), 'MP4', MediaSettings.from_env(), datetime.now(timezone.utc)).all()
    assert [camera.camera_id for camera in selected] == [link['parking_camera_id']]


@pytest.mark.parametrize('suffix,upstream,body,content_type', [
    ('snapshot.jpg', '/api/cameras/', b'\xff\xd8jpeg', 'image/jpeg'),
    ('stream/index.m3u8', '/streams/cameras/', b'#EXTM3U\nsegment_1.ts\n', 'application/vnd.apple.mpegurl'),
])
def test_module_material_urls_return_content_with_server_auth(module_context, monkeypatch, suffix, upstream, body, content_type):
    from parktrack_media.transport import UrllibTransport
    client, db, user = module_context
    attach_parking(client)
    binding = binding_for(db, 10001, 'REGISTRY')
    binding.remote_id = str(uuid4())
    db.flush()
    calls = []
    class Material(io.BytesIO):
        status = 200
    def request(*args):
        calls.append(args)
        return Material(body)
    monkeypatch.setattr(UrllibTransport, 'request', request)
    response = client.get('/api/v1/registry-cameras/10001/materials/'+suffix)
    assert response.status_code == 200 and response.content == body
    assert response.headers['content-type'].startswith(content_type)
    assert upstream in calls[0][2]


def test_module_service_cannot_discover_or_download_training_export(module_context):
    client, db, user = module_context
    attach_parking(client)
    job_id = client.post('/api/v1/registry-cameras/10001/training', json=payload()).json()['id']
    job = db.get(TrainingJob, job_id)
    job.export_id = str(uuid4()); job.export_status = 'SUCCEEDED'; db.flush()
    user._authenticated_via_api_token = True
    headers = {'X-Analysis-Module': 'parking'}
    descriptor = client.get('/api/v1/registry-cameras/10001/materials', headers=headers).json()
    assert descriptor['archives'] == []
    assert client.get(f'/api/v1/registry-cameras/10001/materials/archives/{job_id}',headers=headers).status_code == 403


def test_registry_management_permission_does_not_grant_parking_administration(module_context):
    from types import SimpleNamespace
    client, db, user = module_context
    user.global_role = GlobalRole.user
    user.permissions = [SimpleNamespace(permission='admin.camera_registry.view'),
                        SimpleNamespace(permission='admin.camera_registry.manage')]
    assert client.put('/api/v1/registry-cameras/10001/modules/parking', json=parking_body()).status_code == 403
