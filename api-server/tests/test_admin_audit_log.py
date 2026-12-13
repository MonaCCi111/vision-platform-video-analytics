"""API и реестр на одной изолированной PostgreSQL с применёнными миграциями."""
import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from src.database import get_db
from src.db_models import User
from src.dependencies import create_access_token, hash_password
from src.main import app
from src.services.audit_log import begin_audit

URL = os.getenv("TEST_AUDIT_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="Set TEST_AUDIT_DATABASE_URL to a migrated vision_test_*audit database")
UPDATES = "/api/v1/admin/updates"
CAMERAS = "/api/v1/cameras"
PASSWORD = "local synthetic password"


@pytest.fixture
def audit(monkeypatch):
    engine = create_engine(URL)
    with engine.begin() as conn:
        database = conn.scalar(text("SELECT current_database()"))
        assert database.startswith("vision_test_") and database.endswith("_audit")
        conn.execute(text("TRUNCATE public.audit_events"))
        conn.execute(text("TRUNCATE public.users, public.partners, public.cameras, camera_registry.cameras CASCADE"))
        account_ids = {}
        for label, role in (("Алексей", "admin"), ("Марина", "admin"), ("Михаил", "user"), ("Ревьюер", "reviewer")):
            account_ids[label] = conn.scalar(text("""
                INSERT INTO public.users (email, hashed_password, full_name, global_role, is_active)
                VALUES (:email, :password, :name, CAST(:role AS global_roles), true) RETURNING user_id
            """), {"email": f"{len(account_ids)}@example.test", "password": hash_password(PASSWORD),
                    "name": label, "role": role})

    def test_db():
        with Session(engine) as db:
            yield db

    monkeypatch.setenv("API_TOKEN", "local-technical-fixture-token")
    monkeypatch.setenv("MEDIA_INTEGRATION_ENABLED", "false")
    app.dependency_overrides[get_db] = test_db
    try:
        with TestClient(app) as client:
            yield client, engine, account_ids
    finally:
        app.dependency_overrides.pop(get_db)
        engine.dispose()


def auth(actor_id):
    return {"Authorization": f"Bearer {create_access_token(actor_id)}"}


def camera_body(name="Тестовая камера"):
    return {"title": name, "address": "Учебная площадка", "source": "rtsp://synthetic-camera.test/live",
            "image_width": 1280, "image_height": 720, "latitude": 55, "longitude": 37}


def create_camera(client, actor, name="Тестовая камера"):
    response = client.post(CAMERAS + "/new", headers=auth(actor), json=camera_body(name))
    assert response.status_code == 201, response.text
    return response.json()["camera_id"]


def updates(client, actor, **params):
    response = client.get(UPDATES, headers=auth(actor), params=params)
    assert response.status_code == 200, response.text
    return response.json()


def test_create_update_delete_and_actor_snapshot(audit):
    client, _, ids = audit
    alex, marina = ids["Алексей"], ids["Марина"]
    identifier = create_camera(client, alex)
    path = f"{CAMERAS}/{identifier}"
    assert client.put(path, headers=auth(marina), json={"image_width": 1920, "actor_id": alex}).status_code == 200
    assert client.delete(path, headers=auth(marina)).status_code == 204
    assert client.delete(f"/api/v1/users/{alex}", headers=auth(marina)).status_code == 204
    events = updates(client, marina, category="cameras")["items"]
    assert [(row["action"], row["actor_id"]) for row in events] == [
        ("delete", marina), ("update", marina), ("create", alex)
    ]
    assert all(row["entity_id"] == str(identifier) for row in events)
    assert events[2]["actor_name"] == "Алексей"
    assert events[1]["changes"]["image_width"] == {"before": 1280, "after": 1920, "redacted": False}


def test_noop_validation_conflict_and_background_are_excluded(audit):
    client, engine, ids = audit
    actor = ids["Алексей"]
    camera_id = create_camera(client, actor)
    assert client.put(f"{CAMERAS}/{camera_id}", headers=auth(actor), json={"image_width": 1280}).status_code == 200
    assert client.post(CAMERAS + "/new", headers=auth(actor), json=camera_body()).status_code == 409
    assert client.put(f"{CAMERAS}/{camera_id}", headers=auth(actor), json={"latitude": 123}).status_code == 422
    assert client.put(f"{CAMERAS}/2147483647", headers=auth(actor), json={"title": "Без объекта"}).status_code == 404
    with engine.begin() as conn:
        conn.execute(text("UPDATE cameras SET last_snapshot_at=now() WHERE camera_id=:id"), {"id": camera_id})
    assert [row["action"] for row in updates(client, actor)["items"]] == ["create"]


def test_rollback_removes_event_and_actor_context(audit):
    client, engine, ids = audit
    actor = ids["Алексей"]
    camera_id = create_camera(client, actor)
    with Session(engine) as db:
        begin_audit(db, db.get(User, actor), "camera")
        db.execute(text("UPDATE cameras SET image_width=800 WHERE camera_id=:id"), {"id": camera_id})
        assert db.scalar(text("SELECT count(*) FROM audit_events")) == 2
        db.rollback()
        assert db.scalar(text("SELECT image_width FROM cameras WHERE camera_id=:id"), {"id": camera_id}) == 1280
        db.execute(text("UPDATE cameras SET image_width=900 WHERE camera_id=:id"), {"id": camera_id})
        db.commit()
    assert len(updates(client, actor)["items"]) == 1


def test_commit_and_rollback_clear_context_when_connection_returns_to_pool(audit):
    client, _, ids = audit
    alex, marina = ids["Алексей"], ids["Марина"]
    camera_id = create_camera(client, alex)
    query = text("UPDATE cameras SET image_width=:width WHERE camera_id=:id")
    pid = text("SELECT pg_backend_pid()")
    context = text("SELECT nullif(current_setting('veta.audit_context', true), '')")
    engine = create_engine(URL, pool_size=1, max_overflow=0)
    try:
        with Session(engine) as db:
            backend_pid = db.scalar(pid)
            begin_audit(db, db.get(User, alex), "camera")
            db.execute(query, {"width": 1400, "id": camera_id})
            db.commit()
        with Session(engine) as db:
            assert db.scalar(pid) == backend_pid and db.scalar(context) is None
            begin_audit(db, db.get(User, marina), "camera")
            db.execute(query, {"width": 1500, "id": camera_id})
            db.rollback()
        with Session(engine) as db:
            assert db.scalar(pid) == backend_pid and db.scalar(context) is None
            db.execute(query, {"width": 1281, "id": camera_id})
            begin_audit(db, db.get(User, marina), "camera")
            db.execute(query, {"width": 1600, "id": camera_id})
            db.commit()
        rows = updates(client, alex)["items"]
        assert [(row["actor_id"], row["changes"]["image_width"]["after"]) for row in rows] == [
            (marina, 1600), (alex, 1400), (alex, 1280)
        ]
    finally:
        engine.dispose()


def test_allowlist_hides_url_nested_values_and_personal_details(audit):
    client, _, ids = audit
    actor = ids["Алексей"]
    legacy = client.post(CAMERAS + "/new", headers=auth(actor),
                         json={**camera_body(), "source": "/fixture/not-read.png"})
    assert legacy.status_code == 201, legacy.text
    target = f"{CAMERAS}/{legacy.json()['camera_id']}"
    marker = "quartz-fixture-credential"
    payload = {"title": f"https://example.test/a?token={marker}",
               "source": f"rtsp://test:{marker}@example.test/live", "calib": {"nested": [{"key": marker}]}}
    assert client.put(target, headers=auth(actor), json=payload).status_code == 200
    response = client.get(UPDATES, headers=auth(actor))
    assert marker not in response.text
    event = response.json()["items"][0]
    assert event["entity_name"] is None
    assert set(event["changes"]) == {"title", "source", "calib"}
    assert all(change["redacted"] and change["before"] is None and change["after"] is None
               for change in event["changes"].values())


def test_read_policy_blocks_missing_reviewer_partner_and_service(audit):
    client, engine, ids = audit
    assert client.get(UPDATES).status_code == 401
    for actor in (ids["Михаил"], ids["Ревьюер"]):
        with engine.begin() as conn:
            conn.execute(text("INSERT INTO user_permissions(user_id,permission) VALUES (:id,'admin.updates.view')"),
                         {"id": actor})
        assert client.get(UPDATES, headers=auth(actor)).status_code == 403
    tech = {"Authorization": "Bearer local-technical-fixture-token"}
    assert client.get(UPDATES, headers=tech).status_code == 403
    assert client.get("/api/v1/auth/me", headers=tech).json()["can_view_updates"] is False
    response = client.get(UPDATES, headers=auth(ids["Алексей"]))
    assert response.json() == {"items": [], "next_cursor": None}
    assert response.headers["cache-control"] == "private, no-store"


def test_filter_and_cursor_are_stable_with_equal_times_and_new_events(audit):
    client, engine, ids = audit
    actor = ids["Алексей"]
    for name in ("Вход A", "Вход B", "Вход C"):
        create_camera(client, actor, name)
    fixed = "2026-01-02T03:04:05Z"
    with engine.begin() as conn:
        conn.execute(text("UPDATE public.audit_events SET occurred_at=:at"), {"at": fixed})
    filters = {"limit": 1, "search": "вход", "actor_id": actor, "action": "create",
               "entity_type": "camera", "category": "cameras", "date_from": fixed}
    first = updates(client, actor, **filters)
    create_camera(client, actor, "Вход D")
    second = updates(client, actor, **filters, **first["next_cursor"])
    third = updates(client, actor, **filters, **second["next_cursor"])
    assert [page["items"][0]["entity_name"] for page in (first, second, third)] == ["Вход C", "Вход B", "Вход A"]
    assert third["next_cursor"] is None
    assert updates(client, actor, search="%")["items"] == []
    assert updates(client, actor, date_to=fixed)["items"] == []
    for invalid in ({"limit": 101}, {"action": "typo"}, {"date_from": "2026-01-02"},
                    {"before_id": 1}, {"date_from": fixed, "date_to": fixed}):
        assert client.get(UPDATES, headers=auth(actor), params=invalid).status_code == 422


def test_partner_roles_and_user_disabling_have_expected_types(audit):
    client, _, ids = audit
    actor, member = ids["Алексей"], ids["Михаил"]
    headers = auth(actor)
    response = client.post("/api/v1/partners/new", headers=headers, json={
        "legal_name": "Учебный партнёр", "slug": "audit-test", "contact_email": "partner@example.org",
        "contact_phone": "+74951234567"
    })
    assert response.status_code == 201, response.text
    partner = response.json()["partner_id"]
    path = f"/api/v1/partners/{partner}/members"
    invite = client.post(path, headers=headers, json={"user_id": member, "user_role": "partner_viewer"})
    assert invite.status_code == 201, invite.text
    assert client.get(UPDATES, headers=auth(member)).status_code == 403
    assert client.put(f"{path}/{member}", headers=headers, json={
        "user_role": "partner_manager", "read_scope": "sensitive-custom-value"
    }).status_code == 200
    assert client.delete(f"{path}/{member}", headers=headers).status_code == 204
    assert client.put(f"/api/v1/users/{member}", headers=headers, json={"global_role": "reviewer"}).status_code == 200
    assert client.put(f"/api/v1/users/{member}", headers=headers, json={"is_active": False}).status_code == 200
    records = updates(client, actor, category="permissions")["items"]
    assert records[0]["changes"]["global_role"]["after"] == "reviewer"
    assert records[1]["changes"]["user_role"]["after"] == "partner_manager"
    assert records[1]["changes"]["read_scope"]["redacted"] is True
    assert updates(client, actor, action="disable")["items"][0]["entity_type"] == "user"


def test_concurrent_admin_writes_have_independent_audit_context(audit):
    client, _, ids = audit
    pairs = [("Камера Север", ids["Алексей"]), ("Камера Юг", ids["Марина"])]
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda p: create_camera(client, p[1], p[0]), pairs))
    records = updates(client, ids["Алексей"])["items"]
    assert {(row["entity_name"], row["actor_id"]) for row in records} == set(pairs)
    assert len({row["operation_id"] for row in records}) == 2


