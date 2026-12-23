"""Travel must not move any AI Estate date bucket or the Today boundary."""
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

from aiobs_collector.__main__ import REPORTING_ZONE


class ReportingDayTests(unittest.TestCase):
    def test_dashboard_and_today_follow_the_collector(self):
        path = Path(__file__).resolve().parents[2] / "hub/grafana/dashboards/estate.json"
        dashboard = json.loads(path.read_text())
        self.assertEqual(dashboard["timezone"], REPORTING_ZONE)
        (today,) = [target["expr"] for panel in dashboard["panels"] for target in panel.get("targets", [])
                    if target.get("legendFormat") == "Today"]
        self.assertIn("floor((now() + 14400) / 86400) * 86400 - 14400", today)
        self.assertNotIn("__to:date:", today)

    def test_dubai_new_year_and_summer_midnight_while_travelling(self):
        # No mutation of the test runner's timezone or of the Mac's clock.
        code = """
from datetime import datetime
from aiobs_collector.__main__ import _set_reporting_timezone, _local_midnight_ms
from aiobs_collector.lane_tokscale import _end_of_day_local_ms, _local_date_str
from aiobs_collector import lane_openrouter
_set_reporting_timezone()
for day, tomorrow in [('2026-12-31','2027-01-01'),('2026-06-30','2026-07-01')]:
    boundary = int(datetime.fromisoformat(day + 'T20:00:00+00:00').timestamp()*1000)
    assert _local_date_str(boundary-1) == day
    assert _local_date_str(boundary) == tomorrow
    assert _end_of_day_local_ms(day) == boundary-1
    assert _local_midnight_ms(boundary+1234) == boundary
    assert lane_openrouter._end_of_day_local_ms(day) == boundary-1
    assert lane_openrouter._local_date_str(boundary) == tomorrow
"""
        for zone in ("Europe/Paris", "UTC", "America/Los_Angeles", "Asia/Dubai"):
            with self.subTest(zone=zone):
                subprocess.run([sys.executable, "-c", code], check=True,
                               cwd=Path(__file__).resolve().parents[1], env={**os.environ, "TZ": zone})

    def test_astra_request_day_matches_tokscale_414_across_midnight(self):
        import tempfile
        from datetime import datetime
        from aiobs_collector.codex_usage import speed_tokens
        from aiobs_collector.lane_codex_speed import normalize_rollouts, TOKENS
        from aiobs_collector.__main__ import filter_for_push, compute_push_state
        from aiobs_collector.lane_tokscale import _end_of_day_local_ms
        from aiobs_collector.core import Sample
        model = "gpt-6.3-astra"
        def context(stamp, turn):
            return {"type": "turn_context", "timestamp": stamp, "payload": {"model": model, "turn_id": turn}}
        def event(stamp, count):
            return {"type": "event_msg", "timestamp": stamp, "payload": {"type": "token_count",
                    "info": {"total_token_usage": {"input_tokens": count, "output_tokens": 0}}}}
        records = [{"type": "session_meta", "payload": {"id": "test"}},
                   context("2026-12-11T23:59:50", "a"), event("2026-12-11T23:59:55", 10),
                   event("2026-12-12T00:00:01", 10), event("2026-12-12T00:00:05", 30),
                   event("2026-12-12T00:00:10", 60), context("2026-12-12T00:00:11", "b"),
                   event("2026-12-12T00:00:12", 100), context("2026-12-12T23:59:59", "c"),
                   event("2026-12-13T00:00:02", 150)]
        now = int(datetime(2026, 12, 13, 1).timestamp() * 1000)
        modes = {"test/"+t: [[1, model, "fast", "subscription"]] for t in "abc"}
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "rollout.jsonl"
            path.write_text("".join(json.dumps(r)+"\n" for r in records))
            split = speed_tokens([path], modes)
            samples = normalize_rollouts([path], modes, now)
        self.assertEqual(split, {("2026-12-11", model, "input", "fast"): 30,
                                 ("2026-12-12", model, "input", "fast"): 120})
        by_time = {s.ts_ms: s.value for s in samples if s.metric == TOKENS}
        self.assertEqual(by_time[_end_of_day_local_ms("2026-12-11")], 30)
        yesterday = _end_of_day_local_ms("2026-12-12")
        self.assertEqual(by_time[yesterday], 150)
        other = Sample(TOKENS, {"model": "gpt-6.2-astra"}, 10, yesterday)
        state = compute_push_state(samples+[other], {}, now)
        retry = filter_for_push(samples+[other], state, now, False)
        self.assertNotIn(other, retry)
        self.assertTrue(any(s.metric == TOKENS and s.ts_ms == yesterday for s in retry))
        self.assertFalse(any(s.ts_ms < yesterday for s in retry))
