"""Focused catalogue regressions without PostgreSQL or remote services."""
from contextlib import contextmanager
from datetime import datetime, timezone
from unittest.mock import Mock

import pytest

import numpy as np

from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import access, checker, integration, main


def test_provider_jpeg_does_not_start_a_second_stream(monkeypatch):
    camera = {"id": 8, "provider": "Уфанет", "stream_url": "https://provider.example/live.m3u8"}
    frame = np.zeros((8, 12, 3), dtype=np.uint8)
    monkeypatch.setattr(integration, "BACKEND", "http://java:8080")
    monkeypatch.setattr(checker.providers, "snapshot_url", lambda camera: "https://provider.example/current.jpg")
    monkeypatch.setattr(checker, "grab_snapshot", lambda url: frame)
    call = Mock(side_effect=AssertionError("JPEG preview must not start Java"))
    monkeypatch.setattr(integration, "call", call)
    result = checker.check_camera(camera)
    assert result["status"] == "ok"
    assert result["resolution"] == "12x8"
    assert result["_frame"] is frame
    call.assert_not_called()


def test_thumbnail_version_tracks_published_file_not_failed_check(tmp_path, monkeypatch):
    thumb = tmp_path / "camera.jpg"
    monkeypatch.setattr(main.db, "thumb_path", lambda camera_id: thumb)
    thumb.write_bytes(b"preview")
    record = {"id": 8, "has_thumb": True, "checked_at": datetime(2026, 11, 24, tzinfo=timezone.utc)}
    first = main._row(record)
    later = main._row({**record, "checked_at": datetime(2026, 11, 25, tzinfo=timezone.utc)})
    assert first["thumb"] == later["thumb"]
    assert first["thumbnail_at"] == later["thumbnail_at"]
    thumb.unlink()
    assert main._row(record)["thumb"] is None


@pytest.mark.parametrize("force", [False, True])
def test_refresh_failure_respects_visibility_policy(monkeypatch, force):
    monkeypatch.setattr(checker, "check_camera", lambda cam, **kwargs: {"id": cam["id"], "status": "error", "last_error": "unavailable", "resolution": None})
    cursor = Mock()
    cursor.fetchone.return_value = {"has_thumb": True}
    connection = Mock()
    connection.execute.return_value = cursor

    @contextmanager
    def connect():
        yield connection

    monkeypatch.setattr(checker.db, "connect", connect)
    monkeypatch.setattr(checker.db, "lock_camera", lambda *args: None)

    assert not checker.check_and_save({"id": 8}, refresh=True, force=force, wait=True)
    assert connection.execute.call_args.args[1]["show_thumb"] is not force


def test_fast_batch_retains_completion_id_and_outcome(monkeypatch):
    monkeypatch.setattr(checker, "progress", {})
    monkeypatch.setattr(checker, "check_and_save", lambda cam, **kwargs: cam["id"] == 8)
    cameras = [{"id": 8}, {"id": 9}]
    connection = Mock()
    connection.execute.return_value.fetchall.return_value = cameras
    @contextmanager
    def connect():
        yield connection
    monkeypatch.setattr(checker.db, "connect", connect)
    run_id = checker._begin(cameras, refresh=True)
    assert checker._locked_run(cameras, workers=2, refresh=True) == {"ok": 1, "failed": 1}
    assert main.check_status() == {"running": False, "mode": "refresh", "run_id": run_id,
                                   "total": 2, "done": 2, "failed": 1, "phase": "retry",
                                   "retry_done": 1, "retry_total": 1}


def test_plain_camera_list_returns_without_reading_live_hls(monkeypatch):
    cursor = Mock()
    cursor.fetchone.return_value = {"n": 1}
    cursor.fetchall.return_value = [{"id": 8, "has_thumb": False}]
    connection = Mock()
    connection.execute.return_value = cursor

    @contextmanager
    def connect():
        yield connection
    monkeypatch.setattr(main.db, "connect", connect)
    lookup = Mock(side_effect=AssertionError("plain catalogue must not wait on Java"))
    monkeypatch.setattr(integration, "catalogue_statuses", lookup)
    result = main.list_cameras(("", []), limit=60, include_cv=False)
    assert result["total"] == 1
    assert result["items"][0]["id"] == 8
    lookup.assert_not_called()


def test_bulk_preview_refresh_includes_failed_cameras_with_module_filter(monkeypatch):
    camera = {"id": 8, "status": "error"}
    cursor = Mock()
    cursor.fetchall.return_value = [camera]
    connection = Mock()
    connection.execute.return_value = cursor

    @contextmanager
    def connect():
        yield connection
    monkeypatch.setattr(main.db, "connect", connect)
    start = Mock(return_value="run-8")
    monkeypatch.setattr(checker, "start", start)
    monkeypatch.setattr(access, "CONTROL_TOKEN", "local-unit-control")
    response = TestClient(main.app).post("/api/refresh_thumbs", params={"module_code": "second-module"},
                                        headers={"Authorization": "Bearer local-unit-control"})
    assert response.status_code == 200
    assert response.json() == {"queued": 1, "run_id": "run-8"}
    select_call, audit_call = connection.execute.call_args_list
    query, arguments = select_call.args
    assert "public.audit_append" in audit_call.args[0]
    assert audit_call.args[1][-1].obj == {"stage": "accepted", "count": 1}
    assert "link.enabled AND link.state = 'ACTIVE'" in query
    assert "status = 'ok'" not in query
    assert arguments == ["second-module"]
    start.assert_called_once_with([camera], refresh=True, force=True)