@pytest.fixture
def registry(audit, monkeypatch):
    client, _, _ = audit
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "camera-registry"))
    from app import access, db, main
    monkeypatch.setattr(db, "DATABASE_URL", URL)
    monkeypatch.setattr(access, "SECRET", "local-cookie-fixture")
    monkeypatch.setattr(access, "CONTROL_TOKEN", "local-registry-control")
    monkeypatch.setattr(access, "PARKTRACK_API", "http://local-api.test/api/v1")
    monkeypatch.setattr(access.requests, "get", lambda url, **kwargs: client.get(
        "/api/v1/auth/registry-access", headers=kwargs["headers"]))
    return TestClient(main.app), access


def test_registry_signed_actor_revocation_and_control_token(audit, registry):
    client, engine, ids = audit
    registry_client, access = registry
    alex, marina = ids["Алексей"], ids["Марина"]
    assert registry_client.post("/api/session", headers=auth(alex)).status_code == 204
    expires, level, subject, signature = registry_client.cookies[access.COOKIE].split(".")
    # Explicit Cookie header avoids a second cookie with the same name in the jar.
    forged = {"Cookie": f"{access.COOKIE}={expires}.{level}.{marina}.{signature}"}
    assert registry_client.get("/api/config", headers=forged).status_code == 401
    old = {"Cookie": f"{access.COOKIE}={expires}.manage.{access._signature(int(expires), 'manage')}"}
    assert registry_client.get("/api/config", headers=old).json()["can_edit"] is False
    assert registry_client.post("/api/labels", headers=old, json={"name": "Метка"}).status_code == 403
    stale = {"Cookie": f"{access.COOKIE}=1.manage.{subject}.{access._signature(1, level, subject)}"}
    assert registry_client.get("/api/config", headers=stale).status_code == 401
    camera = registry_client.post("/api/cameras", headers={"X-Actor-Id": str(marina)}, json={
        "name": "Камера из каталога", "stream_url": "rtsp://catalogue.test/live"
    })
    assert camera.status_code == 201, camera.text
    path = f"/api/cameras/{camera.json()['id']}"
    with engine.begin() as conn:
        conn.execute(text("UPDATE public.users SET global_role='reviewer' WHERE user_id=:id"), {"id": alex})
    assert registry_client.patch(path, json={"needs_review": True}).status_code == 403
    technical = {"Authorization": "Bearer local-registry-control"}
    assert registry_client.patch(path, headers=technical, json={"needs_review": True}).status_code == 200
    records = updates(client, marina, category="registry")["items"]
    assert [(row["actor_type"], row["actor_id"]) for row in records] == [("service", None), ("user", alex)]


