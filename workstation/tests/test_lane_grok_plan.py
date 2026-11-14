import base64
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from aiobs_collector.lane_grok_plan import (
    OBSERVED, PLAN_METRICS, RESETS, USED, GrokPlanLane, newest_reading, plan_samples, read_app_cache, read_live_file,
)

NOW_MS = int(datetime(2026, 11, 14, 8, tzinfo=timezone.utc).timestamp() * 1000)
WEEK_MS = 7 * 86_400_000


def blob_name(logical: str) -> str:
    return base64.b32encode(logical.encode()).decode().rstrip("=").lower() + ".blob"


def write_cache(folder: Path, percent=1.29, read_ms=NOW_MS - 300_000, reset_ms=NOW_MS + 3 * 86_400_000,
                logical="grok|user_x.weekly-usage.cache"):
    doc = {"value": {"kind": "present", "reading": {"usage": {"percentUsed": percent, "nextResetMs": reset_ms},
                                                    "readAtMs": read_ms}}}
    (folder / blob_name(logical)).write_text(json.dumps(doc))


def values(samples, metric):
    return [s.value for s in samples if s.metric == metric and s.ts_ms == NOW_MS]


class ReadingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_app_cache_reading_is_found_by_its_decoded_blob_name(self):
        write_cache(self.root)
        (self.root / blob_name("roster.last-roster")).write_text(json.dumps({"value": {"rows": []}}))
        (self.root / "notes.txt").write_text("percentUsed")
        self.assertEqual(read_app_cache(self.root),
                         {"read_ms": NOW_MS - 300_000, "used": 0.0129, "resets_ms": NOW_MS + 3 * 86_400_000})

    def test_missing_folder_or_malformed_blob_gives_no_reading(self):
        self.assertIsNone(read_app_cache(self.root / "absent"))
        (self.root / blob_name("grok|u.weekly-usage.cache")).write_text("{not json")
        self.assertIsNone(read_app_cache(self.root))
        write_cache(self.root, percent="n/a", logical="grok|v.weekly-usage.cache")
        self.assertIsNone(read_app_cache(self.root))

    def test_live_file_reading(self):
        path = self.root / "live.json"
        path.write_text(json.dumps({"percentUsed": 5.3, "readAt": "2026-11-14T11:00:00+04:00",
                                    "nextReset": "2026-11-17T21:29:58+04:00"}))
        reading = read_live_file(path)
        self.assertEqual(reading["used"], 0.053)
        self.assertEqual(reading["read_ms"], int(datetime(2026, 11, 14, 7, tzinfo=timezone.utc).timestamp() * 1000))
        self.assertIsNone(read_live_file(self.root / "absent.json"))

    def test_newest_reading_wins(self):
        old, new = {"read_ms": 1, "used": 0.5, "resets_ms": None}, {"read_ms": 2, "used": 0.1, "resets_ms": None}
        self.assertIs(newest_reading(old, None, new), new)
        self.assertIsNone(newest_reading(None, None))


class SampleTests(unittest.TestCase):
    def test_current_gauges(self):
        samples = plan_samples({"read_ms": NOW_MS - 60_000, "used": 0.2, "resets_ms": NOW_MS + 1000}, NOW_MS)
        self.assertEqual(values(samples, USED), [0.2])
        self.assertEqual(values(samples, RESETS), [(NOW_MS + 1000) / 1000])
        self.assertEqual(values(samples, OBSERVED), [(NOW_MS - 60_000) / 1000])
        self.assertTrue(all(s.metric in PLAN_METRICS and s.labels == {"window": "weekly"} for s in samples))

    def test_a_passed_reset_reads_zero_and_drops_the_reset_time(self):
        samples = plan_samples({"read_ms": NOW_MS - WEEK_MS, "used": 0.8, "resets_ms": NOW_MS - 1}, NOW_MS)
        self.assertEqual(values(samples, USED), [0.0])
        self.assertEqual(values(samples, RESETS), [])

    def test_no_reading_gives_no_samples(self):
        self.assertEqual(plan_samples(None, NOW_MS), [])


class LaneTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def collect(self, state):
        lane = GrokPlanLane()
        cfg = {"AIOBS_GROK_APP_DIR": str(self.root), "AIOBS_GROK_LIVE_FILE": str(self.root / "live.json")}
        with patch("aiobs_collector.lane_grok_plan.time.time", return_value=NOW_MS / 1000):
            return lane, lane.collect(cfg, state)

    def test_reads_the_cache_and_remembers_the_reading(self):
        write_cache(self.root)
        lane, samples = self.collect({})
        self.assertEqual(values(samples, USED), [0.0129])
        # The app cache disappears: the remembered reading still drives the gauges.
        for path in self.root.glob("*.blob"):
            path.unlink()
        again, samples = self.collect({"lane:grok-plan:data": lane.state_data})
        self.assertEqual(values(samples, USED), [0.0129])
        self.assertEqual(again.state_data, lane.state_data)

    def test_no_source_is_not_a_failure(self):
        lane, samples = self.collect({})
        self.assertEqual(samples, [])
        self.assertEqual(lane.state_data, {"last": None})


if __name__ == "__main__":
    unittest.main()
