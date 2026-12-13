"""On-demand camera readers: drain streams continuously and retain only the latest JPEG."""
from __future__ import annotations

import atexit
import os
import threading
import time
from datetime import datetime, timezone

import cv2
import numpy as np
import requests


class SnapshotUnavailable(RuntimeError):
    pass


class CameraReader:
    def __init__(self, source: str):
        self.source = source.strip()
        self.condition = threading.Condition()
        self.stopped = threading.Event()
        self.last_access = time.monotonic()
        self.frame = None
        self.frame_at = 0.0
        self.thread = threading.Thread(target=self._run, daemon=True, name="camera-preview")
        self.thread.start()

    def _publish(self, frame):
        ok, jpeg = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 92])
        if ok:
            with self.condition:
                self.frame = (jpeg.tobytes(), datetime.now(timezone.utc).isoformat())
                self.frame_at = time.monotonic()
                self.condition.notify_all()

    def _active(self):
        return not self.stopped.is_set() and time.monotonic() - self.last_access < 30

    def _run(self):
        try:
            while self._active():
                cap = None
                try:
                    source = int(self.source) if self.source.isdigit() else self.source
                    if self.source.lower().split("?")[0].endswith((".jpg", ".jpeg", ".png")) and self.source.startswith(("http://", "https://")):
                        with requests.get(self.source, timeout=(3, 3), headers={"Cache-Control": "no-cache"}) as response:
                            response.raise_for_status()
                            frame = cv2.imdecode(np.frombuffer(response.content, np.uint8), cv2.IMREAD_COLOR)
                            if frame is not None:
                                self._publish(frame)
                        self.stopped.wait(0.5)
                        continue
                    is_file = isinstance(source, str) and os.path.isfile(source)
                    if isinstance(source, int) or is_file:
                        cap = cv2.VideoCapture(source)
                    else:
                        # Public HLS cameras often use long (6-8s) segments; short open/read
                        # timeouts make the reader restart before the first frame arrives.
                        cap = cv2.VideoCapture(source, cv2.CAP_FFMPEG, [
                            cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, 10000,
                            cv2.CAP_PROP_READ_TIMEOUT_MSEC, 10000,
                        ])
                    cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
                    fps = cap.get(cv2.CAP_PROP_FPS)
                    file_gap = 1 / (fps if 0 < fps <= 120 else 25)
                    last_encoded = 0.0
                    while self._active() and cap.isOpened():
                        started = time.monotonic()
                        ok, frame = cap.read()
                        if not ok or frame is None:
                            if is_file:
                                cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                            break
                        # Drain every incoming frame; encode at most 5 FPS, never queue old frames.
                        if started - last_encoded >= 0.2:
                            self._publish(frame)
                            last_encoded = started
                        if is_file:
                            self.stopped.wait(max(0, file_gap - (time.monotonic() - started)))
                except (cv2.error, requests.RequestException, OSError, ValueError):
                    pass
                finally:
                    if cap is not None:
                        cap.release()
                self.stopped.wait(0.25)
        finally:
            self.stopped.set()
            with self.condition:
                self.condition.notify_all()

    def latest(self, timeout=10.0):
        deadline = time.monotonic() + timeout
        with self.condition:
            self.last_access = time.monotonic()
            while not self.stopped.is_set():
                if self.frame is not None and time.monotonic() - self.frame_at <= 5:
                    return self.frame
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self.condition.wait(remaining)
        raise SnapshotUnavailable("Camera did not provide a fresh frame")


_lock = threading.Lock()
_readers: dict[int, CameraReader] = {}


def get_snapshot(camera_id: int, source: str):
    with _lock:
        for key, reader in list(_readers.items()):
            if reader.stopped.is_set():
                del _readers[key]
        reader = _readers.get(camera_id)
        if reader is None or reader.source != source.strip():
            if reader is not None:
                reader.stopped.set()
                _readers.pop(camera_id, None)
            if len(_readers) >= 16:
                oldest_id, oldest = min(_readers.items(), key=lambda item: item[1].last_access)
                if time.monotonic() - oldest.last_access < 5:
                    raise SnapshotUnavailable("Too many active camera previews")
                oldest.stopped.set()
                del _readers[oldest_id]
            reader = CameraReader(source)
            _readers[camera_id] = reader
        reader.last_access = time.monotonic()
    return reader.latest()


def invalidate_camera(camera_id: int):
    with _lock:
        reader = _readers.pop(camera_id, None)
        if reader is not None:
            reader.stopped.set()


@atexit.register
def close_readers():
    with _lock:
        for reader in _readers.values():
            reader.stopped.set()
        _readers.clear()
