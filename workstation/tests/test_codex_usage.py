import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from aiobs_collector.codex_usage import speed_tokens

WHEN = "2026-10-02T12:00:00Z"
TS = datetime.fromisoformat(WHEN.replace("Z", "+00:00")).timestamp()
DAY = datetime.fromtimestamp(TS).date().isoformat()


def context(turn="turn", model="gpt-6-astra"):
    return {"type": "turn_context", "payload": {"turn_id": turn, "model": model}}


def usage(input=100, cached=40, output=10, when=WHEN):
    return {"type": "event_msg", "timestamp": when, "payload": {"type": "token_count", "info": {
        "total_token_usage": {"input_tokens": input, "cached_input_tokens": cached, "output_tokens": output}}}}


class CodexSpeedSplitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def rollout(self, records, name="a.jsonl", thread="thread"):
        path = self.root / name
        path.write_text("\n".join(json.dumps(r) for r in [
            {"type": "session_meta", "payload": {"id": thread}}, *records]) + "\n")
        return path

    def test_every_model_gets_its_recorded_speed(self):
        a = self.rollout([context("t1", "gpt-6-astra"), usage()], name="a.jsonl")
        b = self.rollout([context("t2", "gpt-6.1-sol"), usage(50, 0, 5)], name="b.jsonl", thread="other")
        modes = {"thread/t1": [[TS - 1, "gpt-6-astra", "fast", "subscription"]],
                 "other/t2": [[TS - 1, "gpt-6.1-sol", "standard", "subscription"]]}
        split = speed_tokens([a, b], modes)
        self.assertEqual(split[(DAY, "gpt-6-astra", "input", "fast")], 60)
        self.assertEqual(split[(DAY, "gpt-6-astra", "cache_read", "fast")], 40)
        self.assertEqual(split[(DAY, "gpt-6-astra", "output", "fast")], 10)
        self.assertEqual(split[(DAY, "gpt-6.1-sol", "input", "standard")], 50)

    def test_astra_63_split_prices_long_fast_and_short_standard_once(self):
        from aiobs_collector.lane_usage import day_entries, VALUE, FALLBACK
        model = "gpt-6.3-astra"
        a = self.rollout([context("a", model), usage()], name="a.jsonl")
        b = self.rollout([context("b", model), usage(input=300000)], name="b.jsonl")
        modes = {"thread/a": [[TS - 1, model, "standard", "subscription"]],
                 "thread/b": [[TS - 1, model, "fast", "subscription"]]}
        split = speed_tokens([a, b], modes)
        self.assertEqual(sum(split.values()), 300120)
        row = {"client": "codex", "modelId": model, "cost": 123,
               "tokens": {"input": 300020, "cacheRead": 80, "output": 20}}
        doc = {"contributions": [{"date": DAY, "clients": [row]}]}
        entries = day_entries(doc, {}, split)[DAY]
        expected = (60 * 8 + 40 * .4 + 10 * 40 + 2 * (299960 * 16 + 40 * .8 + 10 * 60)) / 1e6
        self.assertAlmostEqual(entries[VALUE, "codex", model, ""], expected)
        self.assertNotIn((FALLBACK, "codex", model, ""), entries)
        self.assertEqual(day_entries(doc, {}, {})[DAY][FALLBACK, "codex", model, ""], 123)

    def setting(self, tier):
        return {"type": "event_msg", "timestamp": WHEN, "payload": {"type": "thread_settings_applied",
                "thread_id": "thread", "thread_settings": {"model": "gpt-6-astra", "service_tier": tier}}}

    def test_a_forked_session_is_looked_up_under_its_own_id(self):
        path = self.rollout([{"type": "session_meta", "payload": {"id": "parent"}}, context(), usage()])
        split = speed_tokens([path], {"thread/turn": [[TS - 1, "gpt-6-astra", "fast", "subscription"]]})
        self.assertEqual({speed for (_day, _model, _kind, speed) in split}, {"fast"})

    def test_the_sessions_own_setting_fills_in_what_the_log_missed(self):
        split = speed_tokens([self.rollout([self.setting("ultrafast"), context(), usage()])], {})
        self.assertEqual({speed for (_day, _model, _kind, speed) in split}, {"ultrafast"})

    def test_a_request_of_the_last_two_minutes_waits_for_the_log(self):
        # Its value may only rise when the log arrives: Standard first, never Fast first.
        path = self.rollout([self.setting("priority"), context(), usage()])
        for seconds, speed in ((60, "unknown"), (180, "fast")):
            with self.subTest(seconds=seconds):
                split = speed_tokens([path], {}, now_ms=int((TS + seconds) * 1000))
                self.assertEqual({key[3] for key in split}, {speed})

    def test_missing_metadata_is_unknown(self):
        split = speed_tokens([self.rollout([context(), usage()])], {})
        self.assertEqual(split[(DAY, "gpt-6-astra", "input", "unknown")], 60)

    def test_an_older_tier_is_not_reused_after_a_model_switch(self):
        modes = {"thread/turn": [[TS - 1, "gpt-6.1-sol", "fast", "subscription"]]}
        split = speed_tokens([self.rollout([context(), usage()])], modes)
        self.assertNotIn((DAY, "gpt-6-astra", "input", "fast"), split)
        self.assertEqual(split[(DAY, "gpt-6-astra", "input", "unknown")], 60)

    def test_repeated_and_cumulative_notifications_count_once(self):
        path = self.rollout([context(), usage(), usage(), usage(200, 80, 20)])
        self.assertEqual(sum(speed_tokens([path], {}).values()), 220)

    def test_inherited_fork_history_counts_once(self):
        records = [context(), usage()]
        a = self.rollout(records, name="a.jsonl")
        b = self.rollout(records, name="b.jsonl")
        self.assertEqual(sum(speed_tokens([a, b], {}).values()), 110)

    def test_since_date_drops_earlier_days(self):
        path = self.rollout([context(), usage(when="2026-09-20T12:00:00Z")])
        self.assertEqual(speed_tokens([path], {}, since_date="2026-10-01"), {})

    def test_a_line_cut_mid_character_does_not_fail_the_walk(self):
        # Codex appends while we read; a final line can end inside a multi-byte character.
        path = self.rollout([context(), usage()])
        with open(path, "ab") as handle:
            handle.write('{"type": "event_msg", "payload": {"type": "agent_message", "message": "caf'.encode() + "é".encode()[:1])
        self.assertEqual(sum(speed_tokens([path], {}).values()), 110)


if __name__ == "__main__":
    unittest.main()
