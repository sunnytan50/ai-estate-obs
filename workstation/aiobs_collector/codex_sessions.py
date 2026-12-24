"""Codex's session files, read once for both lanes that need them -- metadata only.

The speed lane and the usage lane's dollar split share this one walk, so they see
the same requests, under the same session id and at the same speed.

A session is a `rollout-*.jsonl` file under sessions/ or archived_sessions/. A week
after its last change Codex compresses it to `.jsonl.zst` (keeping the file's time);
reopening the session writes it out again. Prompts and answers are never decoded.
"""

import json
import os
import shutil
import subprocess
from datetime import datetime
from typing import NamedTuple

# Codex's service tier -> the speed it stands for.
SPEEDS = {"default": "standard", "standard": "standard", "unset": "standard",
          "priority": "fast", "fast": "fast", "ultrafast": "ultrafast"}
METADATA_GRACE_MS = 120_000  # Codex writes its log a little after the request
_MARKERS = (b'"session_meta"', b'"turn_context"', b'"token_count"', b'"thread_settings_applied"')
_ZSTD_FOLDERS = ("/opt/homebrew/bin", "/usr/local/bin")  # not on launchd's PATH


class UsageEvent(NamedTuple):
    """One request, as the change it made to its session's running totals."""

    key: tuple  # (turn, time as written, running totals): the same wherever the request is copied to
    thread: str
    turn: str
    model: str
    day: str  # the local day it counts for
    at: float  # epoch seconds
    input: int  # not from the cache
    cache_read: int
    output: int  # reasoning included
    prompt: int  # everything sent with the request, for the long-context price
    setting: "str | None"  # the session's speed when the turn began


def _timestamp(value: str) -> float:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()


def _turn_start(record):
    """The first request can start before midnight and finish after it."""
    try:
        return _timestamp(record["timestamp"])
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        return None


def _report_date(model, start, end):
    # Tokscale 4.14 dates a Codex request at turn start, then at the prior
    # distinct token event. Match it on 6.3 without changing historical models.
    # Join diagnostics at the actual event time.
    instant = start if model == "gpt-6.3-astra" and start is not None and start <= end else end
    return datetime.fromtimestamp(instant).date().isoformat()


def session_files(root, since_ts=None) -> list:
    """The session files last written at or after `since_ts` (epoch seconds; None: all).

    Codex may archive or compress a session meanwhile. sessions/ is read first, so one on its
    way to archived_sessions/ is found there too, and a file that is gone by the time it is
    looked at raises: passed over for one run, its tokens would count twice for good.
    """
    return [path for folder in ("sessions", "archived_sessions") for path in (root / folder).rglob("*.jsonl*")
            if path.name.endswith((".jsonl", ".jsonl.zst")) and (since_ts is None or path.stat().st_mtime >= since_ts)]


def _lines(path):
    if path.suffix != ".zst":
        with open(path, "rb") as handle:
            yield from handle
        return
    zstd = shutil.which("zstd", path=os.pathsep.join((os.environ.get("PATH", ""), *_ZSTD_FOLDERS)))
    if not zstd:
        raise RuntimeError("zstd is needed to read compressed Codex sessions (brew install zstd)")
    with subprocess.Popen([zstd, "-dcq", str(path)], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as process:
        yield from process.stdout
    if process.returncode:
        raise RuntimeError(f"compressed Codex session {path.name} cannot be read")


def usage_events(paths):
    """Every request in `paths`, once. A file that cannot be read raises: the lanes
    close days on what they find here and never read a closed day again."""
    seen = set()
    for path in sorted(paths):
        thread = turn = model = request_start = previous = None
        setting = turn_setting = None
        for line in _lines(path):
            # Skip prompt/response records before decoding them.
            if not any(marker in line for marker in _MARKERS):
                continue
            try:
                record = json.loads(line)
            except ValueError:
                continue  # an actively appended final line can be partial
            payload = record.get("payload") if isinstance(record, dict) else None
            if not isinstance(payload, dict):
                continue
            typ, event = record.get("type"), payload.get("type")
            if typ == "session_meta":
                # A forked session repeats its parent's header below its own;
                # Codex logs its requests under its own id.
                thread = thread or payload.get("id")
            elif typ == "turn_context":
                if payload.get("turn_id") != turn:
                    turn_setting = setting
                turn, model = payload.get("turn_id"), payload.get("model")
                request_start = _turn_start(record)
            elif typ == "event_msg" and event == "thread_settings_applied":
                settings = payload.get("thread_settings")
                # No tier is there until a speed is chosen; the log calls that "unset".
                tier = (settings.get("service_tier") or "unset") if isinstance(settings, dict) else None
                setting = SPEEDS.get(tier) if isinstance(tier, str) else None
                # A running turn keeps its speed; a change counts from the next one.
                turn_setting = turn_setting or setting
            elif typ == "event_msg" and event == "token_count":
                info = payload.get("info")
                total = info.get("total_token_usage") if isinstance(info, dict) else None
                if not isinstance(total, dict):
                    continue
                try:
                    current = tuple(int(total.get(k) or 0) for k in
                                    ("input_tokens", "cached_input_tokens", "output_tokens"))
                    at = _timestamp(record["timestamp"])
                except (KeyError, TypeError, ValueError):
                    continue
                if min(current) < 0:
                    continue
                # A context reset restarts the cumulative tally. Cached
                # input is a subset of input, and reasoning is in output.
                reset = previous is None or current[0] + current[2] < previous[0] + previous[2]
                delta = current if reset else tuple(max(0, a - b) for a, b in zip(current, previous))
                previous = current
                if not any(delta):
                    continue
                day = _report_date(model, request_start, at)
                request_start = at
                key = (turn, record["timestamp"], current)
                if key in seen or not model:
                    continue
                seen.add(key)  # inherited fork history counts once
                cached = min(delta[0], delta[1])
                yield UsageEvent(key, thread, turn, model, day, at, delta[0] - cached, cached, delta[2],
                                 (info.get("last_token_usage") or {}).get("input_tokens") or delta[0], turn_setting)


def speed_of(event: UsageEvent, modes: dict, now_ms) -> tuple:
    """(speed, billing) of a request.

    Codex's own log (`modes`, from lane_codex_speed.read_modes) records what each request
    ran at, but misses many. Those take the speed their session was set to when the turn
    began. Where the log knows the speed, the setting agrees on 96.9% of tokens and differs
    on 1.7%, mostly to the faster side (147,601 requests, 2026-12-23). A request too recent
    for the log stays unknown.
    """
    speed = billing = "unknown"
    for at, model, logged, account in modes.get(f"{event.thread}/{event.turn}", []):
        if at > event.at:
            break
        # Don't reuse an older tier when the model changes.
        speed, billing = (logged, account) if model == event.model else ("unknown", "unknown")
    if speed == "unknown" and event.at * 1000 <= now_ms - METADATA_GRACE_MS:
        speed = event.setting or "unknown"
    # Never bill an unsupported tier inherited from an earlier model.
    if event.model == "gpt-6.3-astra" and speed == "ultrafast":
        speed = "unknown"
    return speed, billing
