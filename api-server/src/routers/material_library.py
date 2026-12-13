"""Admin-only access to saved training bytes. Live analysis is deliberately separate."""
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID
import json
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session
from ..services.audit_log import begin_audit, record_material_action
from ..database import get_db
from ..db_models import User
from ..dependencies import get_current_user
from ..services.training_access import TrainingAccessPolicy, TrainingAction
from ..services import material_library as service
from .media import settings
from fastapi.responses import StreamingResponse
from starlette.background import BackgroundTask

router=APIRouter(prefix='/training-materials',tags=['Training material library'])


def administrator(user: Annotated[User, Depends(get_current_user)]):
    return TrainingAccessPolicy.require(user,TrainingAction.VIEW)


@router.get('')
def materials(user: Annotated[User,Depends(administrator)],db: Annotated[Session,Depends(get_db)],
              camera_id: int | None=None,collection_id: UUID | None=None,kind: Literal['JPEG','MP4'] | None=None,
              name: str | None=Query(None,max_length=200),from_time: datetime | None=None,to_time: datetime | None=None,
              state: Literal['READY','MISSING','DELETING','DELETED']='READY',limit: int=Query(50,ge=1,le=100),offset: int=Query(0,ge=0)):
    client=settings().client()
    owners=service.sources(db,camera_id)
    db.rollback()
    if not owners:
        return {'items':[],'total':0,'limit':limit,'offset':offset}
    page=service.client_call(client.materials,camera_ids=list(owners),collection_id=str(collection_id) if collection_id else None,
                             media_type=kind,name=name,from_time=from_time.isoformat() if from_time else None,
                             to_time=to_time.isoformat() if to_time else None,state=state,limit=limit,offset=offset)
    for item in page['items']:
        owner=owners[str(item['camera_id'])]
        item['source_id']=item['camera_id']
        item['camera_id']=owner['origin_camera_id']
        item['camera_scope']=owner['origin_scope']
        item['camera_title']=owner['camera_title']
        item['kind']='MP4' if item['duration_seconds'] else 'JPEG'
    return page


@router.get('/cameras')
def cameras(user: Annotated[User,Depends(administrator)],db: Annotated[Session,Depends(get_db)]):
    settings()
    rows=service.sources(db,bounded=False)
    unique={(r['origin_scope'],r['origin_camera_id']):r for r in rows.values()}
    return [{'id':r['origin_camera_id'],'scope':r['origin_scope'],'title':r['camera_title']} for r in unique.values()]


@router.get('/exports')
def exports(user: Annotated[User,Depends(administrator)],db: Annotated[Session,Depends(get_db)]):
    client=settings().client()
    rows=[dict(row) for row in db.execute(text('SELECT * FROM camera_material_exports ORDER BY created_at DESC,id LIMIT 20')).mappings()]
    db.rollback()
    def status(row):
        if not row['remote_id']: return {'id':str(row['id']),'status':'PENDING','createdAt':row['created_at']}
        try:
            result=service.client_call(client.export_status,str(row['remote_id']))
            return {'id':str(row['id']),**{k:v for k,v in result.items() if k!='id'}}
        except HTTPException: return {'id':str(row['id']),'status':'UNKNOWN','createdAt':row['created_at']}
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=4) as executor:
        return list(executor.map(status,rows))


class Rename(BaseModel):
    display_name: str=Field(min_length=1,max_length=200)
    version: int=Field(ge=0)


@router.patch('/{identifier}',status_code=204)
def rename(identifier: UUID,body: Rename,user: Annotated[User,Depends(administrator)],db: Annotated[Session,Depends(get_db)]):
    TrainingAccessPolicy.require(user,TrainingAction.RENAME)
    client=settings().client()
    metadata, _ = service.owned_material(db,client,identifier)
    result = service.client_call(client.rename_material,str(identifier),body.display_name,body.version)
    new_name = result.get("display_name", body.display_name.strip()) if isinstance(result, dict) else body.display_name.strip()
    if "display_name" in metadata and metadata["display_name"] != new_name:
        record_material_action(db, user, str(identifier), "update", "Изменено название материала",
                               version=body.version, redacted_name=True)
        db.commit()


@router.delete('/{identifier}',status_code=202)
def delete(identifier: UUID,user: Annotated[User,Depends(administrator)],db: Annotated[Session,Depends(get_db)],version: int=Query(ge=0)):
    TrainingAccessPolicy.require(user,TrainingAction.DELETE)
    client=settings().client(); service.owned_material(db,client,identifier)
    service.client_call(client.delete_material,str(identifier),version)
    record_material_action(db, user, str(identifier), "accepted", "Сервис принял запрос на удаление материала", version=version)
    db.commit()
    return {'state':'DELETING'}


