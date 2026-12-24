import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from aiobs_collector.core import run_lanes
from aiobs_collector.__main__ import _build_lanes, _lane_for_sample
from aiobs_collector.lane_codex_speed import (
    TOKENS, ALLOWANCE, CREDITS, VALUE, CodexSpeedLane, cumulative_samples, day_entries, read_modes,
)
from aiobs_collector.monotonic import apply_monotonic, series_key

NOW = int(datetime(2026, 10, 1, 12, tzinfo=timezone.utc).timestamp() * 1000)
WHEN = "2026-09-29T12:00:00Z"
TS = datetime.fromisoformat(WHEN.replace("Z", "+00:00")).timestamp()


def normalize_rollouts(paths, modes, now_ms, **options):
    """The lane without its ledger of closed days."""
    return cumulative_samples(day_entries(paths, modes, now_ms, **options), now_ms)


def context(turn="turn", model="gpt-6-astra"):
    return {"type": "turn_context", "payload": {"turn_id": turn, "model": model}}


def setting(tier, timestamp=WHEN, model="gpt-6-astra"):
    """What a session file records whenever the speed is set."""
    return {"type": "event_msg", "timestamp": timestamp, "payload": {
        "type": "thread_settings_applied", "thread_id": "thread",
        "thread_settings": {"model": model, "service_tier": tier}}}


def usage(input=100, cached=40, output=10, timestamp=WHEN):
    return {"type": "event_msg", "timestamp": timestamp, "payload": {
        "type": "token_count", "info": {"total_token_usage": {
            "input_tokens": input, "cached_input_tokens": cached,
            "output_tokens": output, "reasoning_output_tokens": output,
        }, "last_token_usage": {"input_tokens": input, "output_tokens": output}}}}


class CodexSpeedTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def rollout(self, records, name="a.jsonl", thread="thread"):
        p = self.root / name
        p.write_text("\n".join(json.dumps(r) for r in [
            {"type": "session_meta", "payload": {"id": thread}}, *records]) + "\n")
        return p

    def modes(self, speed="ultrafast", billing="subscription", model="gpt-6-astra"):
        return {"thread/turn": [[TS - 1, model, speed, billing]]}

    def latest_at(self, samples, now, metric, **labels):
        return sum(s.value for s in samples if s.ts_ms == now and s.metric == metric
                   and all(s.labels.get(k) == v for k, v in labels.items()))

    def latest(self, samples, metric, **labels):
        return sum(s.value for s in samples if s.ts_ms == NOW and s.metric == metric
                   and all(s.labels.get(k) == v for k, v in labels.items()))

    def test_ultrafast_weights_uncached_cache_and_output_once(self):
        p = self.rollout([context(), usage()])
        samples = normalize_rollouts([p], self.modes(), NOW)
        base = (60 * 250 + 40 * 25 + 10 * 1250) / 1e6
        self.assertAlmostEqual(self.latest(samples, ALLOWANCE), base * 8)
        self.assertAlmostEqual(self.latest(samples, CREDITS), base * 6)
        self.assertEqual(self.latest(samples, TOKENS), 110)
        self.assertEqual(self.latest(samples, TOKENS, kind="input"), 60)
        # Reasoning is a subset of output, never added to it a second time.
        self.assertEqual(self.latest(samples, TOKENS, kind="output"), 10)

    def test_standard_and_fast_multipliers(self):
        p = self.rollout([context(), usage()])
        for speed, included, paid in [("standard", 1, 1), ("fast", 2.5, 2)]:
            with self.subTest(speed=speed):
                s = normalize_rollouts([p], self.modes(speed), NOW)
                self.assertAlmostEqual(self.latest(s, ALLOWANCE), .0285 * included)
                self.assertAlmostEqual(self.latest(s, CREDITS), .0285 * paid)

    def test_terra_standard_fast_and_long_context(self):
        for prompt in (100, 272000, 272001):
            for speed, multiplier in (("standard", 1), ("fast", 2)):
                with self.subTest(prompt=prompt, speed=speed):
                    event = usage(input=prompt, cached=40, output=10)
                    event["payload"]["info"]["last_token_usage"]["input_tokens"] = prompt
                    p = self.rollout([context(model="gpt-6.1-terra"), event])
                    samples = normalize_rollouts([p], self.modes(speed, model="gpt-6.1-terra"), NOW)
                    inp_mult, out_mult = (2, 1.5) if prompt > 272000 else (1, 1)
                    expected = (((prompt - 40) + 40 * .05) * inp_mult + 10 * 5 * out_mult) / 1e6 * multiplier
                    self.assertEqual(self.latest(samples, TOKENS), prompt + 10)
                    self.assertAlmostEqual(self.latest(samples, VALUE), expected)
                    self.assertAlmostEqual(self.latest(samples, CREDITS),
                                           ((prompt - 40) * 25 + 40 * 1.25 + 10 * 125) / 1e6 * multiplier)

    def test_astra_63_fast_and_long_context_without_ultrafast(self):
        model = "gpt-6.3-astra"
        for prompt in (272000, 272001):
            for speed, factor in (("standard", 1), ("fast", 2), ("ultrafast", 1)):
                with self.subTest(prompt=prompt, speed=speed):
                    p = self.rollout([context(model=model), usage(input=prompt)])
                    s = normalize_rollouts([p], self.modes(speed, model=model), NOW)
                    label = "unknown" if speed == "ultrafast" else speed
                    self.assertEqual(self.latest(s, TOKENS, model=model, speed=label), prompt + 10)
                    inp, out = (16, 60) if prompt > 272000 else (8, 40)
                    expected = ((prompt - 40 + 40 * .05) * inp + 10 * out) * factor / 1e6
                    self.assertAlmostEqual(self.latest(s, VALUE), expected)
                    credits = ((prompt - 40) * 200 + 40 * 10 + 10 * 1000) * factor / 1e6
                    for metric in (ALLOWANCE, CREDITS):
                        self.assertAlmostEqual(self.latest(s, metric), 0 if label == "unknown" else credits)

    def test_gpt_62_models_use_their_own_credit_rates_and_multipliers(self):
        cases = {"gpt-6.2-astra": (200, 10, 1000, 8, 0.40, 40), "gpt-6.2-sol": (50, 2.5, 250, 2, 0.10, 10)}
        for model, (c_in, c_cached, c_out, usd_in, usd_cached, usd_out) in cases.items():
            for speed, included, paid, api in (("standard", 1, 1, 1), ("fast", 2, 2, 2), ("ultrafast", 6, 3, 3)):
                with self.subTest(model=model, speed=speed):
                    p = self.rollout([context(model=model), usage()])
                    s = normalize_rollouts([p], self.modes(speed, model=model), NOW)
                    base = (60 * c_in + 40 * c_cached + 10 * c_out) / 1e6
                    self.assertEqual(self.latest(s, TOKENS, model=model, speed=speed), 110)
                    self.assertAlmostEqual(self.latest(s, ALLOWANCE, model=model), base * included)
                    self.assertAlmostEqual(self.latest(s, CREDITS, model=model), base * paid)
                    self.assertAlmostEqual(self.latest(s, VALUE, model=model),
                                           (60 * usd_in + 40 * usd_cached + 10 * usd_out) / 1e6 * api)

    def test_gpt_62_purchased_credit_ultrafast_is_six_times_from_march_2027(self):
        from aiobs_collector.lane_codex_speed import multipliers
        self.assertEqual(multipliers("gpt-6.2-astra", "2027-02-28")[1]["ultrafast"], 3.0)
        self.assertEqual(multipliers("gpt-6.2-sol", "2027-03-01")[1]["ultrafast"], 6.0)
        self.assertEqual(multipliers("gpt-6.2-sol", "2027-03-01")[0]["ultrafast"], 6.0)
        # Older models keep the multipliers they always had.
        for model in ("gpt-6-astra", "gpt-6.1-sol", "gpt-6.1-terra"):
            included, paid = multipliers(model, "2026-11-28")
            self.assertEqual((included["fast"], included["ultrafast"], paid["fast"], paid["ultrafast"]),
                             (2.5, 8.0, 2.0, 6.0))

    def test_gpt_62_sol_long_context_request_is_valued_at_the_higher_tier(self):
        event = usage(input=272001, cached=40, output=10)
        p = self.rollout([context(model="gpt-6.2-sol"), event])
        s = normalize_rollouts([p], self.modes("ultrafast", model="gpt-6.2-sol"), NOW)
        expected = (((272001 - 40) * 2 + 40 * .10) * 2 + 10 * 10 * 1.5) / 1e6 * 3
        self.assertAlmostEqual(self.latest(s, VALUE, model="gpt-6.2-sol"), expected)

    def test_the_long_context_price_follows_the_requests_own_prompt(self):
        # The running total can jump by more than one request when a notification was missed.
        event = usage(input=300000, cached=0, output=0)
        event["payload"]["info"]["last_token_usage"]["input_tokens"] = 150000
        s = normalize_rollouts([self.rollout([context(model="gpt-6.2-sol"), event])], {}, NOW)
        self.assertAlmostEqual(self.latest(s, VALUE), 300000 * 2 / 1e6)

    def test_a_request_stamped_after_this_run_waits_for_the_next(self):
        p = self.rollout([context(), usage(timestamp="2026-10-02T12:00:00Z")])
        self.assertEqual(normalize_rollouts([p], self.modes(), NOW), [])

    def test_sol_is_tracked_with_its_own_credit_rates(self):
        p = self.rollout([context(model="gpt-6.1-sol"), usage()])
        s = normalize_rollouts([p], self.modes("ultrafast", model="gpt-6.1-sol"), NOW)
        base = (60 * 50 + 40 * 2.5 + 10 * 250) / 1e6
        self.assertEqual(self.latest(s, TOKENS, model="gpt-6.1-sol", speed="ultrafast"), 110)
        self.assertAlmostEqual(self.latest(s, ALLOWANCE, model="gpt-6.1-sol"), base * 8)
        self.assertAlmostEqual(self.latest(s, CREDITS, model="gpt-6.1-sol"), base * 6)

    def test_value_is_api_list_price_times_the_speed_multiplier(self):
        p = self.rollout([context(model="gpt-6.1-sol"), usage(timestamp="2026-10-19T08:00:00Z")])
        now = int(datetime(2026, 10, 20, 12, tzinfo=timezone.utc).timestamp() * 1000)
        ts = datetime(2026, 10, 19, 8, tzinfo=timezone.utc).timestamp()
        standard = (60 * 2 + 40 * 0.10 + 10 * 10) / 1e6
        for speed, multiplier in [("standard", 1), ("fast", 2), ("ultrafast", 6), ("unknown", 1)]:
            with self.subTest(speed=speed):
                modes = {"thread/turn": [[ts - 1, "gpt-6.1-sol", speed, "subscription"]]}
                s = normalize_rollouts([p], modes, now)
                self.assertAlmostEqual(self.latest_at(s, now, VALUE, model="gpt-6.1-sol", speed=speed),
                                       standard * multiplier)

    def test_api_billed_usage_still_has_list_value(self):
        p = self.rollout([context(), usage()])
        s = normalize_rollouts([p], self.modes("fast", billing="api"), NOW)
        self.assertAlmostEqual(self.latest(s, VALUE, billing="api"), (60 * 10 + 40 * 1 + 10 * 50) / 1e6 * 2)

    def test_duplicate_and_cumulative_notifications_do_not_multiply_usage(self):
        p = self.rollout([context(), usage(), usage(), usage(200, 80, 20)])
        s = normalize_rollouts([p], self.modes(), NOW)
        self.assertEqual(self.latest(s, TOKENS), 220)

    def test_null_usage_does_not_reset_baseline(self):
        p = self.rollout([context(), usage(), {"type": "event_msg", "payload": {
            "type": "token_count", "info": None}}, usage()])
        self.assertEqual(self.latest(normalize_rollouts([p], self.modes(), NOW), TOKENS), 110)

    def test_counter_reset_counts_new_context(self):
        p = self.rollout([context(), usage(), usage(10, 4, 1)])
        self.assertEqual(self.latest(normalize_rollouts([p], self.modes(), NOW), TOKENS), 121)

    def test_mode_transition_within_turn_uses_request_timestamp(self):
        p = self.rollout([context(), usage(), usage(200, 80, 20, "2026-09-29T12:00:02Z")])
        modes = self.modes("standard")
        modes["thread/turn"].append([TS + 1, "gpt-6-astra", "ultrafast", "subscription"])
        s = normalize_rollouts([p], modes, NOW)
        self.assertEqual(self.latest(s, TOKENS, speed="standard"), 110)
        self.assertEqual(self.latest(s, TOKENS, speed="ultrafast"), 110)

    def speeds(self, samples):
        return {speed: total for speed in ("standard", "fast", "ultrafast", "unknown")
                if (total := self.latest(samples, TOKENS, speed=speed))}

    def test_a_forked_session_is_looked_up_under_its_own_id(self):
        # A forked session repeats its parent's session_meta below its own; Codex logs its
        # requests under its own id (206 of 206 such files, 2026-12-24).
        p = self.rollout([{"type": "session_meta", "payload": {"id": "parent"}}, context(), usage()])
        self.assertEqual(self.speeds(normalize_rollouts([p], self.modes("fast"), NOW)), {"fast": 110})

    def test_the_sessions_own_setting_fills_in_what_the_log_missed(self):
        for tier, speed in [("default", "standard"), ("standard", "standard"), ("priority", "fast"),
                            ("ultrafast", "ultrafast"), ("future-tier", "unknown")]:
            with self.subTest(tier=tier):
                p = self.rollout([setting(tier), context(), usage()])
                self.assertEqual(self.speeds(normalize_rollouts([p], {}, NOW)), {speed: 110})

    def test_a_session_set_to_no_speed_runs_at_standard(self):
        # Codex leaves the field out until a speed is chosen. Its log then says Standard: in all
        # 1,062 requests that have both (2026-12-23).
        left_out = setting(None)
        del left_out["payload"]["thread_settings"]["service_tier"]
        unreadable = setting(None)
        unreadable["payload"]["thread_settings"] = "?"
        for record, speed in [(left_out, "standard"), (setting(None), "standard"), (unreadable, "unknown")]:
            with self.subTest(record=record["payload"]["thread_settings"]):
                p = self.rollout([record, context(), usage()])
                self.assertEqual(self.speeds(normalize_rollouts([p], {}, NOW)), {speed: 110})

    def test_the_log_wins_over_the_sessions_setting(self):
        p = self.rollout([setting("priority"), context(), usage()])
        self.assertEqual(self.speeds(normalize_rollouts([p], self.modes("standard"), NOW)), {"standard": 110})

    def test_a_setting_changed_mid_turn_counts_from_the_next_turn(self):
        p = self.rollout([setting("priority"), context("one"), usage(), setting("default"),
                          usage(200, 80, 20), context("one"), usage(300, 120, 30),
                          context("two"), usage(400, 160, 40)])
        self.assertEqual(self.speeds(normalize_rollouts([p], {}, NOW)), {"fast": 330, "standard": 110})

    def test_a_turn_begun_without_a_setting_takes_the_first_one_that_follows(self):
        p = self.rollout([context(), usage(), setting("ultrafast"), usage(200, 80, 20),
                          setting("default"), usage(300, 120, 30)])
        self.assertEqual(self.speeds(normalize_rollouts([p], {}, NOW)), {"unknown": 110, "ultrafast": 220})

    def test_a_recent_request_waits_for_the_log_even_when_the_setting_is_known(self):
        p = self.rollout([setting("priority"), context(), usage()])
        early = normalize_rollouts([p], {}, int((TS + 60) * 1000), attributions={})
        self.assertFalse(any(x.metric == TOKENS for x in early))
        self.assertEqual(self.speeds(normalize_rollouts([p], {}, NOW, attributions={})), {"fast": 110})

    def test_missing_future_or_mismatched_metadata_is_unknown(self):
        p = self.rollout([context(), usage()])
        future = self.modes(); future["thread/turn"][0][0] = TS + 1
        for modes in [{}, future, self.modes(model="gpt-6-luna")]:
            s = normalize_rollouts([p], modes, NOW)
            self.assertEqual(self.latest(s, TOKENS, speed="unknown"), 110)
            self.assertEqual(self.latest(s, ALLOWANCE), 0)

    def test_api_and_unknown_auth_never_consume_subscription_estimate(self):
        p = self.rollout([context(), usage()])
        for billing in ["api", "unknown"]:
            s = normalize_rollouts([p], self.modes(billing=billing), NOW)
            self.assertEqual(self.latest(s, TOKENS), 110)
            self.assertEqual(self.latest(s, ALLOWANCE), 0)
            self.assertEqual(self.latest(s, CREDITS), 0)

    def test_inherited_history_is_deduplicated(self):
        a = self.rollout([context(), usage()])
        b = self.rollout([context(), usage()], "b.jsonl", thread="fork")
        self.assertEqual(self.latest(normalize_rollouts([a, b], self.modes(), NOW), TOKENS), 110)

    def test_other_models_are_excluded_and_baseline_still_advances(self):
        p = self.rollout([context(model="gpt-6-luna"), usage(), context(), usage(200, 80, 20)])
        self.assertEqual(self.latest(normalize_rollouts([p], self.modes(), NOW), TOKENS), 110)

    def test_partial_line_and_invalid_counts_do_not_export_content(self):
        p = self.rollout([context(), usage(input=-1), usage(), {"type": "response_item",
            "payload": {"secret": "PRIVATE PROMPT"}}])
        with p.open("a") as f: f.write('{"type":"event_msg","payload":{"type":"token_count"')
        s = normalize_rollouts([p], self.modes(), NOW)
        self.assertEqual(self.latest(s, TOKENS), 110)
        self.assertNotIn("PRIVATE", repr(s))
        self.assertFalse(any("thread" in s.labels or "turn" in s.labels for s in s))

    def test_late_mode_metadata_does_not_reclassify_emitted_tokens(self):
        p = self.rollout([context(), usage()])
        attributions = {}
        first = normalize_rollouts([p], {}, NOW, attributions=attributions)
        _, state = apply_monotonic(first, {})
        second = normalize_rollouts([p], self.modes(), NOW, attributions=attributions)
        shaped, _ = apply_monotonic(second, state)
        self.assertEqual(self.latest(shaped, TOKENS), 110)
        self.assertEqual(self.latest(shaped, TOKENS, speed="unknown"), 110)
        self.assertEqual(self.latest(shaped, ALLOWANCE), 0)

    def test_recent_unknown_event_waits_for_metadata_before_counting(self):
        p = self.rollout([context(), usage()])
        attributions = {}
        first = normalize_rollouts([p], {}, int((TS + 60) * 1000),
                                   attributions=attributions)
        self.assertFalse(any(x.metric == TOKENS for x in first))
        self.assertEqual(attributions, {})
        second = normalize_rollouts([p], self.modes(), NOW, attributions=attributions)
        self.assertEqual(self.latest(second, TOKENS, speed="ultrafast"), 110)

    def test_malformed_log_metadata_is_skipped_or_kept_unknown(self):
        valid = ('run_sampling_request{turn_id=turn model=gpt-6-astra}: '
                 'auth_mode=Some(Chatgpt) tags_json={"service_tier": []}')
        p = self.database([(1, int(TS), 0, "thread", None),
                           (2, None, 0, "thread", valid),
                           (3, int(TS), 0, "thread", valid)])
        modes = read_modes(p, {"broken": None})
        self.assertEqual(modes["thread/turn"][0][2:], ["unknown", "subscription"])

    def database(self, rows):
        p = self.root / "logs_2.sqlite"
        with sqlite3.connect(p) as c:
            c.execute("CREATE TABLE logs(id INTEGER, ts INTEGER, ts_nanos INTEGER, "
                      "thread_id TEXT, target TEXT, module_path TEXT, feedback_log_body TEXT)")
            c.executemany("INSERT INTO logs VALUES(?,?,?,?,'feedback_tags',"
                          "'codex_core::session::turn',?)", rows)
        return p

    def test_log_aliases_auth_and_retention_cache(self):
        rows = []
        for i, (tier, auth) in enumerate([("priority", "Some(Chatgpt)"),
                                        ("default", "Some(ApiKey)"),
                                        ("ultrafast", "Some(Chatgpt)"),
                                        ("unset", "Some(Chatgpt)"),
                                        ("future-tier", "None")]):
            body = (f'run_sampling_request{{turn_id=turn{i} model=gpt-6-astra}}: '
                    f'auth_mode={auth} tags_json=' + json.dumps({"service_tier": tier}))
            rows.append((i, int(TS - 1), 500000000, "thread", body))
        p = self.database(rows)
        original = {"old/turn": [[TS - 100, "gpt-6-astra", "ultrafast", "subscription"]]}
        modes = read_modes(p, original)
        self.assertEqual(modes["thread/turn0"][0][2:], ["fast", "subscription"])
        self.assertEqual(modes["thread/turn1"][0][2:], ["standard", "api"])
        self.assertEqual(modes["thread/turn4"][0][2:], ["unknown", "unknown"])
        self.assertEqual(modes["old/turn"], original["old/turn"])
        self.assertEqual(read_modes(p, modes), modes)
        self.assertEqual(len(original), 1)

    def test_corrupt_lane_cache_does_not_prevent_collection(self):
        sessions = self.root / "sessions"
        sessions.mkdir()
        self.rollout([context(), usage()]).rename(sessions / "a.jsonl")
        self.database([])
        with patch("aiobs_collector.lane_codex_speed.time.time", return_value=NOW / 1000):
            samples = CodexSpeedLane().collect(
                {"AIOBS_CODEX_HOME": str(self.root)}, {"lane:codex-speed:data": ["broken"]})
        self.assertEqual(self.latest(samples, TOKENS, speed="unknown"), 110)

    def test_lane_state_persists_only_on_success(self):
        class Success:
            name = "test"
            state_data = {"modes": {"old": []}}
            def collect(self, cfg, state): return []
        state = {"unchanged": 1}
        _, new = run_lanes([Success()], {}, state, NOW)
        self.assertEqual(new["lane:test:data"], Success.state_data)
        self.assertEqual(state, {"unchanged": 1})

    def test_new_lane_attribution_and_monotonic_after_transcript_loss(self):
        self.assertIsInstance(_build_lanes({"AIOBS_LANES": "codex-speed"})[0], CodexSpeedLane)
        p = self.rollout([context(), usage()])
        s = normalize_rollouts([p], self.modes(), NOW)
        self.assertTrue(all(_lane_for_sample(x) == "codex-speed-v2" for x in s))
        _, state = apply_monotonic(s, {})
        smaller = self.rollout([context(), usage(10, 4, 1)])
        shaped, _ = apply_monotonic(normalize_rollouts([smaller], self.modes(), NOW), state)
        self.assertAlmostEqual(self.latest(shaped, ALLOWANCE), self.latest(s, ALLOWANCE))

    def test_a_line_cut_mid_character_does_not_fail_the_lane(self):
        p = self.rollout([context(), usage()])
        with open(p, "ab") as handle:
            handle.write('{"type": "event_msg", "payload": {"type": "agent_message", "message": "caf'.encode() + "é".encode()[:1])
        self.assertEqual(self.latest(normalize_rollouts([p], self.modes(), NOW), TOKENS), 110)


