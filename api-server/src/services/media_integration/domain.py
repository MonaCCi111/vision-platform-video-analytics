"""Pure integration rules; no HTTP, ORM, FFmpeg or environment access."""
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import urlsplit


class IntegrationError(Exception):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def source_type(source: str) -> str:
    """Validate the explicit source contract, not network reachability.

    Hostnames are unrestricted. Validate supported protocols and URL syntax.
    """
    try:
        value = urlsplit(source)
        port = value.port
        if (not value.hostname or value.fragment or any(c.isspace() for c in source)
                or any(ord(c) < 32 for c in source) or "\\" in source):
            raise ValueError()
    except ValueError:
        raise IntegrationError("INVALID_SOURCE") from None
    if value.scheme == "rtsp":
        return "RTSP"
    if value.scheme in ("http", "https") and value.path.lower().endswith(".m3u8"):
        if value.username or value.password:
            raise IntegrationError("HTTP_CREDENTIALS_NOT_SUPPORTED")
        return "HLS"
    raise IntegrationError("UNSUPPORTED_SOURCE")


@dataclass(frozen=True)
class CollectionRequest:
    kind: str
    duration_seconds: int
    interval_seconds: int | None
    starts_at: datetime
    ends_at: datetime | None = None

    def validate(self, max_recording_seconds: int):
        if self.kind not in ("JPEG", "MP4"):
            raise IntegrationError("INVALID_CAPTURE_KIND")
        if self.kind == "JPEG" and self.duration_seconds != 0:
            raise IntegrationError("INVALID_DURATION")
        if self.kind == "MP4" and not 1 <= self.duration_seconds <= max_recording_seconds:
            raise IntegrationError("INVALID_DURATION")
        if self.interval_seconds is not None and (
                not 1 <= self.interval_seconds <= 31536000 or self.interval_seconds <= self.duration_seconds):
            raise IntegrationError("INVALID_INTERVAL")
        if self.starts_at.tzinfo is None or (self.ends_at and self.ends_at.tzinfo is None):
            raise IntegrationError("TIMEZONE_REQUIRED")
        lower = datetime(2000, 1, 1, tzinfo=timezone.utc)
        upper = datetime(2100, 1, 1, tzinfo=timezone.utc)
        if not lower <= self.starts_at < upper or (self.ends_at and self.ends_at > upper):
            raise IntegrationError("INVALID_TIME_RANGE")
        if self.ends_at and (self.interval_seconds is None or self.ends_at <= self.starts_at):
            raise IntegrationError("INVALID_END_TIME")


def is_stale(checked_at: datetime | None, now: datetime, max_age_seconds: int = 60) -> bool:
    if checked_at is None:
        return True
    return (now - checked_at).total_seconds() > max_age_seconds


def safe_error(error: Exception) -> str:
    # Do not forward remote messages, source addresses, tokens or tracebacks.
    if isinstance(error, IntegrationError):
        return error.code
    if rejected_request(error):
        return "MEDIA_REQUEST_REJECTED"
    return "MEDIA_UNAVAILABLE"


def rejected_request(error: Exception) -> bool:
    # SDK error status is structured; never use its remote text in a response.
    # Auth, capacity, conflict and transport errors remain retryable.
    return getattr(error, "status", None) in (400, 404, 415, 422)


def iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
