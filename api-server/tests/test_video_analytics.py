"""Integration checks with an isolated PostgreSQL and the real registry lifecycle."""
import base64
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from src.routers.video_analytics import router
from test_registry_media_merge import context


@pytest.fixture
def video_context(context, monkeypatch):
    client, db, user = context
    monkeypatch.setenv("MEDIA_INTEGRATION_ENABLED", "false")
    client.app.include_router(router, prefix="/api/v1")
    user.user_id = db.execute(text("""INSERT INTO users(full_name,email,hashed_password)
        VALUES ('Admin','video-test@example.com','unused') RETURNING user_id""")).scalar_one()
    db.execute(text("UPDATE camera_registry.cameras SET city='Москва' WHERE id=10001"))
    return client, db, user


ROOT = "/api/v1/video-analytics"
CAMERA = f"{ROOT}/cameras/10001"
ZONE = {"name": "Парковка", "x1": 0.1, "y1": 0.2, "x2": 0.5, "y2": 0.8,
        "axis": "vertical", "gate": 0.5, "capacity": 4}


def test_observation_reuses_registry_and_preserves_run_history(video_context):
    client, db, user = video_context
    assert client.post(f"{CAMERA}/runs", json={"kind": "analysis"}).status_code == 409
    assert client.put(CAMERA, json={"zones": [ZONE, ZONE]}).status_code == 422
    client.put(CAMERA, json={"zones": [ZONE]}).raise_for_status()
    assert client.get(CAMERA).json()["config"]["zones"][0]["capacity"] == 4

    request = {"kind": "analysis"}
    run_id = client.post(f"{CAMERA}/runs", json=request).json()["id"]
    assert client.post(f"{CAMERA}/runs", json=request).json()["id"] == run_id
    assert client.post(f"{ROOT}/worker/claim").status_code == 403
    user._authenticated_via_api_token = True
    job = client.post(f"{ROOT}/worker/claim").json()
    assert job["id"] == run_id and job["source"] == "rtsp://new-camera/live"
    assert client.get(CAMERA).status_code == 403
    completion = {
        "jpeg": base64.b64encode(b"\xff\xd8image\xff\xd9").decode("ascii"),
        "result": {"frames": 60, "expected_frames": 60, "zones": [
            {"name": "Парковка", "entries": 1, "exits": 0, "occupied": 2, "free": 2,
             "events": [{"second": 1.0, "direction": "in"}]},
        ]},
    }
    assert client.put(f"{ROOT}/worker/runs/{run_id}", json=completion).status_code == 204
    assert client.put(f"{ROOT}/worker/runs/{run_id}", json=completion).status_code == 204
    user._authenticated_via_api_token = False
    assert client.get(f"{CAMERA}/frame").headers["content-type"] == "image/jpeg"
    now = datetime.now(timezone.utc)
    params = {"start": (now - timedelta(days=1)).isoformat(), "end": (now + timedelta(days=1)).isoformat(),
              "camera_id": 10001, "city": "Москва"}
    dashboard = client.get(f"{ROOT}/dashboard", params=params).json()
    assert dashboard["totals"] == {"completed": 1, "failed": 0, "frames": 60}
    assert dashboard["parking"] == {"cameras": 1, "occupied": 2, "free": 2}
    assert dashboard["daily"][0]["entries"] == 1

    db.execute(text("UPDATE camera_registry.cameras SET stream_url='rtsp://replacement/live' WHERE id=10001"))
    assert client.get(CAMERA).json()["needs_review"]
    assert client.get(f"{CAMERA}/frame").status_code == 404
    assert client.post(f"{CAMERA}/runs", json=request).status_code == 409
    assert client.get(f"{ROOT}/runs/{run_id}").json()["status"] == "done"
