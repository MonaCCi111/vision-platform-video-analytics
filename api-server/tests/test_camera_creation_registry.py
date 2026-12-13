"""Creation/replay contracts on the isolated shared PostgreSQL schema."""
import os
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb
from sqlalchemy import text
from src.db_models import Camera
from src.routers.cameras import router
from src.services.media_integration.service import binding_for
from test_registry_media_merge import context
from test_analysis_modules import module_context


def body():
    return {'request_id':str(uuid4()),'title':'Created through parking','address':'Test street',
            'source':'rtsp://fixture/live','image_width':1280,'image_height':720,'latitude':55,'longitude':37}


def test_parking_creation_atomically_registers_one_catalogue_identity_and_replays(module_context):
    client,db,user=module_context; client.app.include_router(router,prefix='/api/v1')
    payload=body()
    created=client.post('/api/v1/cameras/new',json=payload)
    assert created.status_code==201,created.text
    parking_id=created.json()['camera_id']
    registry_id=db.execute(text("SELECT registry_camera_id FROM camera_analysis_modules WHERE parking_camera_id=:id"),{'id':parking_id}).scalar_one()
    binding=binding_for(db,parking_id)
    assert binding.origin_scope=='REGISTRY' and binding.origin_camera_id==registry_id
    assert db.execute(text("SELECT count(*) FROM camera_media_bindings WHERE origin_scope='PARKING' AND camera_id=:id"),{'id':parking_id}).scalar()==0
    assert db.execute(text('SELECT stream_url FROM camera_registry.cameras WHERE id=:id'),{'id':registry_id}).scalar()==payload['source']
    replay=client.post('/api/v1/cameras/new',json=payload)
    assert replay.status_code==201 and replay.json()['camera_id']==parking_id
    changed={**payload,'source':'rtsp://another/live'}
    assert client.post('/api/v1/cameras/new',json=changed).status_code==409


def test_deleted_parking_profile_cannot_be_resurrected_by_delayed_replay(module_context):
    client,db,user=module_context; client.app.include_router(router,prefix='/api/v1')
    payload=body(); created=client.post('/api/v1/cameras/new',json=payload)
    assert created.status_code==201,created.text
    identifier=created.json()['camera_id']
    assert client.delete(f'/api/v1/cameras/{identifier}').status_code==204
    replay=client.post('/api/v1/cameras/new',json=payload)
    assert replay.status_code==409 and 'CAMERA_ALREADY_REMOVED' in replay.text


def test_concurrent_catalogue_creation_has_one_result_and_tombstone(context):
    url=os.environ['TEST_DATABASE_URL']; request_id=uuid4()
    data={'name':'Concurrent '+str(request_id),'stream_url':'rtsp://concurrent/live'}
    barrier=Barrier(2)
    def create():
        with psycopg.connect(url,connect_timeout=5) as con:
            barrier.wait(timeout=5)
            return con.execute('SELECT camera_registry.create_camera(%s,%s)',(Jsonb(data),request_id)).fetchone()[0]
    identifier=None
    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            identifiers=list(executor.map(lambda _:create(),range(2)))
        assert len(set(identifiers))==1
        identifier=identifiers[0]
        with psycopg.connect(url) as con:
            assert con.execute('SELECT count(*) FROM camera_registry.creation_requests WHERE request_id=%s',(request_id,)).fetchone()[0]==1
            con.execute('DELETE FROM camera_registry.cameras WHERE id=%s',(identifier,))
        with psycopg.connect(url) as con:
            try:
                con.execute('SELECT camera_registry.create_camera(%s,%s)',(Jsonb(data),request_id))
            except psycopg.errors.InvalidParameterValue as error:
                assert error.diag.message_primary=='CAMERA_ALREADY_REMOVED'
            else:
                raise AssertionError('A delayed replay resurrected the deleted catalogue camera')
    finally:
        with psycopg.connect(url) as con:
            con.execute('DELETE FROM camera_registry.creation_requests WHERE request_id=%s',(request_id,))
            if identifier is not None: con.execute('DELETE FROM camera_registry.cameras WHERE id=%s',(identifier,))