def stream_file(config,path,filename,content_type):
    from parktrack_media.transport import UrllibTransport
    from urllib.parse import quote
    try:
        upstream=UrllibTransport().request('GET',config.control_url+path,
                  {'Authorization':'Bearer '+config.token} if config.token else {},None,30)
    except Exception:
        raise HTTPException(503,detail={'error_description':'MATERIAL_UNAVAILABLE'}) from None
    if upstream.status!=200:
        status=upstream.status; upstream.close()
        raise HTTPException(404 if status==404 else 503,detail={'error_description':'MATERIAL_UNAVAILABLE'})
    def chunks():
        try:
            while chunk:=upstream.read(65536): yield chunk
        finally: upstream.close()
    return StreamingResponse(chunks(),media_type=content_type,background=BackgroundTask(upstream.close),headers={
        'Content-Disposition': "attachment; filename*=UTF-8''"+quote(filename,safe=''),
        'Cache-Control':'private, no-store','X-Content-Type-Options':'nosniff'})


@router.get('/{identifier}/content')
def content(identifier: UUID,user: Annotated[User,Depends(administrator)],db: Annotated[Session,Depends(get_db)]):
    TrainingAccessPolicy.require(user,TrainingAction.DOWNLOAD)
    config=settings(); client=config.client(); item,_=service.owned_material(db,client,identifier)
    if item['state']!='READY': raise HTTPException(404,detail={'error_description':'MATERIAL_NOT_READY'})
    extension='.mp4' if item['duration_seconds'] else '.jpg'
    return stream_file(config,f'/api/artifacts/{identifier}/content',str(identifier)+extension,
                       'video/mp4' if extension=='.mp4' else 'image/jpeg')


class Selection(BaseModel):
    camera_id: int | None=Field(default=None,gt=0)
    request_id: UUID
    artifact_ids: list[UUID]=Field(min_length=1,max_length=1000)


def export_record(db,identifier):
    row=db.execute(text('SELECT * FROM camera_material_exports WHERE id=:id'),{'id':identifier}).mappings().first()
    if row is None: raise HTTPException(404,detail={'error_description':'EXPORT_NOT_FOUND'})
    return dict(row)


def provision_export(db,client,row):
    # Local acceptance is committed before network I/O. Java freezes names/membership atomically.
    db.commit()
    remote=service.client_call(client.create_export,idempotency_key='pt.library.'+str(row['id']),
                                artifact_ids=row['artifact_ids'],camera_ids=row['camera_ids'])
    db.execute(text('UPDATE camera_material_exports SET remote_id=:remote WHERE id=:id'),{'id':row['id'],'remote':remote['id']})
    db.commit()
    return remote


@router.post('/exports',status_code=202)
def create_export(body: Selection,user: Annotated[User,Depends(administrator)],db: Annotated[Session,Depends(get_db)]):
    TrainingAccessPolicy.require(user,TrainingAction.EXPORT)
    client=settings().client()
    selected=sorted(set(map(str,body.artifact_ids))); ids=list(service.sources(db,body.camera_id))
    begin_audit(db, user, "material_export")
    db.execute(text("INSERT INTO camera_material_exports(id,artifact_ids,camera_ids) VALUES (:id,CAST(:items AS jsonb),CAST(:cameras AS jsonb)) ON CONFLICT(id) DO NOTHING"),
               {'id':body.request_id,'items':json.dumps(selected),'cameras':json.dumps(ids)})
    row=export_record(db,body.request_id)
    if row['artifact_ids']!=selected: raise HTTPException(409,detail={'error_description':'IDEMPOTENCY_CONFLICT'})
    if row['remote_id']:
        remote_id=str(row['remote_id']); db.rollback(); result=service.client_call(client.export_status,remote_id)
    else: result=provision_export(db,client,row)
    return {'id':str(body.request_id),**{k:v for k,v in result.items() if k!='id'}}


@router.get('/exports/{identifier}')
def export_status(identifier: UUID,user: Annotated[User,Depends(administrator)],db: Annotated[Session,Depends(get_db)]):
    client=settings().client(); row=export_record(db,identifier)
    if row['remote_id']:
        remote_id=str(row['remote_id']); db.rollback(); result=service.client_call(client.export_status,remote_id)
    else: result=provision_export(db,client,row)
    return {'id':str(identifier),**{k:v for k,v in result.items() if k!='id'}}


@router.get('/exports/{identifier}/content')
def export_content(identifier: UUID,user: Annotated[User,Depends(administrator)],db: Annotated[Session,Depends(get_db)]):
    TrainingAccessPolicy.require(user,TrainingAction.DOWNLOAD)
    config=settings(); row=export_record(db,identifier); remote_id=row['remote_id']; db.rollback()
    if not remote_id: raise HTTPException(409,detail={'error_description':'EXPORT_NOT_READY'})
    return stream_file(config,f'/api/exports/{UUID(str(remote_id))}/content',f'training-{identifier}.zip','application/zip')


@router.delete('/exports/{identifier}',status_code=202)
def delete_export(identifier: UUID,user: Annotated[User,Depends(administrator)],db: Annotated[Session,Depends(get_db)]):
    TrainingAccessPolicy.require(user,TrainingAction.DELETE)
    client=settings().client(); row=export_record(db,identifier); db.rollback()
    if row['remote_id']:
        service.client_call(client.delete_export,str(row['remote_id']))
        record_material_action(db, user, str(identifier), "accepted", "Сервис принял запрос на удаление экспорта",
                               entity_type="material_export")
        db.commit()
    return {'state':'DELETING'}
