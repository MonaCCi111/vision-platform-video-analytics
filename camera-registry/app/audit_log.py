"""Запись событий реестра в общую PostgreSQL, в транзакции реестра."""
from uuid import uuid4

from psycopg.types.json import Jsonb


def context_for(request, scope: str) -> dict:
    return {**request.state.audit_actor, "source": "camera_registry", "scope": scope,
            "operation_id": str(uuid4())}


def begin_audit(con, request, scope: str, *, extra_changes: dict | None = None) -> None:
    context = context_for(request, scope)
    if extra_changes:
        context["extra_changes"] = extra_changes
    con.execute("SELECT set_config('veta.audit_context', %s::text, true)", (Jsonb(context),))


def record_check(con, request, run_id, count: int, description: str) -> None:
    con.execute("""SELECT public.audit_append(%s, 'accepted', 'registry', 'registry_check',
        %s, NULL, %s, '{}'::jsonb, %s)""",
        (Jsonb(context_for(request, "registry_check")), str(run_id), description,
         Jsonb({"stage": "accepted", "count": count})))


def record_camera_check(con, request, camera_id: int, camera_name: str, ok: bool) -> None:
    stage = "completed" if ok else "failed"
    description = "Камера прошла ручную проверку" if ok else "Камера не прошла ручную проверку"
    con.execute("""SELECT public.audit_append(%s, %s, 'registry', 'registry_camera',
        %s, %s, %s, '{}'::jsonb, %s)""",
        (Jsonb(context_for(request, "registry_check")), stage, str(camera_id), camera_name,
         description, Jsonb({"stage": stage})))
