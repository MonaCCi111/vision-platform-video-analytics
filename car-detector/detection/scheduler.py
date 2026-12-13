"""Independent camera loops; dynamic discovery; bounded concurrent YOLO runs."""
from __future__ import annotations
import os
import signal
import subprocess
import sys
import threading
import time

import requests
from api_client import fetch_active_cameras

API_URL = os.environ["API_URL"]
API_TOKEN = os.environ["API_TOKEN"]
DELAY = max(1, int(os.environ.get("CAR_DETECTOR_LOOP_DELAY_SECONDS", "60")))
POLL = max(5, int(os.environ.get("CAR_DETECTOR_DISCOVERY_SECONDS", "30")))
LIMIT = max(1, int(os.environ.get("CAR_DETECTOR_MAX_CONCURRENT", "2")))
STOP = threading.Event()
CAPACITY = threading.BoundedSemaphore(LIMIT)
workers: dict[int, tuple[threading.Thread, threading.Event]] = {}
processes: dict[int, subprocess.Popen] = {}
process_lock = threading.Lock()


def process_camera(camera_id: int, stopped: threading.Event):
    while not STOP.is_set() and not stopped.is_set():
        # Semaphores limit heavy work; no other camera's sleep holds the permit.
        while not STOP.is_set() and not stopped.is_set():
            if CAPACITY.acquire(timeout=1):
                break
        else:
            return
        try:
            if STOP.is_set() or stopped.is_set():
                return
            command = [sys.executable, "-m", "detection.main",
                       "--model", "detection/best_openvino_model/best.xml",
                       "--base-api-url", API_URL, "--api-token", API_TOKEN,
                       "--device", "CPU", "--camera-id", str(camera_id)]
            print(f"[scheduler] Camera {camera_id}: starting", flush=True)
            child = subprocess.Popen(command)
            with process_lock:
                processes[camera_id] = child
            try:
                code = child.wait()
                print(f"[scheduler] Camera {camera_id}: exit={code}", flush=True)
            finally:
                with process_lock:
                    processes.pop(camera_id, None)
        except Exception as exc:
            print(f"[scheduler] Camera {camera_id}: launch failed ({type(exc).__name__})", flush=True)
        finally:
            CAPACITY.release()
        # Wait after the completed attempt, independently per camera.
        stopped.wait(DELAY)


def shutdown(*_args):
    STOP.set()
    with process_lock:
        for child in processes.values():
            if child.poll() is None:
                child.terminate()


def main():
    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    session = requests.Session()
    session.headers.update({"Authorization": f"Bearer {API_TOKEN}"})
    print(f"[scheduler] Started: delay={DELAY}s discovery={POLL}s max_parallel={LIMIT}", flush=True)
    try:
        while not STOP.is_set():
            try:
                active = set(fetch_active_cameras(session, API_URL))
                # Stop deactivated cameras and let their current cycle end.
                for camera_id, (thread, stopped) in list(workers.items()):
                    if camera_id not in active:
                        stopped.set()
                    if not thread.is_alive():
                        workers.pop(camera_id, None)
                for camera_id in sorted(active):
                    if camera_id not in workers:
                        stopped = threading.Event()
                        thread = threading.Thread(target=process_camera, args=(camera_id, stopped),
                                                  name=f"camera-{camera_id}", daemon=True)
                        workers[camera_id] = (thread, stopped)
                        thread.start()
                        print(f"[scheduler] Camera {camera_id}: registered", flush=True)
            except Exception as exc:
                # Do not print exception text: HTTP errors may contain source URLs/tokens.
                print(f"[scheduler] Camera discovery failed ({type(exc).__name__}); retrying", flush=True)
            STOP.wait(POLL)
    finally:
        for _, stopped in workers.values():
            stopped.set()
        shutdown()
        for thread, _ in workers.values():
            thread.join(timeout=8)
        session.close()


if __name__ == "__main__":
    main()
