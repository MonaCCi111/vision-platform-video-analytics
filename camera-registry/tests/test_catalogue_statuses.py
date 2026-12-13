"""Pure unit coverage for catalogue status ownership; no PostgreSQL or HTTP."""
from contextlib import contextmanager

import pytest
from fastapi import HTTPException

from app import integration


class Cursor(list):
    def fetchone(self):
        return self[0]


def arrange(monkeypatch, *, links=(), bindings=(), schema=True, state=None, event=None):
    class Connection:
        def commit(self):
            pass

        def execute(self, sql, parameters=None):
            if "FROM media_events" in sql:
                return Cursor([event])
            if "to_regclass" in sql:
                return Cursor([{"name": "camera_media_bindings" if schema else None}])
            if "FROM media_links" in sql:
                return Cursor(links)
            assert "registry_current" in sql and "origin_scope='REGISTRY'" in sql
            return Cursor({"inference_desired": False, **row} for row in bindings if row["origin_camera_id"] in parameters[0])

    @contextmanager
    def connect():
        yield Connection()

    selected = []

    def shared(row):
        selected.append(row)
        if isinstance(state, Exception):
            raise state
        return state

    monkeypatch.setattr(integration.db, "connect", connect)
    monkeypatch.setattr(integration, "shared_state", shared)
    return selected


@pytest.mark.parametrize(("state", "expected"), [
    ({"status": "RUNNING", "running": True}, "RUNNING"),
    ({"status": "RUNNING", "running": False}, "UNKNOWN"),
    ({"status": "STOPPED", "running": False}, "STOPPED"),
    ({"status": "STARTING", "running": False}, "UNKNOWN"),
    ({"status": "RETRY_WAIT", "running": False}, "UNKNOWN"),
    (HTTPException(503, "Service unavailable"), "UNKNOWN"),
])
def test_shared_source_is_visible_without_manual_cv_registration(monkeypatch, state, expected):
    selected = arrange(monkeypatch, bindings=[{"origin_camera_id": 7, "remote_id": "shared-source"}], state=state)
    assert integration.catalogue_statuses([7, 8]) == {7: expected, 8: "NOT_REGISTERED"}
    assert selected == [{"camera_id": 7, "kind": "cameras", "source_id": "shared-source",
                         "shared_hls": True, "analysis_requested": False}]


def test_current_binding_replaces_stale_network_cv_mapping(monkeypatch):
    selected = arrange(monkeypatch,
        links=[{"camera_id": 7, "kind": "cameras", "source_id": "historical-source"}],
        bindings=[{"origin_camera_id": 7, "remote_id": "current-source"}],
        state={"status": "RUNNING", "running": True})
    assert integration.catalogue_statuses([7]) == {7: "RUNNING"}
    assert selected[0]["source_id"] == "current-source"


def test_pending_shared_provisioning_is_unknown_instead_of_unregistered(monkeypatch):
    selected = arrange(monkeypatch,
        links=[{"camera_id": 7, "kind": "cameras", "source_id": "historical-source"}],
        bindings=[{"origin_camera_id": 7, "remote_id": None}])
    assert integration.catalogue_statuses([7]) == {7: "UNKNOWN"}
    assert selected == []


@pytest.mark.parametrize("schema", [True, False])
def test_explicit_mp4_preview_keeps_legacy_status_contract(monkeypatch, schema):
    arrange(monkeypatch, schema=schema,
        links=[{"camera_id": 7, "kind": "videos", "source_id": "uploaded-video"}],
        bindings=[{"origin_camera_id": 7, "remote_id": "shared-network"}])
    paths = []

    class Reply:
        def json(self):
            return {"running": True, "status": "RUNNING"}

    def call(method, path, **kwargs):
        paths.append((method, path))
        return Reply()

    monkeypatch.setattr(integration, "call", call)
    assert integration.catalogue_statuses([7]) == {7: "RUNNING"}
    assert paths == [("GET", "/api/videos/uploaded-video/simulation/status")]


