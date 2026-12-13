from dataclasses import dataclass
import os
from urllib.parse import urlsplit


@dataclass(frozen=True)
class MediaSettings:
    enabled: bool
    control_url: str
    stream_url: str
    token: str | None
    max_recording_seconds: int = 300

    @classmethod
    def from_env(cls):
        return cls(
            os.getenv("MEDIA_INTEGRATION_ENABLED", "false").lower() == "true",
            os.getenv("MEDIA_CONTROL_BASE_URL", "http://127.0.0.1:8080").rstrip("/"),
            os.getenv("MEDIA_STREAM_BASE_URL", "http://127.0.0.1:8080").rstrip("/"),
            os.getenv("MEDIA_SERVICE_TOKEN") or None,
            int(os.getenv("MEDIA_MAX_RECORDING_SECONDS", "300")),
        )

    def validate(self):
        for address in (self.control_url, self.stream_url):
            value = urlsplit(address)
            if (value.scheme not in ("http", "https") or not value.hostname
                    or value.username or value.password or value.query or value.fragment
                    or value.path not in ("", "/")):
                raise ValueError("Invalid media service base URL")
        if self.max_recording_seconds < 1:
            raise ValueError("Invalid recording limit")

    def client(self, *, timeout: float = 5, retries: int = 1):
        self.validate()
        # Optional dependency: importing ParkTrack with the feature off needs no SDK.
        from parktrack_media import MediaClient
        return MediaClient(self.control_url, service_token=self.token, timeout=timeout, retries=retries)
