"""Camera/module links and parking configuration. All operations use caller-owned transactions."""
from uuid import uuid4
from sqlalchemy import text, select
from ..db_models import Camera, DataSource
from .media_integration.domain import IntegrationError, source_type
from .media_integration.service import camera_for, binding_for, new_binding


def linked_registry(db, parking_id):
    return db.execute(text("SELECT registry_camera_id FROM camera_analysis_modules WHERE parking_camera_id=:id"),
                      {"id": parking_id}).scalar()


def refresh_consumer(db, registry_id, settings):
    binding = binding_for(db, registry_id, "REGISTRY")
    active = bool(db.execute(text("SELECT 1 FROM camera_analysis_modules WHERE registry_camera_id=:id AND enabled LIMIT 1"),
                             {"id": registry_id}).scalar())
    if binding is None and active:
        camera = camera_for(db, registry_id, "REGISTRY", lock=True)
        if camera is not None:
            binding = new_binding(db, camera, settings, managed=True, scope="REGISTRY")
    if binding:
        binding.managed = True
        binding.inference_desired = active


def attach(db, registry_id, module_code, body, user, settings):
    camera = camera_for(db, registry_id, "REGISTRY", lock=True)
    if camera is None:
        raise IntegrationError("CAMERA_NOT_FOUND")
    if not db.execute(text("SELECT 1 FROM analysis_modules WHERE code=:code"), {"code": module_code}).scalar():
        raise IntegrationError("MODULE_NOT_FOUND")
    source_type(camera.source)
    link = db.execute(text("SELECT * FROM camera_analysis_modules WHERE origin_registry_id=:id AND module_code=:code FOR UPDATE"),
                      {"id": registry_id, "code": module_code}).mappings().first()
    if link and link["enabled"] and link["state"] == "ACTIVE":
        return dict(link)
    parking_id = link["parking_camera_id"] if link else None
    if module_code == "parking":
        config = body.parking
        if config is None:
            raise IntegrationError("PARKING_SETTINGS_REQUIRED")
        parking = db.get(Camera, parking_id) if parking_id else None
        preserve_calibration = bool(parking and parking.source == camera.source and
                                    parking.image_width == config.image_width and parking.image_height == config.image_height)
        if parking is None:
            parking = Camera(created_by_user_id=user.user_id)
            db.add(parking)
        for field in ("title", "address", "image_width", "image_height", "latitude", "longitude", "calib"):
            if field == "calib" and config.calib is None and preserve_calibration:
                continue
            setattr(parking, field, getattr(config, field))
        parking.source = camera.source
        parking.is_active = True
        db.flush()
        parking_id = parking.camera_id
        existing_source = db.scalar(select(DataSource).where(DataSource.entity_type == "camera", DataSource.entity_id == parking_id))
        if existing_source is None:
            db.add(DataSource(created_by_user_id=user.user_id, source_type="camera_stream", entity_type="camera",
                              entity_id=parking_id, title=parking.title, status="active", is_active=True))
    identifier = link["id"] if link else str(uuid4())
    db.execute(text("""INSERT INTO camera_analysis_modules(id,registry_camera_id,origin_registry_id,module_code,parking_camera_id)
        VALUES (:key,:id,:id,:code,:parking) ON CONFLICT(origin_registry_id,module_code) DO UPDATE
        SET registry_camera_id=EXCLUDED.registry_camera_id, parking_camera_id=EXCLUDED.parking_camera_id,
            enabled=true,state='ACTIVE'"""), {"key": identifier,"id": registry_id,"code": module_code,"parking": parking_id})
    refresh_consumer(db, registry_id, settings)
    db.flush()
    return dict(db.execute(text("SELECT * FROM camera_analysis_modules WHERE id=:id"), {"id": identifier}).mappings().one())


def detach(db, registry_id, module_code, settings):
    camera_for(db, registry_id, "REGISTRY", lock=True)
    link = db.execute(text("SELECT * FROM camera_analysis_modules WHERE registry_camera_id=:id AND module_code=:code FOR UPDATE"),
                      {"id": registry_id,"code": module_code}).mappings().first()
    if link is None:
        raise IntegrationError("MODULE_LINK_NOT_FOUND")
    if link["parking_camera_id"]:
        parking = db.get(Camera, link["parking_camera_id"])
        if parking:
            parking.is_active = False
    db.execute(text("UPDATE camera_analysis_modules SET enabled=false,state=CASE WHEN state IN ('SOURCE_CHANGED','CAMERA_DELETED') THEN state ELSE 'DISABLED' END WHERE id=:id"), {"id": link["id"]})
    refresh_consumer(db, registry_id, settings)


def parking_change(db, camera, values, settings):
    link = db.execute(text("SELECT * FROM camera_analysis_modules WHERE parking_camera_id=:id"),
                      {"id": camera.camera_id}).mappings().first()
    if link is None:
        return False
    registry_id = link["registry_camera_id"]
    if "source" in values and values["source"] != camera.source:
        raise IntegrationError("EDIT_SOURCE_IN_CAMERA_REGISTRY")
    if values.get("is_active") and (registry_id is None or link["state"] in ("SOURCE_CHANGED", "CAMERA_DELETED")):
        raise IntegrationError("REATTACH_CAMERA_FROM_REGISTRY")
    if "is_active" in values and registry_id is not None:
        db.execute(text("UPDATE camera_analysis_modules SET enabled=:enabled,state=:state WHERE id=:id"),
                   {"enabled": values["is_active"], "state": link["state"] if link["state"] in ("SOURCE_CHANGED", "CAMERA_DELETED") else ("ACTIVE" if values["is_active"] else "DISABLED"), "id": link["id"]})
        refresh_consumer(db, registry_id, settings)
    return True


def parking_deleted(db, camera, settings):
    link = db.execute(text("SELECT * FROM camera_analysis_modules WHERE parking_camera_id=:id"),
                      {"id": camera.camera_id}).mappings().first()
    if link is None:
        return False
    db.execute(text("UPDATE camera_analysis_modules SET parking_camera_id=NULL,enabled=false,state='DISABLED' WHERE id=:id"),
               {"id": link["id"]})
    if link["registry_camera_id"] is not None:
        refresh_consumer(db, link["registry_camera_id"], settings)
    return True


def lock_parking_origin(db, parking_id):
    registry_id = linked_registry(db, parking_id)
    if registry_id is not None:
        camera_for(db, registry_id, "REGISTRY", lock=True)
