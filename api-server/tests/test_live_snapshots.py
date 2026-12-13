from __future__ import annotations
import threading
import time
import unittest
from unittest.mock import Mock, patch
from src.services import live_snapshots as live


class LiveSnapshotsTests(unittest.TestCase):
    def tearDown(self):
        live.close_readers()

    def test_same_camera_reuses_reader_and_changed_source_replaces_it(self):
        with patch.object(live, "CameraReader") as factory:
            first, second = Mock(), Mock()
            first.source, second.source = "rtsp://one", "rtsp://two"
            first.stopped.is_set.return_value = second.stopped.is_set.return_value = False
            first.latest.return_value, second.latest.return_value = (b"first", "t1"), (b"second", "t2")
            factory.side_effect = [first, second]
            self.assertEqual(live.get_snapshot(1, "rtsp://one"), (b"first", "t1"))
            live.get_snapshot(1, "rtsp://one")
            self.assertEqual(factory.call_count, 1)
            self.assertEqual(live.get_snapshot(1, "rtsp://two"), (b"second", "t2"))
            first.stopped.set.assert_called_once()
            self.assertEqual(factory.call_count, 2)

    def test_separate_cameras_never_share_frames(self):
        with patch.object(live, "CameraReader") as factory:
            readers = []
            for source, frame in (("one", b"one"), ("two", b"two")):
                reader = Mock(source=source)
                reader.stopped.is_set.return_value = False
                reader.latest.return_value = (frame, "timestamp")
                readers.append(reader)
            factory.side_effect = readers
            self.assertEqual(live.get_snapshot(1, "one")[0], b"one")
            self.assertEqual(live.get_snapshot(2, "two")[0], b"two")
            live.invalidate_camera(1)
            readers[0].stopped.set.assert_called_once()
            self.assertIn(2, live._readers)

    def test_stale_frame_is_never_returned_as_live(self):
        reader = object.__new__(live.CameraReader)
        reader.condition = threading.Condition()
        reader.stopped = threading.Event()
        reader.frame = (b"stale", "old timestamp")
        reader.frame_at = time.monotonic() - 10
        with self.assertRaises(live.SnapshotUnavailable):
            reader.latest(timeout=0.001)
        reader.frame_at = time.monotonic()
        self.assertEqual(reader.latest(), reader.frame)


if __name__ == "__main__":
    unittest.main()
