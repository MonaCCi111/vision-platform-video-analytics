"""Main keeps direct input contracts while managed Java remains explicit."""
import os
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

os.environ.setdefault("DATABASE_URL", "sqlite://")
from src.services.media_integration.config import MediaSettings
from src.services.media_integration.domain import IntegrationError
from src.services.media_integration.service import on_created


@pytest.mark.parametrize(("source", "kind"), [
    ("/media/demo-parking.mp4", None),
    ("https://camera.example/current.jpg", None),
    ("rtsp://camera.example/live", "RTSP"),
    ("https://camera.example/index.m3u8", "HLS"),
])
def test_java_disabled_preserves_main_direct_sources(source, kind):
    camera = SimpleNamespace(camera_id=7, title="Main camera", source=source, latitude=55,
                             longitude=37, address="Test", image_width=1920, image_height=1080)
    db = MagicMock()
    db.execute.return_value.scalar_one.return_value = 42
    settings = MediaSettings(False, "http://java:8080", "http://java:8080", None)
    on_created(db, camera, settings)
    if kind is None:
        db.execute.assert_not_called()
    else:
        metadata = db.execute.call_args_list[1].args[1]
        assert metadata["kind"] == kind and metadata["id"] == 42
        assert "camera_registry.create_camera" in str(db.execute.call_args_list[0].args[0])


@pytest.mark.parametrize("source", ["/media/demo-parking.mp4", "https://camera.example/current.jpg"])
def test_managed_java_still_rejects_unsupported_sources_before_writing(source):
    db = MagicMock()
    with pytest.raises(IntegrationError):
        on_created(db, SimpleNamespace(source=source),
                   MediaSettings(True, "http://java:8080", "http://java:8080", None))
    db.execute.assert_not_called()


@pytest.mark.parametrize("analysis", [False, True])
def test_per_camera_read_preserves_configured_source_and_offers_analysis_view(monkeypatch, analysis):
    from datetime import datetime, timezone
    from src.routers import cameras
    camera = SimpleNamespace(camera_id=7, title="Network", address="Test", source="rtsp://original/live",
        image_width=1920, image_height=1080, calib=None, latitude=55, longitude=37,
        partner_id=None, created_by_user_id=1, is_active=True, last_snapshot_at=None,
        created_at=datetime.now(timezone.utc), updated_at=datetime.now(timezone.utc))
    monkeypatch.setattr(cameras, "_get_camera_or_404", lambda db, identifier: camera)
    monkeypatch.setattr(cameras, "_ensure_camera_visible", lambda *args: None)
    resolver = MagicMock(return_value="http://java-media:8080/streams/cameras/shared/index.m3u8")
    monkeypatch.setattr(cameras.media_service, "resolve_live_source", resolver)
    result = cameras.get_camera(7, SimpleNamespace(), MagicMock(),
                                source_view="analysis" if analysis else "configured")
    assert result.source == (resolver.return_value if analysis else camera.source)
    assert camera.source == "rtsp://original/live"
    assert resolver.call_count == int(analysis)


def test_per_camera_analysis_waits_for_shared_source(monkeypatch):
    from fastapi import HTTPException
    from src.routers import cameras
    monkeypatch.setattr(cameras, "_get_camera_or_404", lambda *args: SimpleNamespace())
    monkeypatch.setattr(cameras, "_ensure_camera_visible", lambda *args: None)
    monkeypatch.setattr(cameras, "_serialize", lambda *args: None)
    monkeypatch.setattr(cameras.media_service, "resolve_live_source", lambda *args: None)
    with pytest.raises(HTTPException) as caught:
        cameras.get_camera(7, SimpleNamespace(), MagicMock(), source_view="analysis")
    assert caught.value.status_code == 503



@pytest.mark.parametrize(("observed", "ready", "expected"), [
    ("RUNNING", True, True),
    ("RUNNING", False, False),
    ("RETRY_WAIT", True, False),
])
def test_live_source_uses_java_instead_of_stale_worker_checkpoint(monkeypatch, observed, ready, expected):
    from uuid import uuid4
    from src.services.media_integration import service

    identifier = str(uuid4())
    binding = SimpleNamespace(managed=True, remote_id=identifier, observed="UNKNOWN", checked_at=None)
    monkeypatch.setattr(service, "binding_for", lambda _db, _camera_id: binding)
    db = MagicMock()
    client = MagicMock()

    def readiness(source_id):
        assert source_id == identifier
        db.rollback.assert_called_once_with()
        return {"observed": observed, "ready": ready}

    client.hls_status.side_effect = readiness
    settings = SimpleNamespace(enabled=True, stream_url="http://java:8080", client=MagicMock(return_value=client))
    camera = SimpleNamespace(source="rtsp://origin/live", camera_id=7, is_active=True)
    result = service.resolve_live_source(db, camera, settings)
    assert result == (f"http://java:8080/streams/cameras/{identifier}/index.m3u8" if expected else None)
    settings.client.assert_called_once_with(timeout=2, retries=0)