def test_registry_idempotent_creation_grouped_labels_and_batch_acceptance(audit, registry, monkeypatch):
    client, _, ids = audit
    registry_client, _ = registry
    from app import checker
    monkeypatch.setattr(checker, "start", lambda *args, **kwargs: "test-batch-1")
    headers = auth(ids["Алексей"])
    assert registry_client.post("/api/session", headers=headers).status_code == 204
    payload = {"name": "Камера для меток", "stream_url": "rtsp://catalogue.test/live", "request_id": str(uuid4())}
    camera = registry_client.post("/api/cameras", json=payload).json()
    assert registry_client.post("/api/cameras", json=payload).json()["id"] == camera["id"]
    path = f"/api/cameras/{camera['id']}"
    label = registry_client.post("/api/labels", json={"name": "Тестовая метка"}).json()["id"]
    patch = {"label_ids": [label, label], "needs_review": True}
    assert registry_client.patch(path, json=patch).status_code == 200
    assert registry_client.patch(path, json=patch).status_code == 200
    assert registry_client.post("/api/check?all=true").json() == {"queued": 1, "run_id": "test-batch-1"}
    rows = updates(client, ids["Алексей"], category="registry")["items"]
    assert [row["action"] for row in rows] == ["accepted", "update", "create", "create"]
    assert rows[0]["metadata"] == {"stage": "accepted", "count": 1}
    assert rows[1]["changes"]["label_ids"] == {"before": [], "after": [label], "redacted": False}
    assert rows[1]["changes"]["needs_review"]["after"] is True


