"""Codex speed telemetry from local metadata, never conversation content.

The contribution graph loses service tier. Take each request from the session
files (codex_sessions.py) and its speed from Codex's diagnostic log, or from the
session's own setting where the log has nothing. Count changes in cumulative
usage, not repeated last_token_usage notifications.
Unknown mode/authentication stays unknown; it never receives a multiplier.

Closed days are frozen in a ledger, like the usage lane's (day_ledger.py): Codex
compresses, reopens and deletes its session files, and a day must not move with
them. The counters before 2026-12-23 had no ledger: they lost usage when a session
was compressed and counted it again when it was reopened. These start over under
new names (`_v2`); the old series stay stored as they were.

Allowance units are an estimate weighted by Standard credit token rates,
not OpenAI's actual quota percentage or a USD invoice. Rates verified against
https://learn.chatgpt.com/docs/pricing and /docs/agent-configuration/speed on
2026-10-01. Astra: 250 / 25 / 1250 credits per million uncached input / cached
input / output; Sol: 50 / 2.5 / 250 (/docs/pricing, fetched 2026-10-20).
Included allowance: Standard 1, Fast 2.5, Ultrafast 8; purchased credits:
1, 2, 6. API-key requests are excluded from both estimates.

GPT-6.2 Astra and GPT-6.2 Sol (/docs/pricing, fetched 2026-11-28): 200 / 10 / 1000 and
50 / 2.5 / 250 credits; included allowance Fast 2, Ultrafast 6; purchased credits Fast 2,
Ultrafast 3 through 2027-02-28 and 6 from 2027-03-01.

Astra, Sol and Terra are tracked. Terra supports Standard and Fast. VALUE is their API
list-price value per speed tier (prices.py; Unknown is valued at Standard),
so the dashboard can show where Codex value went by model and speed.
"""

import json
import hashlib
import math
from contextlib import closing
import re
import sqlite3
import time
from collections import defaultdict
from datetime import date as Date, datetime, timedelta
from pathlib import Path

from aiobs_collector.codex_sessions import METADATA_GRACE_MS, SPEEDS, session_files, speed_of, usage_events
from aiobs_collector.core import Sample
from aiobs_collector.day_ledger import FREEZE_AFTER_DAYS, dump_ledger, load_ledger
from aiobs_collector.lane_tokscale import _end_of_day_local_ms, _local_date_str
from aiobs_collector.prices import rate_for, value_usd

TOKENS = "aiobs_codex_speed_tokens_v2_total"
ALLOWANCE = "aiobs_codex_allowance_estimate_v2_total"
CREDITS = "aiobs_codex_purchased_credits_estimate_v2_total"
VALUE = "aiobs_codex_speed_value_usd_v2_total"
STATE_KEY = "lane:codex-speed:data"
INCLUDED_MULTIPLIERS = {"standard": 1.0, "fast": 2.5, "ultrafast": 8.0}
CREDIT_MULTIPLIERS = {"standard": 1.0, "fast": 2.0, "ultrafast": 6.0}
# GPT-6.2 models have their own speed multipliers (learn.chatgpt.com/docs/pricing, 2026-11-28).
GPT62_MODELS = frozenset({"gpt-6.2-astra", "gpt-6.2-sol"})
GPT62_INCLUDED_MULTIPLIERS = {"standard": 1.0, "fast": 2.0, "ultrafast": 6.0}
GPT62_CREDIT_ULTRAFAST_6X_FROM = "2027-03-01"
CREDIT_RATES = {
    # https://learn.chatgpt.com/docs/pricing, verified 2026-12-11.
    "gpt-6.3-astra": {"input": 200e-6, "cache_read": 10e-6, "output": 1000e-6},
    "gpt-6.2-astra": {"input": 200e-6, "cache_read": 10e-6, "output": 1000e-6},
    "gpt-6.2-sol": {"input": 50e-6, "cache_read": 2.5e-6, "output": 250e-6},
    # https://learn.chatgpt.com/docs/pricing, verified 2026-10-27.
    "gpt-6.1-terra": {"input": 25e-6, "cache_read": 1.25e-6, "output": 125e-6},
    "gpt-6-astra": {"input": 250e-6, "cache_read": 25e-6, "output": 1250e-6},
    "gpt-6.1-sol": {"input": 50e-6, "cache_read": 2.5e-6, "output": 250e-6},
}
RETENTION_MS = 400 * 86400 * 1000
_REQUEST = re.compile(r"run_sampling_request\{turn_id=([^\s}]+) model=([^\s}]+)")
_AUTH = re.compile(r"auth_mode=([^ ]+)")


