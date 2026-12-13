"""Run bounded previews and zone recognition using the platform's OpenVINO model."""
import base64
import logging
import os
from dataclasses import dataclass
from math import hypot
from pathlib import Path
from statistics import median
import subprocess
from tempfile import TemporaryDirectory
import time

import cv2
from openvino import Core
import requests

from pipeline import restore_boxes_to_original_frame, run_openvino_inference_on_frame

MODEL = Path(__file__).parent / "best_openvino_model" / "best.xml"
FPS = 3
WINDOW_FRAMES = 60
LOGGER = logging.getLogger(__name__)


class CaptureError(Exception):
    pass


@dataclass
class Track:
    x: float
    y: float
    frame: int
    side: int = 0


class ZoneCounter:
    def __init__(self, config):
        self.config = config
        self.tracks = []
        self.events = []
        self.counts = []

    def update(self, boxes, width, height, index):
        # The bottom centre follows a vehicle's contact point with the road.
        points = [((box[0] + box[2]) / (2 * width), box[3] / height) for box in boxes]
        self.counts.append(len(points))
        self.tracks = [track for track in self.tracks if index - track.frame <= 3]
        distances = []
        for track_index, track in enumerate(self.tracks):
            for point_index, (x, y) in enumerate(points):
                distance = hypot(track.x - x, track.y - y)
                if distance <= min(0.20, 0.09 * (index - track.frame)):
                    distances.append((distance, track_index, point_index))
        used_tracks = set()
        used_points = set()
        for _, track_index, point_index in sorted(distances):
            if track_index in used_tracks or point_index in used_points:
                continue
            used_tracks.add(track_index)
            used_points.add(point_index)
            self.move(self.tracks[track_index], *points[point_index], index)
        for point_index, (x, y) in enumerate(points):
            if point_index not in used_points:
                track = Track(x, y, index)
                self.move(track, x, y, index)
                self.tracks.append(track)

    def move(self, track, x, y, index):
        delta = (x if self.config["axis"] == "vertical" else y) - self.config["gate"]
        side = -1 if delta < -0.02 else 1 if delta > 0.02 else 0
        if side and track.side and side != track.side:
            entering = (side > 0) != self.config["reverse"]
            self.events.append({"second": round(index / FPS, 2), "direction": "in" if entering else "out"})
        if side:
            track.side = side
        track.x, track.y, track.frame = x, y, index

    def result(self):
        capacity = self.config["capacity"]
        occupied = None if capacity is None else min(capacity, int(median(self.counts[-9:])))
        entries = sum(event["direction"] == "in" for event in self.events)
        return {
            "name": self.config["name"], "entries": entries, "exits": len(self.events) - entries,
            "occupied": occupied, "free": None if capacity is None else capacity - occupied,
            "events": self.events,
        }


def capture(source, directory, frames):
    # Allow network video and HLS segment protocols, without local-file access from playlists.
    args = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-rw_timeout", "8000000",
            "-protocol_whitelist", "http,https,tcp,tls,rtp,udp,crypto,httpproxy"]
    if source.startswith("rtsp:"):
        args += ["-rtsp_transport", "tcp"]
    filters = "scale='min(960,iw)':-2"
    if frames > 1:
        filters = f"fps={FPS}," + filters
    args += ["-i", source, "-an", "-sn", "-dn", "-vf", filters, "-frames:v", str(frames),
             "-threads", "1", "-q:v", "4", str(directory / "%03d.jpg")]
    try:
        subprocess.run(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=48, check=False)
    except subprocess.TimeoutExpired:
        pass
    return sorted(directory.glob("*.jpg"))


def recognize(frame, counter, index, compiled):
    height, width = frame.shape[:2]
    region = counter.config
    x1, x2 = round(region["x1"] * width), round(region["x2"] * width)
    y1, y2 = round(region["y1"] * height), round(region["y2"] * height)
    crop = frame[y1:y2, x1:x2]
    boxes, _, _, _, ratio, pad_x, pad_y = run_openvino_inference_on_frame(
        crop, MODEL, "CPU", 640, 0.30, True, compiled_model=compiled)
    boxes = restore_boxes_to_original_frame(boxes, ratio, pad_x, pad_y, x2 - x1, y2 - y1)
    counter.update(boxes, x2 - x1, y2 - y1, index)


def process(job, get_model):
    is_preview = job["kind"] == "preview"
    with TemporaryDirectory(prefix="veta-video-") as temp:
        frames = capture(job["source"], Path(temp), 1 if is_preview else WINDOW_FRAMES)
        if not frames:
            raise CaptureError("SOURCE_UNAVAILABLE")
        if is_preview:
            jpeg = frames[-1].read_bytes()
            return {"jpeg": base64.b64encode(jpeg).decode("ascii")}

        if len(frames) < 40:
            raise CaptureError("INSUFFICIENT_VIDEO")
        counters = [ZoneCounter(zone) for zone in job["config"]["zones"]]
        compiled = get_model()
        processed = 0
        last_frame = None
        for index, path in enumerate(frames):
            image = cv2.imread(str(path))
            if image is None:
                continue
            for counter in counters:
                recognize(image, counter, index, compiled)
            last_frame = path
            processed += 1
        if processed < 40:
            raise CaptureError("INSUFFICIENT_VIDEO")
        return {
            "jpeg": base64.b64encode(last_frame.read_bytes()).decode("ascii"),
            "result": {"frames": processed, "expected_frames": WINDOW_FRAMES,
                       "zones": [counter.result() for counter in counters]},
        }


def run():
    base = os.environ.get("API_URL", "http://api:8000/api/v1").rstrip("/") + "/video-analytics/worker"
    token = os.environ["API_TOKEN"]
    compiled = None

    def get_model():
        nonlocal compiled
        if compiled is None:
            compiled = Core().compile_model(str(MODEL), "CPU", {"INFERENCE_NUM_THREADS": "2"})
        return compiled

    with requests.Session() as session:
        session.headers["Authorization"] = "Bearer " + token
        while True:
            try:
                reply = session.post(base + "/claim", timeout=8)
                reply.raise_for_status()
                job = reply.json()
            except requests.RequestException:
                LOGGER.warning("API видеоаналитики временно недоступен")
                time.sleep(8)
                continue
            if job is None:
                time.sleep(2)
                continue
            try:
                outcome = process(job, get_model)
            except CaptureError as exc:
                outcome = {"error": str(exc)}
            except Exception:
                LOGGER.error("Задание %s завершилось ошибкой обработки", job["id"])
                outcome = {"error": "PROCESSING_FAILED"}
            for attempt in range(3):
                try:
                    reply = session.put(base + "/runs/" + job["id"], json=outcome, timeout=8)
                    reply.raise_for_status()
                    break
                except requests.RequestException:
                    LOGGER.warning("Результат задания %s не принят, попытка %s", job["id"], attempt + 1)
                    time.sleep(2)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    run()
