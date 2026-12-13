import unittest

from detection.video_analytics_worker import ZoneCounter


class ZoneCounterTest(unittest.TestCase):
    def make_counter(self, *, reverse=False, capacity=None):
        return ZoneCounter({"name": "Пилот", "axis": "vertical", "gate": 0.5,
                            "reverse": reverse, "capacity": capacity})

    def test_jitter_in_the_band_does_not_create_crossings(self):
        counter = self.make_counter()
        for index, centre in enumerate((44, 49, 51, 49, 53, 56, 55)):
            counter.update([(centre - 3, 10, centre + 3, 50)], 100, 100, index)
        result = counter.result()
        self.assertEqual((result["entries"], result["exits"]), (1, 0))
        self.assertEqual(result["events"], [{"second": 1.33, "direction": "in"}])

    def test_reversed_gate_counts_same_motion_as_exit(self):
        counter = self.make_counter(reverse=True)
        for index, centre in enumerate((44, 49, 54)):
            counter.update([(centre - 3, 10, centre + 3, 50)], 100, 100, index)
        result = counter.result()
        self.assertEqual((result["entries"], result["exits"]), (0, 1))
        self.assertIsNone(result["free"])

    def test_parking_uses_recent_counts_and_never_exceeds_capacity(self):
        counter = self.make_counter(capacity=3)
        boxes = [(x, 30, x + 5, 50) for x in (10, 25, 50, 80)]
        for index in range(9):
            counter.update(boxes if index < 8 else [], 100, 100, index)
        result = counter.result()
        self.assertEqual((result["occupied"], result["free"]), (3, 0))
