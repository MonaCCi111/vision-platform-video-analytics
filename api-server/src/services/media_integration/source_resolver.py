"""Registry is the sole provider resolver. Call only with detached binding snapshots."""
import os
from datetime import timedelta
import requests
from .domain import IntegrationError, source_type


SOURCE_RETRY_CODES = {"STREAM_START_TIMEOUT", "STREAM_EXITED", "HLS_START_FAILED"}


def recovering_source(row):
    return row.get("observed") == "RETRY_WAIT" and row.get("error_code") in SOURCE_RETRY_CODES


def source_refresh_due(row, now):
    checked = row.get("source_checked_at")
    delay = timedelta(seconds=60 if recovering_source(row) else 300)
    return not row.get("resolved_source") or not checked or now - checked >= delay


class SourceResolver:
    def resolve(self, row, now):
        if row.get("origin_scope") != "REGISTRY" or not row.get("registry_current"):
            return row.get("resolved_source") or row["source"]
        if not source_refresh_due(row, now):
            return row["resolved_source"]
        base = os.environ.get("CAMERA_REGISTRY_INTERNAL_URL", "http://camera-registry:8537").rstrip("/")
        token = os.environ.get("CAMERA_REGISTRY_TOKEN") or os.environ.get("MEDIA_SERVICE_TOKEN", "")
        try:
            response = requests.get(f"{base}/api/integrations/cameras/{row['origin_camera_id']}/resolved-source",
                                    params={"refresh": "true"} if recovering_source(row) else None,
                                    headers={"Authorization": "Bearer " + token}, timeout=(3, 35), allow_redirects=False)
            if response.status_code != 200:
                raise IntegrationError("SOURCE_RESOLUTION_UNAVAILABLE")
            value = response.json()
            if value["configured_source"] != row["source"]:
                raise IntegrationError("SOURCE_REVISION_CHANGED")
            source_type(value["url"])
            return value["url"]
        except IntegrationError:
            raise
        except (requests.RequestException, KeyError, ValueError):
            raise IntegrationError("SOURCE_RESOLUTION_UNAVAILABLE") from None
