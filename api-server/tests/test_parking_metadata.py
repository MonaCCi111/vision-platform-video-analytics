from datetime import datetime, timezone
from pathlib import Path
import os
import sqlite3
from types import SimpleNamespace
from unittest.mock import MagicMock

os.environ.setdefault('DATABASE_URL', 'sqlite://')
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError
from src.schemas.cameras import CreateCameraRequest, UpdateCameraRequest
from src.schemas.zones import CreateZoneRequest, UpdateZoneRequest
from src.db_models import Camera, ParkingZone, ZoneType, GlobalRole
from src.routers import cameras, zones
from src.database import get_db

PAYLOAD = dict(title='Camera', source='/media/example.mp4', image_width=1920,
               image_height=1080, latitude=55, longitude=37)

@pytest.mark.parametrize('address', ['', '   ', None])
def test_empty_address_rejected_for_create_and_edit(address):
    with pytest.raises(ValidationError):
        CreateCameraRequest(**PAYLOAD, address=address)
    with pytest.raises(ValidationError):
        UpdateCameraRequest(address=address)


def test_address_required_trimmed_and_bounded():
    with pytest.raises(ValidationError):
        CreateCameraRequest(**PAYLOAD)
    assert CreateCameraRequest(**PAYLOAD, address='  Москва, ул. Тестовая, 10  ').address == 'Москва, ул. Тестовая, 10'
    assert UpdateCameraRequest(title='Changed').model_dump(exclude_unset=True) == {'title':'Changed'}
    with pytest.raises(ValidationError):
        UpdateCameraRequest(address='a' * 501)
    assert CreateZoneRequest(title='Zone A').title == 'Zone A'
    assert UpdateZoneRequest(title='').title == ''


def test_migration_preserves_old_records_and_reverses():
    root=Path(__file__).resolve().parents[1] / 'migrations'
    up=(root/'000019_camera_address_zone_title.up.sql').read_text()
    assert up == (root/'up/000019_camera_address_zone_title.up.sql').read_text()
    conn=sqlite3.connect(':memory:')
    conn.executescript('CREATE TABLE cameras (camera_id INT); CREATE TABLE parking_zones (parking_zone_id INT); INSERT INTO cameras VALUES (7); INSERT INTO parking_zones VALUES (101);')
    conn.executescript(up)
    assert conn.execute('SELECT camera_id,address FROM cameras').fetchall()==[(7,None)]
    assert conn.execute('SELECT parking_zone_id,title FROM parking_zones').fetchall()==[(101,None)]
    conn.executescript((root/'000019_camera_address_zone_title.down.sql').read_text())
    assert conn.execute('SELECT * FROM cameras').fetchall()==[(7,)]


def camera_record():
    now=datetime.now(timezone.utc)
    return Camera(camera_id=7, **PAYLOAD, address='Москва, ул. Тестовая, 10',
                  is_active=True, created_at=now, updated_at=now)


def test_safe_zone_metadata_has_no_stream_credentials():
    now=datetime.now(timezone.utc)
    camera=camera_record()
    camera.source='rtsp://secret:password@private-stream'
    zone=ParkingZone(parking_zone_id=101,camera_id=7,camera=camera,title='Zone A',
                     zone_type=ZoneType.standard,capacity=10,occupied=6,pay=0,
                     is_active=True,geometry={},image_polygon=[],created_at=now,updated_at=now)
    db=MagicMock()
    db.execute.return_value.scalar_one_or_none.return_value=4
    data=zones._serialize(zone,db).model_dump()
    assert data['title']=='Zone A'
    assert data['camera_info']['address']==camera.address
    assert data['free_count']==4
    assert 'source' not in data['camera_info']
    assert 'secret' not in str(data)


def test_camera_api_validation_edit_and_read_address():
    app=FastAPI(); app.include_router(cameras.router)
    db=MagicMock(); camera=camera_record()
    db.query.return_value.filter.return_value.one_or_none.return_value=camera
    app.dependency_overrides[get_db]=lambda: db
    # Mock the authenticated administrator for endpoint contract tests only.
    for route in app.routes:
        if not hasattr(route, 'dependant'): continue
        for dep in route.dependant.dependencies:
            if dep.name=='current_user':
                app.dependency_overrides[dep.call]=lambda: SimpleNamespace(global_role=GlobalRole.admin,user_id=1)
    client=TestClient(app)
    assert client.post('/cameras/new',json=PAYLOAD).status_code==422
    assert client.post('/cameras/new',json={**PAYLOAD,'address':'  '}).status_code==422
    response=client.put('/cameras/7',json={'address':'  Новый адрес  '})
    assert response.status_code==200
    assert response.json()['address']=='Новый адрес'
    assert camera.address=='Новый адрес'
    assert client.get('/cameras/7').json()['address']=='Новый адрес'
    # Simulate database-generated fields on flush, before DataSource is constructed.
    def flush_camera():
        for call in db.add.call_args_list:
            saved = call.args[0]
            if isinstance(saved, Camera) and saved.camera_id is None:
                saved.camera_id = 8
                saved.created_at = saved.updated_at = datetime.now(timezone.utc)
    db.flush.side_effect = flush_camera
    # New camera keeps its typed address all the way to persistence.
    db.query.return_value.filter.return_value.one_or_none.return_value=None
    response=client.post('/cameras/new',json={**PAYLOAD,'address':'Адрес новой камеры'})
    assert response.status_code==201
    saved=db.add.call_args_list[0].args[0]
    assert isinstance(saved,Camera)
    assert saved.address=='Адрес новой камеры'