def multipliers(model: str, date: str) -> tuple:
    """(included-allowance, purchased-credit) speed multipliers for `model` on local `date`."""
    if model == "gpt-6.3-astra":
        return {"standard": 1.0, "fast": 2.0}, {"standard": 1.0, "fast": 2.0}
    if model in GPT62_MODELS:
        ultrafast = 3.0 if date < GPT62_CREDIT_ULTRAFAST_6X_FROM else 6.0
        return GPT62_INCLUDED_MULTIPLIERS, {"standard": 1.0, "fast": 2.0, "ultrafast": ultrafast}
    return INCLUDED_MULTIPLIERS, CREDIT_MULTIPLIERS


def _cached_modes(cached) -> dict:
    """Ignore malformed cache entries without losing valid metadata."""
    modes = {}
    for key, rows in (cached.items() if isinstance(cached, dict) else []):
        if not isinstance(key, str) or not isinstance(rows, list):
            continue
        valid = [list(row) for row in rows
                 if isinstance(row, (list, tuple)) and len(row) == 4
                 and isinstance(row[0], (int, float)) and math.isfinite(row[0])
                 and all(isinstance(x, str) for x in row[1:])]
        if valid:
            modes[key] = valid
    return modes


def read_modes(db_path: Path, cached: dict) -> dict:
    """Retain tiers after log rotation; never cache/export diagnostic bodies."""
    modes = _cached_modes(cached)
    with closing(sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)) as conn:
        rows = conn.execute(
            "SELECT ts, ts_nanos, thread_id, feedback_log_body FROM logs "
            "WHERE target='feedback_tags' AND module_path='codex_core::session::turn' "
            "ORDER BY ts, ts_nanos, id"
        )
        for ts, nanos, thread, body in rows:
            if not isinstance(body, str):
                continue
            request = _REQUEST.search(body)
            pos = body.find("tags_json=")
            if not request or not thread or pos < 0:
                continue
            try:
                tags = json.JSONDecoder().raw_decode(body[pos + len("tags_json="):])[0]
            except ValueError:
                continue
            if not isinstance(tags, dict):
                continue
            auth = _AUTH.search(body)
            billing = {"Some(Chatgpt)": "subscription", "Some(ApiKey)": "api"}.get(
                auth[1] if auth else "", "unknown"
            )
            try:
                timestamp = float(ts) + float(nanos or 0) / 1e9
            except (TypeError, ValueError):
                continue
            if not math.isfinite(timestamp):
                continue
            tier = tags.get("service_tier")
            speed = SPEEDS.get(tier, "unknown") if isinstance(tier, str) else "unknown"
            row = [timestamp, request[2], speed, billing]
            modes.setdefault(f"{thread}/{request[1]}", []).append(row)

    # Repeated sampling requests under one configuration need one boundary.
    result = {}
    for key, rows in modes.items():
        compact = []
        for row in sorted({tuple(row) for row in rows}):
            if not compact or tuple(compact[-1][1:]) != row[1:]:
                compact.append(list(row))
        result[key] = compact
    return result


def _saved_speeds(cached) -> dict:
    """Ignore malformed cache entries without losing valid ones."""
    return {key: list(row) for key, row in (cached.items() if isinstance(cached, dict) else [])
            if isinstance(key, str) and len(key) == 64
            and isinstance(row, list) and len(row) == 3
            and isinstance(row[0], (int, float)) and math.isfinite(row[0])
            and row[1] in ("unknown", "standard", "fast", "ultrafast")
            and row[2] in ("unknown", "subscription", "api")}