def test_training_replay_and_confirmed_worker_stages(audit, monkeypatch):
    client, engine, ids = audit
    actor = ids["Алексей"]
    camera_id = create_camera(client, actor)
    monkeypatch.setenv("MEDIA_INTEGRATION_ENABLED", "true")
    route = f"{CAMERAS}/{camera_id}/training"
    request_id = str(uuid4())
    payload = {"kind": "JPEG", "starts_at": datetime.now(timezone.utc).isoformat(), "request_id": request_id}
    for _ in range(2):
        result = client.post(route, json=payload, headers=auth(actor))
        assert result.status_code == 202, result.text
    stage = updates(client, actor, category="materials")["items"]
    assert [row["action"] for row in stage] == ["accepted"]
    with engine.begin() as conn:
        for running in ("RUNNING", "RUNNING", "SUCCEEDED"):
            conn.execute(text("UPDATE camera_training_jobs SET running_status=:state WHERE id=:id"),
                         {"state": running, "id": request_id})
        conn.execute(text("UPDATE camera_training_jobs SET observed='SUCCEEDED' WHERE id=:id"), {"id": request_id})
    stage = updates(client, actor, category="materials")["items"]
    assert [row["action"] for row in stage] == ["completed", "started", "accepted"]
    assert [row["actor_type"] for row in stage] == ["system", "system", "user"]
    assert len({row["operation_id"] for row in stage}) == 1


