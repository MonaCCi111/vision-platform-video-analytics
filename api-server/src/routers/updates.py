from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import AwareDatetime
from sqlalchemy import or_, select, tuple_
from sqlalchemy.orm import Session

from ..database import get_db
from ..db_models import AuditEvent
from ..dependencies import CurrentUser, can_view_updates
from ..schemas.updates import Action, Category, EntityType, UpdateCursor, UpdatesPage

router = APIRouter(prefix="/admin/updates", tags=["Admin updates"])
BIGINT_MAX = 2**63 - 1


@router.get("", response_model=UpdatesPage)
def list_updates(
    response: Response,
    user: CurrentUser,
    db: Annotated[Session, Depends(get_db)],
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    actor_id: Annotated[int | None, Query(ge=1, le=2**31 - 1)] = None,
    action: Action | None = None,
    category: Category | None = None,
    entity_type: EntityType | None = None,
    date_from: AwareDatetime | None = None,
    date_to: AwareDatetime | None = None,
    search: Annotated[str | None, Query(max_length=120)] = None,
    before_time: AwareDatetime | None = None,
    before_id: Annotated[int | None, Query(ge=1, le=BIGINT_MAX)] = None,
):
    if not can_view_updates(user):
        raise HTTPException(403, detail={"error_description": "Global administrator access required"})
    if (before_time is None) != (before_id is None):
        raise HTTPException(422, detail={"error_description": "Both cursor fields are required"})
    if date_from is not None and date_to is not None and date_from >= date_to:
        raise HTTPException(422, detail={"error_description": "date_from must precede date_to"})

    response.headers["Cache-Control"] = "private, no-store"
    q = select(AuditEvent)
    for column, value in ((AuditEvent.actor_id, actor_id), (AuditEvent.action, action),
                          (AuditEvent.category, category), (AuditEvent.entity_type, entity_type)):
        if value is not None:
            q = q.where(column == value)
    if date_from is not None:
        q = q.where(AuditEvent.occurred_at >= date_from)
    if date_to is not None:
        q = q.where(AuditEvent.occurred_at < date_to)
    if before_time is not None:
        q = q.where(tuple_(AuditEvent.occurred_at, AuditEvent.id) < (before_time, before_id))
    if search and search.strip():
        q = q.where(or_(*(column.icontains(search.strip(), autoescape=True) for column in (
            AuditEvent.actor_name, AuditEvent.entity_name, AuditEvent.description, AuditEvent.entity_id,
        ))))
    rows = db.scalars(q.order_by(AuditEvent.occurred_at.desc(), AuditEvent.id.desc()).limit(limit + 1)).all()
    cursor = None
    if len(rows) > limit:
        last = rows[limit - 1]
        cursor = UpdateCursor(before_time=last.occurred_at, before_id=last.id)
    return UpdatesPage(items=rows[:limit], next_cursor=cursor)
