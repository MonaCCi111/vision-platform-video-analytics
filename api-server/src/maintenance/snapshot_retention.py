"""Pure retention planner. No I/O and no deletion."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
from typing import Any, Iterable

VARIANTS = ("raw", "annotated", "labels")


@dataclass(frozen=True)
class Observation:
    observation_id: int
    camera_id: int | None
    observed_at: datetime
    metadata: dict[str, Any] | None


@dataclass(frozen=True)
class Group:
    camera_id: int
    keys: tuple[str, str, str]
    observed_at: datetime
    observation_ids: tuple[int, ...]


def snapshot_keys(metadata: Any, bucket: str, prefix: str) -> tuple[str, str, str] | None:
    """Only accept a complete, unambiguous set in our own bucket and prefix."""
    if not isinstance(metadata, dict) or not isinstance(metadata.get("snapshots"), dict):
        return None
    snapshots = metadata["snapshots"]
    keys = []
    for variant in VARIANTS:
        ref = snapshots.get(variant)
        if not isinstance(ref, dict) or ref.get("bucket") != bucket:
            return None
        key = ref.get("object_key") or ref.get("key")
        if (not isinstance(key, str) or not key.startswith(prefix.rstrip("/") + "/")
                or ref.get("variant", variant) != variant):
            return None
        keys.append(key)
    if len(set(keys)) != 3:
        return None
    return tuple(keys)  # type: ignore[return-value]


def plan(observations: Iterable[Observation], *, bucket: str, prefix: str,
         now: datetime, keep: int = 2, min_age: timedelta = timedelta(hours=2), strict_keep: bool = False
         ) -> tuple[list[Group], list[Group], int]:
    if keep < 2 or min_age < timedelta(hours=1):
        raise ValueError("keep >= 2 and min_age >= 1 hour required")
    records = list(observations)
    groups: dict[tuple[int, tuple[str, str, str]], list[Observation]] = {}
    incomplete = 0
    for obs in records:
        if obs.camera_id is None:
            incomplete += 1
            continue
        keys = snapshot_keys(obs.metadata, bucket, prefix)
        if keys is None:
            incomplete += 1
            continue
        groups.setdefault((obs.camera_id, keys), []).append(obs)
    by_camera: dict[int, list[Group]] = {}
    for (camera, keys), members in groups.items():
        group = Group(camera, keys, max(m.observed_at for m in members),
                      tuple(m.observation_id for m in members))
        by_camera.setdefault(camera, []).append(group)
    retained, candidates = [], []
    now = now.astimezone(timezone.utc)
    for _, camera_groups in sorted(by_camera.items()):
        camera_groups.sort(key=lambda g: (g.observed_at, max(g.observation_ids)), reverse=True)
        retained.extend(camera_groups[:keep])
        for group in camera_groups[keep:]:
            at = group.observed_at if group.observed_at.tzinfo else group.observed_at.replace(tzinfo=timezone.utc)
            if strict_keep or now - at.astimezone(timezone.utc) >= min_age:
                candidates.append(group)
            else:
                retained.append(group)
    return retained, candidates, incomplete