def test_zone_crud_uses_admin_and_service_actors(audit):
    client, _, ids = audit
    actor = ids["Алексей"]
    camera_id = create_camera(client, actor)
    technical = {"Authorization": "Bearer local-technical-fixture-token"}
    created = client.post("/api/v1/zones/new", headers=technical, json={
        "title": "Учебная зона", "camera_id": camera_id, "capacity": 4
    })
    assert created.status_code == 201, created.text
    path = "/api/v1/zones/" + str(created.json()["zone_id"])
    changed = client.put(path, headers=auth(actor), json={"capacity": 6})
    assert changed.status_code == 200, changed.text
    assert client.delete(path, headers=auth(actor)).status_code == 204
    events = updates(client, actor, category="zones")["items"]
    assert [(row["action"], row["actor_type"]) for row in events] == [
        ("delete", "user"), ("update", "user"), ("create", "service")]
    assert events[1]["changes"]["capacity"]["after"] == 6
    assert events[2]["actor_id"] is None


def test_module_registration_attachment_and_disable_are_audited(audit, registry, monkeypatch):
    client, _, ids = audit
    registry_client, _ = registry
    actor = ids["Алексей"]
    headers = auth(actor)
    assert registry_client.post("/api/session", headers=headers).status_code == 204
    camera = registry_client.post("/api/cameras", json={
        "name": "Камера для подключаемого модуля", "stream_url": "rtsp://modules.test/live"
    })
    assert camera.status_code == 201, camera.text
    monkeypatch.setenv("MEDIA_INTEGRATION_ENABLED", "true")
    module = {"code": "audit_demo", "name": "Учебный модуль"}
    for _ in range(2):
        assert client.post("/api/v1/analysis-modules", headers=headers, json=module).status_code == 201
    path = f"/api/v1/registry-cameras/{camera.json()['id']}/modules/audit_demo"
    for _ in range(2):
        result = client.put(path, headers=headers, json={})
        assert result.status_code == 200, result.text
    assert client.delete(path, headers=headers).status_code == 204
    rows = updates(client, actor, category="modules")["items"]
    assert [(row["action"], row["entity_type"]) for row in rows] == [
        ("disable", "module_attachment"), ("create", "module_attachment"), ("create", "module")
    ]


def test_confirmed_material_actions_use_safe_values_without_duplicate_delete(audit, monkeypatch):
    from types import SimpleNamespace
    from src.routers import material_library

    client, _, ids = audit
    actor = ids["Алексей"]
    filename = {"display_name": "Исходное название"}
    sdk = SimpleNamespace(
        rename_material=lambda _id, name, _version: filename.update(display_name=name) or filename,
        delete_material=lambda _id, _version: {"status": "DELETING"},
    )
    monkeypatch.setattr(material_library, "settings", lambda: SimpleNamespace(client=lambda: sdk))
    monkeypatch.setattr(material_library.service, "owned_material", lambda *args: (dict(filename), {}))
    path = "/api/v1/training-materials/" + str(uuid4())
    for _ in range(2):
        response = client.patch(path, headers=auth(actor), json={"display_name": "Тестовое изменение", "version": 1})
        assert response.status_code == 204, response.text
        response = client.delete(path, headers=auth(actor), params={"version": 2})
        assert response.status_code == 202, response.text
    rows = updates(client, actor, category="materials")["items"]
    assert [row["action"] for row in rows] == ["accepted", "update"]
    assert rows[1]["changes"]["display_name"]["redacted"] is True
    assert "Тестовое изменение" not in str(rows)


def test_manual_registry_check_reports_failure_without_details(audit, registry, monkeypatch):
    client, _, ids = audit
    registry_client, _ = registry
    from app import checker
    monkeypatch.setattr(checker, "check_camera", lambda cam, **_: {
        "id": cam["id"], "status": "error", "last_error": "fixture-private-error", "resolution": None
    })
    actor = ids["Алексей"]
    assert registry_client.post("/api/session", headers=auth(actor)).status_code == 204
    camera = registry_client.post("/api/cameras", json={
        "name": "Проверка учебной камеры", "stream_url": "rtsp://offline.test/live"
    }).json()
    response = registry_client.post(f"/api/cameras/{camera['id']}/check")
    assert response.status_code == 200
    assert response.json()["status"] == "error"
    newest = updates(client, actor, category="registry")["items"][0]
    assert newest["action"] == "failed"
    assert newest["entity_id"] == str(camera["id"])
    assert "fixture-private-error" not in str(newest)