def test_api_generator_of_camera_ids_is_consumed_only_once(monkeypatch):
    arrange(monkeypatch, bindings=[{"origin_camera_id": 7, "remote_id": "shared-source"}],
            state={"status": "RUNNING", "running": True})
    assert integration.catalogue_statuses(identifier for identifier in [7, 8]) == {
        7: "RUNNING", 8: "NOT_REGISTERED"}


@pytest.fixture
def ready_shared_routes(monkeypatch):
    selected = arrange(monkeypatch, bindings=[{"origin_camera_id": 38, "remote_id": "shared-source"}],
                       state={"status": "RUNNING", "running": True, "error": None})
    monkeypatch.setattr(integration, "camera", lambda con, camera_id: {"id": camera_id})
    monkeypatch.setattr(integration.db, "lock_camera", lambda con, camera_id: None)
    # GET routes must not provision sources or persist a legacy CV mapping.
    monkeypatch.setattr(integration, "ensure", lambda *args: pytest.fail("Unexpected provisioning"))
    from types import SimpleNamespace
    return SimpleNamespace(base_url="http://catalogue.test/", query_params={}), selected


def test_dialog_uses_same_ready_source_as_badge_without_legacy_link(ready_shared_routes):
    request, selected = ready_shared_routes
    assert integration.catalogue_statuses([38]) == {38: "RUNNING"}
    value = integration.status(38, request)
    assert value["status"] == "RUNNING" and value["running"]
    assert value["sourceId"] == "shared-source"
    assert "/cv/38/hls/index.m3u8?" in value["hlsUrl"]
    assert "/cv/38/snapshot?" in value["snapshotUrl"]


def test_dialog_reports_pending_shared_source_as_starting(monkeypatch):
    arrange(monkeypatch, bindings=[{"origin_camera_id": 38, "remote_id": None}],
            event={"wanted_running": True})
    monkeypatch.setattr(integration, "camera", lambda con, camera_id: {"id": camera_id})
    from types import SimpleNamespace
    value = integration.status(38, SimpleNamespace(base_url="http://catalogue.test/"))
    assert value["status"] == "STARTING"
    assert value["sourceId"] is None and value["snapshotUrl"] is None


def test_snapshot_and_hls_read_canonical_source_without_legacy_link(ready_shared_routes, monkeypatch):
    request, _ = ready_shared_routes
    paths = []

    class Reply:
        content = b"\xff\xd8test"
        text = "#EXTM3U\nsegment_000001.ts"

    def call(method, path, **kwargs):
        paths.append(path)
        return Reply()

    monkeypatch.setattr(integration, "call", call)
    image = integration.snapshot(38, second=0)
    playlist = integration.media(38, "index.m3u8", request)
    assert image.body == Reply.content
    assert playlist.status_code == 200
    assert paths == ["/api/cameras/shared-source/snapshot",
                     "/streams/cameras/shared-source/index.m3u8"]


def test_stop_preview_preserves_source_running_for_analysis(ready_shared_routes, monkeypatch):
    request, _ = ready_shared_routes
    actions = []
    events = []

    def shared(row, action=None):
        actions.append((row["source_id"], action))
        return {"status": "RUNNING", "running": True}

    monkeypatch.setattr(integration, "shared_state", shared)
    monkeypatch.setattr(integration, "save_event", lambda con, camera_id, wanted, error: events.append(wanted))
    value = integration.control(38, "stop", request)
    assert actions == [("shared-source", "stop")]
    assert value["sourceId"] == "shared-source" and value["running"]
    assert value["previewRequested"] is False
    assert events == [False]


def test_known_shared_source_status_does_not_reopen_the_database(monkeypatch):
    row = {"camera_id": 7, "kind": "cameras", "source_id": "shared-source", "shared_hls": True}

    def connect():
        pytest.fail("The batch lookup already identified the shared source")

    def call(method, path, **kwargs):
        assert (method, path) == ("GET", "/api/hls/CAMERA/shared-source")

        class Reply:
            def json(self):
                return {"observed": "RUNNING", "ready": True}

        return Reply()

    monkeypatch.setattr(integration.db, "connect", connect)
    monkeypatch.setattr(integration, "call", call)
    assert integration.shared_state(row) == {"status": "RUNNING", "running": True, "error": None}
