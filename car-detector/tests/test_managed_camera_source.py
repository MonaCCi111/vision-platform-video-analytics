"""Per-camera scheduling keeps its ID and asks API for the analysis source."""
import importlib.util
from pathlib import Path
from unittest.mock import MagicMock

import pytest

spec = importlib.util.spec_from_file_location("detector_media_api_client",
    Path(__file__).resolve().parents[1] / "detection" / "api_client.py")
client = importlib.util.module_from_spec(spec)
spec.loader.exec_module(client)


def test_independent_camera_fetch_requests_analysis_source():
    session = MagicMock()
    camera = {"camera_id": 7, "is_active": True, "source": "http://java/shared/index.m3u8"}
    session.get.return_value.json.return_value = camera
    assert client.fetch_camera_by_id(session, "http://api/api/v1", 7) == camera
    session.get.assert_called_once_with("http://api/api/v1/cameras/7",
        params={"source_view": "analysis"}, timeout=5.0)


@pytest.mark.parametrize("camera", [
    {"camera_id": 8, "is_active": True}, {"camera_id": 7, "is_active": False},
])
def test_independent_camera_fetch_rejects_wrong_or_inactive_camera(camera):
    session = MagicMock()
    session.get.return_value.json.return_value = camera
    with pytest.raises(RuntimeError):
        client.fetch_camera_by_id(session, "http://api/api/v1", 7)
