from datetime import datetime, timedelta, timezone

from src.maintenance.snapshot_retention import Observation, plan, snapshot_keys

NOW = datetime(2026, 11, 7, tzinfo=timezone.utc)
B = "parktrack-snapshots"
P = "camera-snapshots"


def obs(n, camera, h, *, missing=False, key=None):
    key = key or f"run-{n}"
    variants = {
        v: {"bucket": B, "object_key": f"{P}/{key}/{v}.jpg", "variant": v}
        for v in ("raw", "annotated", "labels")
    }
    if missing:
        variants.pop("labels")
    return Observation(n, camera, NOW - timedelta(hours=h), {"snapshots": variants, "writer": "detector"})


def test_two_latest_complete_per_camera_and_shared_rows():
    entries = [obs(1, 3, 100), obs(2, 3, 50), obs(3, 3, 20),
               obs(4, 3, 100, key="run-1"), obs(5, 4, 70), obs(6, 4, 24)]
    kept, delete, _ = plan(entries, bucket=B, prefix=P, now=NOW)
    assert len(kept) == 4
    assert len(delete) == 1
    assert set(delete[0].observation_ids) == {1, 4}


def test_incomplete_or_unknown_camera_is_never_candidate():
    entries = [obs(1, 1, 100, missing=True), obs(2, None, 100),
               obs(3, 1, 50), obs(4, 1, 30), obs(5, 1, 10)]
    _, delete, incomplete = plan(entries, bucket=B, prefix=P, now=NOW)
    assert incomplete == 2
    assert [g.observation_ids for g in delete] == [(3,)]


def test_recent_snapshot_not_deleted_even_if_not_in_latest_two():
    entries = [obs(1, 2, 0.5), obs(2, 2, 0.2), obs(3, 2, 0.1)]
    _, delete, _ = plan(entries, bucket=B, prefix=P, now=NOW)
    assert not delete


def test_rejects_cross_bucket_partial_and_external_prefix():
    good = obs(1, 2, 3).metadata
    assert snapshot_keys(good, B, P)
    bad = {"snapshots": {k: dict(v) for k, v in good["snapshots"].items()}}
    bad["snapshots"]["raw"]["bucket"] = "other-bucket"
    assert snapshot_keys(bad, B, P) is None
    bad["snapshots"]["raw"]["bucket"] = B
    bad["snapshots"]["raw"]["object_key"] = "elsewhere/abc"
    assert snapshot_keys(bad, B, P) is None


def test_retention_minimum_limits():
    import pytest
    with pytest.raises(ValueError):
        plan([], bucket=B, prefix=P, now=NOW, keep=1)
