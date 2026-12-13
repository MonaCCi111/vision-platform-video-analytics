"""Local intent/projections only. Java remains owner of capture execution."""
from datetime import datetime, timezone
from uuid import uuid4
from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column
from ...db_models import Base


def utcnow():
    return datetime.now(timezone.utc)


class MediaBinding(Base):
    __tablename__ = "camera_media_bindings"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    camera_id: Mapped[int | None] = mapped_column(ForeignKey("cameras.camera_id", ondelete="SET NULL"), unique=True)
    origin_camera_id: Mapped[int] = mapped_column(Integer)
    registry_current: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    origin_scope: Mapped[str] = mapped_column(String(16), default="PARKING", server_default="PARKING")
    source: Mapped[str] = mapped_column(Text)
    resolved_source: Mapped[str | None] = mapped_column(Text)
    source_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    source_type: Mapped[str] = mapped_column(String(8))
    managed: Mapped[bool] = mapped_column(Boolean, default=False)
    inference_desired: Mapped[bool] = mapped_column(Boolean, default=False)
    remote_id: Mapped[str | None] = mapped_column(String(36))
    observed: Mapped[str] = mapped_column(String(32), default="PENDING")
    error_code: Mapped[str | None] = mapped_column(String(64))
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class TrainingJob(Base):
    __tablename__ = "camera_training_jobs"
    # Client UUID is the idempotency key for local acceptance and remote provisioning.
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    binding_id: Mapped[str] = mapped_column(ForeignKey("camera_media_bindings.id"))
    request_hash: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(8))
    duration_seconds: Mapped[int] = mapped_column(Integer)
    interval_seconds: Mapped[int | None] = mapped_column(Integer)
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    desired: Mapped[str] = mapped_column(String(16), default="ACTIVE")
    version: Mapped[int] = mapped_column(Integer, default=0)
    collection_id: Mapped[str | None] = mapped_column(String(36))
    submission_started: Mapped[bool] = mapped_column(Boolean, default=False)
    running_status: Mapped[str | None] = mapped_column(String(32))
    export_request_id: Mapped[str | None] = mapped_column(String(36))
    export_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    export_id: Mapped[str | None] = mapped_column(String(36))
    export_status: Mapped[str | None] = mapped_column(String(32))
    export_error: Mapped[str | None] = mapped_column(String(64))
    remote_id: Mapped[str | None] = mapped_column(String(36))
    observed: Mapped[str] = mapped_column(String(32), default="PENDING")
    error_code: Mapped[str | None] = mapped_column(String(64))
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