def day_entries(paths, modes: dict, now_ms: int, *, attributions=None, since_date=None) -> dict:
    """{local day: {(metric, model, speed, billing, kind): value}} from `since_date` on;
    kind is "" on every metric but TOKENS.

    `attributions` keeps the speed each request was first counted at, so a late log
    entry cannot move it to another series: the counters only ever go up. Recent
    unknown events wait for the log to be written.
    """
    if attributions is None:
        attributions = {}
    tokens = defaultdict(float)
    for event in usage_events(paths):
        if (event.model not in CREDIT_RATES or event.at * 1000 > now_ms
                or (since_date is not None and event.day < since_date)):
            continue
        key = hashlib.sha256(json.dumps(event.key).encode()).hexdigest()
        if key not in attributions:
            speed, billing = speed_of(event, modes, now_ms)
            if "unknown" in (speed, billing) and event.at * 1000 > now_ms - METADATA_GRACE_MS:
                continue
            attributions[key] = [event.at, speed, billing]
        _at, speed, billing = attributions[key]
        rate = rate_for(event.model, event.day)
        long = rate and rate.long_context_threshold and event.prompt > rate.long_context_threshold
        for kind, value in (("input", event.input), ("cache_read", event.cache_read), ("output", event.output)):
            if value:
                tokens[(event.day, event.model, speed, billing, kind)] += value
                if long:
                    tokens[(event.day, event.model, speed, billing, "long_context_" + kind)] += value

    days = defaultdict(lambda: defaultdict(float))
    for (day, model, speed, billing, kind), value in tokens.items():
        if kind.startswith("long_context_"):
            continue  # part of its kind's tokens; it only adds to their price
        entry = days[day]
        entry[(TOKENS, model, speed, billing, kind)] += value
        rate = rate_for(model, day)
        if rate is not None:
            long = tokens.get((day, model, speed, billing, "long_context_" + kind), 0)
            entry[(VALUE, model, speed, billing, "")] += value_usd(
                rate, {kind: value, "long_context_" + kind: long}, speed)
        if billing == "subscription" and speed in INCLUDED_MULTIPLIERS:
            base = value * CREDIT_RATES[model][kind]
            included, paid = multipliers(model, day)
            entry[(ALLOWANCE, model, speed, billing, "")] += base * included[speed]
            entry[(CREDITS, model, speed, billing, "")] += base * paid[speed]
    return {day: dict(entry) for day, entry in days.items()}


def cumulative_samples(days: dict, now_ms: int) -> list[Sample]:
    """The same sparse cumulative shape as the other lanes. Emit live carries too, so
    a series has a current endpoint even if its model has not been used today."""
    def sample(key, value, ts_ms):
        metric, model, speed, billing, kind = key
        labels = {"provider": "codex", "model": model, "origin": "client", "speed": speed, "billing": billing}
        return Sample(metric, {**labels, "kind": kind} if kind else labels, value, ts_ms)

    running = defaultdict(float)
    samples = []
    today = _local_date_str(now_ms)
    for day, entry in sorted(days.items()):
        for key, value in sorted(entry.items()):
            running[key] += value
            samples.append(sample(key, running[key], now_ms if day == today else _end_of_day_local_ms(day)))
    return samples + [sample(key, value, now_ms) for key, value in running.items()]


class CodexSpeedLane:
    name = "codex-speed"

    def collect(self, cfg: dict, state: dict) -> list[Sample]:
        root = Path(cfg.get("AIOBS_CODEX_HOME") or "~/.codex").expanduser()
        if not (root / "sessions").is_dir():
            raise RuntimeError("Codex session metadata directory is unavailable")
        now_ms = int(time.time() * 1000)
        prior = state.get(STATE_KEY)
        prior = prior if isinstance(prior, dict) else {}
        modes = read_modes(root / "logs_2.sqlite", prior.get("modes"))

        def day_after(day):
            return (Date.fromisoformat(day) + timedelta(days=1)).isoformat()

        cutoff = (Date.fromisoformat(_local_date_str(now_ms)) - timedelta(days=FREEZE_AFTER_DAYS)).isoformat()
        ledger = load_ledger(prior.get("ledger"), fields=5)
        through = ledger["frozen_through"]
        since = None if through is None else day_after(through)
        since_ts = None if since is None else datetime.fromisoformat(since).timestamp()
        # Without a ledger every day is counted afresh, so no earlier choice of speed holds.
        attributions = {} if through is None else _saved_speeds(prior.get("attributions"))
        fresh = day_entries(session_files(root, since_ts), modes, now_ms, attributions=attributions, since_date=since)
        days = {**ledger["days"], **fresh}

        through = max(cutoff, through or cutoff)
        open_ts = datetime.fromisoformat(day_after(through)).timestamp()
        # Preserve model-switch boundaries in tracked turns; omit unrelated turns.
        retained_modes = {key: rows for key, rows in modes.items()
                          if any(r[1] in CREDIT_RATES for r in rows)
                          and rows[-1][0] * 1000 >= now_ms - RETENTION_MS}
        self.state_data = {
            "modes": retained_modes,
            "attributions": {key: row for key, row in attributions.items() if row[0] >= open_ts},
            "ledger": dump_ledger(through, {day: entry for day, entry in days.items() if day <= through}),
        }
        return cumulative_samples(days, now_ms)
