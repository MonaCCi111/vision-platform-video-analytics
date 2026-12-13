"""Контекст конкретной бизнес-операции для транзакционного журнала PostgreSQL."""
import json
from uuid import NAMESPACE_URL, uuid4, uuid5

from sqlalchemy import text
from sqlalchemy.orm import Session

from ..db_models import User
from ..dependencies import is_api_token_authenticated


def actor_context(user: User) -> dict:
    if is_api_token_authenticated(user):
        return {"actor_id": None, "actor_name": "Сервис основного API", "actor_type": "service", "actor_role": None}
    identifier = getattr(user, "user_id", None)
    if identifier is None:
        return {"actor_id": None, "actor_name": None, "actor_type": "unknown", "actor_role": None}
    return {
        "actor_id": identifier,
        "actor_name": getattr(user, "full_name", None),
        "actor_type": "user",
        "actor_role": user.global_role.value,
    }


def _event_context(user: User, scope: str) -> dict:
    return {**actor_context(user), "source": "api", "scope": scope, "operation_id": str(uuid4())}


def begin_audit(db: Session, user: User, scope: str) -> None:
    if db.get_bind().dialect.name != "postgresql":
        return
    db.execute(text("SELECT set_config('veta.audit_context', :context, true)"),
               {"context": json.dumps(_event_context(user, scope))})


def record_material_action(db: Session, user: User, identifier: str, action: str, description: str,
                           *, entity_type: str = "material", version: int | None = None,
                           redacted_name: bool = False) -> None:
    # Только фиксированные вызовы после ответа владельца материала. Запрос и ответ не сохраняются.
    context = _event_context(user, entity_type)
    context["operation_id"] = str(uuid5(NAMESPACE_URL, f"veta/audit/{entity_type}/{identifier}/{action}/{version}"))
    db.execute(text("""
        SELECT public.audit_append(CAST(:context AS jsonb), :action, 'materials', :entity_type,
            :identifier, NULL, :description, CAST(:changes AS jsonb), CAST(:metadata AS jsonb))
    """), {
        "context": json.dumps(context),
        "identifier": identifier, "action": action, "entity_type": entity_type, "description": description,
        "changes": json.dumps({"display_name": {"before": None, "after": None, "redacted": True}}
                              if redacted_name else {}),
        "metadata": json.dumps({"stage": "accepted"} if action == "accepted" else {}),
    })