class ClosedDaysTests(unittest.TestCase):
    """A closed day stays as it was counted, whatever Codex later does to its session files."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        with sqlite3.connect(self.root / "logs_2.sqlite") as c:
            c.execute("CREATE TABLE logs(id INTEGER, ts INTEGER, ts_nanos INTEGER, "
                      "thread_id TEXT, target TEXT, module_path TEXT, feedback_log_body TEXT)")
        (self.root / "sessions").mkdir()
        self.state = {}

    def session(self, name, *records, folder="sessions", written=NOW):
        """A session file `thread` = its name, last written at `written` (epoch ms)."""
        path = self.root / folder / f"{name}.jsonl"
        path.parent.mkdir(exist_ok=True)
        path.write_text("\n".join(json.dumps(r) for r in [
            {"type": "session_meta", "payload": {"id": name}}, *records]) + "\n")
        os.utime(path, (written / 1000, written / 1000))
        return path

    def compress(self, path):
        """What Codex does to a session a week after its last change; it keeps the file's time."""
        subprocess.run(["zstd", "-q", "--rm", str(path)], check=True)

    def log(self, thread, tier, ts=TS):
        """What Codex's log says about the requests of `thread`."""
        body = ("run_sampling_request{turn_id=turn model=gpt-6-astra}: "
                "auth_mode=Some(Chatgpt) tags_json=" + json.dumps({"service_tier": tier}))
        with sqlite3.connect(self.root / "logs_2.sqlite") as c:
            c.execute("INSERT INTO logs VALUES(1,?,0,?,'feedback_tags','codex_core::session::turn',?)",
                      (int(ts), thread, body))

    def lifted(self):
        """What the shaping had to add because a counter came out lower than before."""
        return sum(entry["offset"] for entry in self.state["monotonic"].values())

    def collect(self, now=NOW):
        """One run through the real lane and the shaping every push goes through."""
        lane = CodexSpeedLane()
        with patch("aiobs_collector.lane_codex_speed.time.time", return_value=now / 1000):
            raw = lane.collect({"AIOBS_CODEX_HOME": str(self.root)}, self.state)
        samples, self.state = apply_monotonic(raw, {**self.state, "lane:codex-speed:data": lane.state_data})
        # A series used today has two points at `now`, its day's and its carry; they are equal.
        latest = {series_key(s.metric, s.labels): s for s in samples if s.metric == TOKENS and s.ts_ms == now}
        totals = {}
        for sample in latest.values():
            totals[sample.labels["speed"]] = totals.get(sample.labels["speed"], 0) + sample.value
        return totals

    def test_a_session_that_goes_away_and_comes_back_counts_once(self):
        minute = 60_000
        closed = [setting("priority"), context("old"), usage(timestamp="2026-09-20T12:00:00Z")]
        old = self.session("old", *closed, written=NOW - 11 * 86400_000)
        self.session("same day", setting("priority"), context("other"), usage(timestamp="2026-09-20T13:00:00Z"),
                     written=NOW - 11 * 86400_000)
        today = [setting("priority"), context("new")]
        self.session("new", *today, usage(timestamp="2026-10-01T11:00:00Z"))
        self.assertEqual(self.collect(), {"fast": 330})
        # Compressed: the closed day stays, and what was used in the meantime shows up.
        old.rename(old.with_suffix(".jsonl.zst"))
        self.session("new", *today, usage(timestamp="2026-10-01T11:00:00Z"),
                     usage(200, 80, 20, timestamp="2026-10-01T12:05:00Z"))
        self.assertEqual(self.collect(NOW + 10 * minute), {"fast": 440})
        # Reopened: only its new request counts, and its closed day keeps the other session too.
        self.session("old", *closed, usage(200, 80, 20, timestamp="2026-10-01T12:15:00Z"), written=NOW + 15 * minute)
        self.assertEqual(self.collect(NOW + 20 * minute), {"fast": 550})
        self.assertEqual(self.lifted(), 0)

    def test_a_day_closes_with_every_session_written_on_it(self):
        self.session("a", setting("priority"), context(), usage(timestamp="2026-09-30T12:00:00Z"),
                     written=NOW - 86400_000)
        self.assertEqual(self.collect(), {"fast": 110})
        self.assertEqual(self.collect(NOW + 86400_000), {"fast": 110})  # closes 30 September
        self.assertIn("2026-09-30", self.state["lane:codex-speed:data"]["ledger"]["days"])
        self.assertEqual(self.lifted(), 0)

    def test_a_clock_set_back_does_not_reopen_a_closed_day(self):
        path = self.session("a", setting("priority"), context(), usage())
        self.assertEqual(self.collect(), {"fast": 110})  # closes 29 September
        path.unlink()
        self.collect(NOW - 2 * 86400_000)
        self.assertEqual(self.collect(NOW + 600_000), {"fast": 110})
        self.assertEqual(self.lifted(), 0)

    def test_a_speed_from_the_log_is_kept_after_codex_has_dropped_it(self):
        # Codex keeps its log for a few hours; the usage lane prices the open days from these notes.
        self.session("a", context(), usage(timestamp="2026-10-01T11:00:00Z"))
        self.log("a", "priority")
        self.assertEqual(self.collect(), {"fast": 110})
        with sqlite3.connect(self.root / "logs_2.sqlite") as c:
            c.execute("DELETE FROM logs")
        self.collect(NOW + 600_000)
        kept = read_modes(self.root / "logs_2.sqlite", self.state["lane:codex-speed:data"]["modes"])
        self.assertEqual(kept["a/turn"][0][2:], ["fast", "subscription"])

    def test_a_missing_sessions_folder_fails_the_run(self):
        (self.root / "sessions").rmdir()
        with self.assertRaisesRegex(RuntimeError, "unavailable"):
            self.collect()

    @unittest.skipUnless(shutil.which("zstd"), "zstd is not installed")
    def test_the_first_run_reads_compressed_and_archived_sessions(self):
        for name, folder, compressed in [("a", "sessions", False), ("b", "sessions", True),
                                         ("c", "archived_sessions", False), ("d", "archived_sessions", True)]:
            path = self.session(name, setting("priority"), context(name), usage(), folder=folder)
            if compressed:
                self.compress(path)
        self.assertEqual(self.collect(), {"fast": 440})

    @unittest.skipUnless(shutil.which("zstd"), "zstd is not installed")
    def test_zstd_is_found_with_the_short_path_launchd_gives(self):
        self.compress(self.session("a", setting("priority"), context(), usage()))
        with patch.dict(os.environ, {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin"}):
            self.assertEqual(self.collect(), {"fast": 110})

    def test_a_compressed_session_that_cannot_be_read_fails_the_run(self):
        # A closed day is never read again, so it must not be closed on half its sessions.
        self.session("a", context(), usage()).rename(self.root / "sessions" / "a.jsonl.zst")
        with self.assertRaisesRegex(RuntimeError, "a.jsonl.zst"):
            self.collect()
        with patch("shutil.which", return_value=None), self.assertRaisesRegex(RuntimeError, "zstd"):
            self.collect()

    def test_the_rebuild_does_not_keep_the_old_counters_unknown_speeds(self):
        self.session("a", setting("priority"), context(), usage())
        key = hashlib.sha256(json.dumps(["turn", WHEN, [100, 40, 10]]).encode()).hexdigest()
        self.state = {"lane:codex-speed:data": {"modes": {}, "attributions": {key: [TS, "unknown", "unknown"]}}}
        self.assertEqual(self.collect(), {"fast": 110})

    def test_a_late_log_entry_does_not_move_usage_already_counted(self):
        self.session("a", setting("priority"), context(), usage(timestamp="2026-09-30T12:00:00Z"))
        self.assertEqual(self.collect(), {"fast": 110})
        self.log("a", "default")
        self.assertEqual(self.collect(NOW + 600_000), {"fast": 110})

    def test_only_open_days_keep_a_note_per_request(self):
        self.session("a", setting("priority"), context(), usage(timestamp="2026-09-20T12:00:00Z"),
                     usage(200, 80, 20, timestamp="2026-10-01T11:00:00Z"))
        self.assertEqual(self.collect(), {"fast": 220})
        self.assertEqual(len(self.state["lane:codex-speed:data"]["attributions"]), 1)


if __name__ == "__main__":
    unittest.main()
