"""Authorized catalogue scope + Java library adapter. No duplicate file metadata in ParkTrack."""
from uuid import UUID
from fastapi import HTTPException
from sqlalchemy import text


def client_call(method, *args, **kwargs):
    try:
        return method(*args, **kwargs)
    except Exception as error:
        code=getattr(error,"code",None)
        status=getattr(error,"status",None)
        # Only forward fixed public domain codes, never network errors or provider addresses.
        codes={"MATERIAL_VERSION_CONFLICT","MATERIAL_VERSION_OR_STATE_CONFLICT","EXPORT_SELECTION_CHANGED",
               "ARTIFACT_NOT_FOUND","EXPORT_EMPTY","INVALID_DISPLAY_NAME","EXPORT_QUOTA_REACHED"}
        raise HTTPException(status if status in (400,404,409,422,429) else 503,
                            detail={"error_description": code if code in codes else "MEDIA_LIBRARY_UNAVAILABLE"}) from None


def sources(db, camera_id=None, remote_id=None, *, bounded=True):
    rows=db.execute(text("""SELECT b.remote_id,b.origin_scope,b.origin_camera_id,
        COALESCE(r.name,c.title,'Камера #' || b.origin_camera_id::text) AS camera_title
        FROM camera_media_bindings b
        LEFT JOIN camera_registry.cameras r ON b.origin_scope='REGISTRY' AND r.id=b.origin_camera_id
        LEFT JOIN cameras c ON b.origin_scope='PARKING' AND c.camera_id=b.origin_camera_id
        WHERE b.remote_id IS NOT NULL AND (CAST(:remote AS text) IS NULL OR b.remote_id=:remote) AND (CAST(:id AS integer) IS NULL OR (b.origin_scope='REGISTRY' AND b.origin_camera_id=:id))
        ORDER BY b.created_at,b.id"""),{"id":camera_id,"remote":remote_id}).mappings().all()
    result={str(UUID(row['remote_id'])):dict(row) for row in rows}
    if bounded and len(result)>1000:
        raise HTTPException(422,detail={"error_description":"Select a camera to narrow the material library"})
    return result


def owned_material(db,client,identifier):
    db.rollback()
    metadata=client_call(client.material, str(identifier))
    owners=sources(db,remote_id=str(metadata["camera_id"]))
    db.rollback()
    owner=owners.get(str(metadata['camera_id']))
    if owner is None:
        raise HTTPException(404,detail={"error_description":"MATERIAL_NOT_FOUND"})
    return metadata,owner