def test_identical_preview_does_not_advance_version(tmp_path, monkeypatch):
    thumb = tmp_path / "frame.jpg"
    monkeypatch.setattr(checker.db, "thumb_path", lambda _: thumb)
    monkeypatch.setattr(checker, "write_small", Mock())
    old = np.zeros((8, 12, 3), dtype=np.uint8)
    new = np.full_like(old, 150)
    assert checker.save_thumb(8, old)
    version = thumb.stat().st_mtime_ns
    old_content = thumb.read_bytes()
    assert not checker.save_thumb(8, old.copy())
    assert thumb.stat().st_mtime_ns == version
    assert checker.save_thumb(8, new)
    assert thumb.read_bytes() != old_content


def test_explicit_refresh_prefers_existing_live_stream(monkeypatch):
    camera = {"id": 8, "provider": "Уфанет", "stream_url": "https://provider.example/live.m3u8"}
    frame = np.zeros((8, 12, 3), dtype=np.uint8)
    monkeypatch.setattr(integration, "BACKEND", "http://java:8080")
    monkeypatch.setattr(checker, "_ready_hls_frame", Mock(return_value=frame))
    provider = Mock()
    monkeypatch.setattr(checker.providers, "snapshot_url", provider)
    assert checker.check_camera(camera, prefer_live=True)["_frame"] is frame
    provider.assert_not_called()


@pytest.mark.parametrize("unavailable", [False, True])
def test_explicit_refresh_starts_live_snapshot_instead_of_cached_provider_jpeg(monkeypatch, unavailable):
    camera = {"id": 8, "provider": "Уфанет", "stream_url": "https://provider.example/live.m3u8"}
    frame = np.zeros((8, 12, 3), dtype=np.uint8)
    monkeypatch.setattr(integration, "BACKEND", "http://java:8080")
    monkeypatch.setattr(checker, "_ready_hls_frame", Mock(return_value=None))
    monkeypatch.setattr(integration, "network_binding", lambda con, cam: {"remote_id": "remote-8"})
    monkeypatch.setattr(integration, "camera", lambda con, camera_id: camera)
    monkeypatch.setattr(checker.db, "lock_camera", lambda *args: None)
    @contextmanager
    def connect():
        yield Mock()
    monkeypatch.setattr(checker.db, "connect", connect)
    provider = Mock(return_value="https://provider.example/stale.jpg")
    monkeypatch.setattr(checker.providers, "snapshot_url", provider)
    backend = Mock(side_effect=HTTPException(503, "not ready")) if unavailable else Mock(return_value=frame)
    monkeypatch.setattr(checker, "_backend_frame", backend)
    result = checker.check_camera(camera, prefer_live=True)
    if unavailable:
        assert result["status"] == "error" and "_frame" not in result
    else:
        assert result["_frame"] is frame
    backend.assert_called_once_with("remote-8", (3, 65))
    provider.assert_not_called()


def test_hourly_refresh_dispatches_due_cameras_without_hiding_frames(monkeypatch):
    camera = {"id": 8}
    cursor = Mock()
    cursor.fetchall.return_value = [camera]
    connection = Mock()
    connection.execute.return_value = cursor

    @contextmanager
    def connect():
        yield connection

    monkeypatch.setattr(checker.db, "connect", connect)
    start = Mock()
    monkeypatch.setattr(checker, "start", start)
    checker.start_due_previews(3600)
    query, params = connection.execute.call_args.args
    assert "checked_at <= now() - make_interval" in query
    assert params == (3600,)
    start.assert_called_once_with([camera], workers=checker.MAX_CHECKS - 1, refresh=True)


def test_ufanet_recovery_revalidates_provider_cache_but_coalesces_retries(monkeypatch):
    provider = checker.providers
    page = "https://maps.ufanet.ru/ufa"
    monkeypatch.setattr(provider, "_ufanet_cache", {page: (900, {"cam": ("old", "stale")})})
    monkeypatch.setattr(provider.time, "time", lambda: 1000)
    response = Mock()
    response.text = "marker.server = 'new'; marker.number = 'cam'; marker.token = 'fresh';"
    request = Mock(return_value=response)
    monkeypatch.setattr(provider.requests, "get", request)
    assert provider._ufanet_markers(page)["cam"] == ("old", "stale")
    assert provider._ufanet_markers(page, refresh=True)["cam"] == ("new", "fresh")
    assert provider._ufanet_markers(page, refresh=True)["cam"] == ("new", "fresh")
    assert request.call_count == 1



def test_preview_scheduler_runs_without_an_open_catalogue(monkeypatch):
    from threading import Event

    dispatched = Event()
    monkeypatch.setenv("CAMERA_AUTOCHECK", "0")
    monkeypatch.setenv("CAMERA_PREVIEW_INTERVAL_SECONDS", "1")
    monkeypatch.setattr(main.db, "sync_thumbs", lambda: None)

    def start_due(interval):
        if interval == 1:
            dispatched.set()

    monkeypatch.setattr(checker, "start_due_previews", start_due)
    with TestClient(main.app):
        assert dispatched.wait(4)
