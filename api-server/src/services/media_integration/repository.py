"""Short transactions; snapshots are detached before the SDK is called."""
from sqlalchemy import select, or_, text
from ...database import SessionLocal
from .models import MediaBinding, TrainingJob


def snapshot(row):
    return {column.key: getattr(row, column.key) for column in row.__table__.columns}


class SqlCheckpoints:
    def _update(self, model, identifier, values):
        with SessionLocal.begin() as db:
            row = db.get(model, identifier)
            if row is not None:
                for key, value in values.items():
                    setattr(row, key, value)

    def binding(self, identifier, **values):
        self._update(MediaBinding, identifier, values)

    def job(self, identifier, **values):
        self._update(TrainingJob, identifier, values)

    def bindings(self, after: str = "", limit: int = 100):
        with SessionLocal() as db:
            rows = db.scalars(select(MediaBinding).where(MediaBinding.id > after)
                              .order_by(MediaBinding.id).limit(limit)).all()
            ids=[row.origin_camera_id for row in rows if row.origin_scope=="REGISTRY"]
            preview = set()
            if ids:
                from sqlalchemy import bindparam
                query = text(
                    "SELECT e.camera_id FROM camera_registry.media_events e "
                    "WHERE e.camera_id IN :ids AND e.wanted_running AND NOT EXISTS ("
                    "SELECT 1 FROM camera_registry.media_links l WHERE l.camera_id=e.camera_id AND l.kind='videos')"
                ).bindparams(bindparam('ids', expanding=True))
                preview = set(db.execute(query, {'ids': ids}).scalars())
            result=[]
            for row in rows:
                item=snapshot(row)
                if row.origin_scope=="REGISTRY":
                    item["preview_desired"] = row.registry_current and row.origin_camera_id in preview
                result.append(item)
            return result

    def jobs(self, binding_id: str, after: str = "", limit: int = 100):
        with SessionLocal() as db:
            rows = db.scalars(select(TrainingJob).where(
                TrainingJob.binding_id == binding_id, TrainingJob.id > after,
                or_(TrainingJob.observed.not_in(("SUCCEEDED", "FAILED", "CANCELLED", "STOPPED", "COMPLETED")),
                    TrainingJob.running_status.in_(("QUEUED", "RUNNING", "CANCELLING", "FINALIZING")),
                    TrainingJob.export_status.in_(("PENDING", "QUEUED", "RUNNING", "UNKNOWN"))))
                .order_by(TrainingJob.id).limit(limit)).all()
            return [snapshot(row) for row in rows]
