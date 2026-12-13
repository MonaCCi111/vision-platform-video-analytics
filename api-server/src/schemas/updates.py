from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

Action = Literal["create", "update", "delete", "enable", "disable", "permission_change", "accepted", "started", "completed", "failed"]
Category = Literal["cameras", "registry", "zones", "users", "permissions", "partners", "modules", "materials"]
EntityType = Literal[
    "camera", "registry_camera", "registry_label", "registry_video", "registry_check", "registry_stream", "zone", "user", "partner",
    "partner_member", "module", "module_attachment", "training_job", "material_export", "material",
]
ChangeValue = str | int | float | bool | list[int] | None


class UpdateChange(BaseModel):
    before: ChangeValue = None
    after: ChangeValue = None
    redacted: bool = False


class UpdateEvent(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    occurred_at: datetime
    actor_id: int | None
    actor_name: str
    actor_type: Literal["user", "service", "system", "unknown"]
    actor_role: str | None
    source: str
    action: Action
    category: Category
    entity_type: EntityType
    entity_id: str
    entity_name: str | None
    description: str
    changes: dict[str, UpdateChange]
    metadata: dict[str, str | int] = Field(validation_alias="event_metadata")
    operation_id: UUID


class UpdateCursor(BaseModel):
    before_time: AwareDatetime
    before_id: int


class UpdatesPage(BaseModel):
    items: list[UpdateEvent]
    next_cursor: UpdateCursor | None
