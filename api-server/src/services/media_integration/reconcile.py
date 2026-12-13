"""Restart-safe orchestration. Every network call happens outside a DB transaction."""
from datetime import datetime
from typing import Protocol, Callable, Any
from .domain import iso, safe_error, rejected_request
from .source_resolver import SOURCE_RETRY_CODES, source_refresh_due

KNOWN_HLS_ERRORS = SOURCE_RETRY_CODES | {"STREAM_CAPACITY_REACHED"}


class Checkpoints(Protocol):
    def binding(self, identifier: str, **values): ...
    def job(self, identifier: str, **values): ...


class Reconciler:
    def __init__(self, client: Any, checkpoints: Checkpoints, now: Callable[[], datetime], resolver=None):
        self.client, self.checkpoints, self.now = client, checkpoints, now
        self.resolver = resolver

    def binding(self, row: dict) -> str | None:
        identifier = row["id"]
        try:
            remote_id = row.get("remote_id")
            tracks_preview = "preview_desired" in row or (
                row.get("origin_scope") == "REGISTRY" and not row.get("registry_current")
            )
            preview = f"registry.{row['origin_camera_id']}.preview"
            # Cancelling an existing subscription must also work if provider resolution fails.
            if remote_id and tracks_preview and not row.get("preview_desired"):
                self.client.unbind_hls(remote_id, preview)

            now = self.now()
            source = self.resolver.resolve(row, now) if self.resolver else row["source"]
            provision_source = row.get("resolved_source") or source
            if not remote_id:
                if self.resolver and not row.get("resolved_source"):
                    self.checkpoints.binding(identifier, resolved_source=provision_source)
                remote = self.client.create_camera(
                    f"ParkTrack camera {row['origin_camera_id']}", row["source_type"], provision_source,
                    capture_input="SHARED_HLS", idempotency_key=f"pt.camera.{identifier}")
                remote_id = remote["id"]
                self.checkpoints.binding(identifier, remote_id=remote_id)
            if self.resolver:
                if (row.get("remote_id") and row.get("resolved_source") != source) or (not row.get("remote_id") and provision_source != source):
                    self.client.refresh_camera_access(remote_id, source)
                if source_refresh_due(row, now):
                    self.checkpoints.binding(identifier, resolved_source=source, source_checked_at=self.now())
            if tracks_preview and row.get("preview_desired"):
                self.client.bind_hls(remote_id, preview)
            consumer = f"parktrack.{identifier}.inference"
            if row["inference_desired"] and (row.get("camera_id") is not None or row.get("registry_current")):
                state = self.client.bind_hls(remote_id, consumer)
            else:
                state = self.client.unbind_hls(remote_id, consumer)
            if state and state.get("observed")=="RUNNING" and "ready" not in state:
                state=self.client.hls_status(remote_id)
            observed = state["observed"] if state else "STOPPED"
            if observed == "RUNNING" and not state.get("ready", False):
                observed = "STARTING"
            upstream_error = state.get("errorCode") if state else None
            error_code = upstream_error if upstream_error in KNOWN_HLS_ERRORS else ("HLS_UNAVAILABLE" if upstream_error else None)
            self.checkpoints.binding(identifier, observed=observed, error_code=error_code, checked_at=self.now())
            return remote_id
        except Exception as error:
            self.checkpoints.binding(identifier, observed="UNKNOWN", error_code=safe_error(error))
            return None

    def job(self, row: dict, remote_camera_id: str):
        identifier = row["id"]
        if row.get("export_status") in ("PENDING", "QUEUED", "RUNNING", "UNKNOWN"):
            self.export(row)
        if (row.get("observed") in ("SUCCEEDED", "FAILED", "CANCELLED", "STOPPED", "COMPLETED")
                and row.get("running_status") not in ("QUEUED", "RUNNING", "CANCELLING", "FINALIZING")):
            return
        try:
            if not row.get("submission_started") and row["desired"] == "STOPPED":
                self.checkpoints.job(identifier, observed="STOPPED", error_code=None, checked_at=self.now())
                return
            if not row.get("submission_started") and row["desired"] == "PAUSED":
                self.checkpoints.job(identifier, observed="PAUSED", error_code=None, checked_at=self.now())
                return
            collection_id = row.get("collection_id")
            if not collection_id:
                collection = self.client.create_collection(
                    f"ParkTrack {row['kind']} {identifier}", idempotency_key=f"pt.collection.{identifier}")
                collection_id = collection["id"]
                self.checkpoints.job(identifier, collection_id=collection_id)
            remote_id = row.get("remote_id")
            scheduled = row["interval_seconds"] is not None
            if not remote_id:
                # Persist uncertainty before HTTP. Following a lost response, replay
                # the identical create even if a stop arrived, then stop that ID.
                self.checkpoints.job(identifier, submission_started=True)
                if scheduled:
                    remote = self.client.create_plan(
                        remote_camera_id, collection_id, interval_seconds=row["interval_seconds"],
                        duration_seconds=row["duration_seconds"], starts_at=iso(row["starts_at"]),
                        ends_at=iso(row["ends_at"]) if row.get("ends_at") else None,
                        idempotency_key=f"pt.plan.{identifier}")
                else:
                    remote = self.client.capture(
                        remote_camera_id, collection_id, idempotency_key=f"pt.capture.{identifier}",
                        duration_seconds=row["duration_seconds"] if row["kind"] == "MP4" else None)
                remote_id = remote["id"]
                self.checkpoints.job(identifier, remote_id=remote_id)
            # Read actual state after replay: a cached provisioning result is historical.
            remote = self.client.plan(remote_id) if scheduled else self.client.capture_status(remote_id)
            if scheduled:
                target = row["desired"]
                if remote["status"] not in ("STOPPED", "COMPLETED") and remote["status"] != target:
                    action = {"ACTIVE": "resume", "PAUSED": "pause", "STOPPED": "stop"}[target]
                    remote = self.client.control_plan(remote_id, action, remote["version"])
            elif row["desired"] == "STOPPED" and (
                    remote["status"] == "QUEUED" or (row["kind"] == "MP4" and remote["status"] == "RUNNING")):
                remote = self.client.cancel_capture(remote_id)
            running_status = remote["status"] if not scheduled else None
            if scheduled:
                batch = self.client.status_batch(plans=[remote_id])
                current = next((value for value in batch["plans"] if value["id"] == remote_id), None)
                if current is None:
                    raise ValueError("Plan status missing")
                remote = current
                active = next((value for value in batch["activePlanRuns"] if value["planId"] == remote_id), None)
                running_status = active["status"] if active else None
            self.checkpoints.job(identifier, running_status=running_status)
            self.checkpoints.job(identifier, observed=remote["status"],
                                 error_code=remote.get("errorCode"), checked_at=self.now())
        except Exception as error:
            self.checkpoints.job(identifier, observed="FAILED" if rejected_request(error) else "UNKNOWN", error_code=safe_error(error))

    def export(self, row):
        if not row.get("collection_id"):
            return
        try:
            identifier = row.get("export_id")
            if not identifier:
                result = self.client.create_export(collection_id=row["collection_id"],
                    idempotency_key=f"pt.export.{row['export_request_id']}", to_time=iso(row["export_until"]))
                identifier = result["id"]
                self.checkpoints.job(row["id"], export_id=identifier)
            result = self.client.export_status(identifier)
            self.checkpoints.job(row["id"], export_status=result["status"], export_error=None)
        except Exception as error:
            self.checkpoints.job(row["id"], export_status="FAILED" if rejected_request(error) else "UNKNOWN", export_error=safe_error(error))
