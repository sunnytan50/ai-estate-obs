"""Grok Bot weekly plan usage -- the only usage figure the Grok Bot app exposes.

The bots run on xAI's side, so there are no per-model token logs on this
machine. What exists is the plan's own weekly usage percentage and reset
time, in two local places: the Grok Bot desktop app's cache (refreshed when
the app reads its Usage section) and, optionally, a small JSON file another
tool writes from a live reading. The newest of the two is the current
state. Only the percentage and the two timestamps are read.

Work a bot hands to Claude Code, Codex or Droid on this machine is already
counted under those clients by the usage lane.

No reading at all is not a failure: the lane reports nothing and stays up.
"""

import base64
import json
import time
from datetime import datetime
from pathlib import Path

from aiobs_collector.core import Sample

USED = "aiobs_grok_plan_used_ratio"
RESETS = "aiobs_grok_plan_resets_at_seconds"
OBSERVED = "aiobs_grok_plan_observed_at_seconds"
PLAN_METRICS = frozenset({USED, RESETS, OBSERVED})
STATE_KEY = "lane:grok-plan:data"
DEFAULT_APP_DIR = "~/Library/Application Support/Grok Bot/sand-client-persistence"
DEFAULT_LIVE_FILE = "~/.local/state/grok-usage/live.json"
_CACHE_SUFFIX = "weekly-usage.cache"
_LABELS = {"window": "weekly"}


def _number(value):
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _reading(read_ms, percent, resets_ms):
    read_ms, percent, resets_ms = _number(read_ms), _number(percent), _number(resets_ms)
    if read_ms is None or percent is None or percent < 0:
        return None
    return {"read_ms": int(read_ms), "used": round(percent / 100.0, 6),
            "resets_ms": int(resets_ms) if resets_ms is not None else None}


def _blob_name(filename: str):
    """The app stores each cache entry in a file named by the base32 of its key."""
    stem = filename[:-5].upper()
    stem += "=" * ((8 - len(stem) % 8) % 8)
    try:
        return base64.b32decode(stem).decode("utf-8", "replace")
    except ValueError:
        return None


def read_app_cache(folder):
    """The newest weekly-usage reading in the Grok Bot app cache, or None."""
    folder = Path(folder)
    if not folder.is_dir():
        return None
    found = None
    for path in folder.iterdir():
        if not path.name.endswith(".blob") or not (_blob_name(path.name) or "").endswith(_CACHE_SUFFIX):
            continue
        try:
            value = json.loads(path.read_bytes()).get("value")
            reading = value.get("reading") if isinstance(value, dict) else None
            usage = reading.get("usage") if isinstance(reading, dict) else None
        except (OSError, ValueError, AttributeError):
            continue
        if isinstance(usage, dict):
            found = newest_reading(found, _reading(reading.get("readAtMs"), usage.get("percentUsed"),
                                                   usage.get("nextResetMs")))
    return found


def _iso_ms(stamp):
    try:
        return datetime.fromisoformat(str(stamp).replace("Z", "+00:00")).timestamp() * 1000
    except ValueError:
        return None


def read_live_file(path):
    """A reading another tool recorded as {percentUsed, readAt, nextReset} (ISO times), or None."""
    try:
        doc = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(doc, dict):
        return None
    return _reading(_iso_ms(doc.get("readAt")), doc.get("percentUsed"), _iso_ms(doc.get("nextReset")))


def newest_reading(*readings):
    best = None
    for reading in readings:
        if reading is not None and (best is None or reading["read_ms"] > best["read_ms"]):
            best = reading
    return best


def plan_samples(reading, now_ms: int) -> list:
    """Current gauges from the newest reading. A reset that has passed reads 0
    and has no reset time until a new reading arrives."""
    if reading is None:
        return []
    resets_ms = reading.get("resets_ms")
    rolled = resets_ms is not None and resets_ms <= now_ms
    samples = [Sample(USED, dict(_LABELS), 0.0 if rolled else reading["used"], now_ms)]
    if resets_ms is not None and not rolled:
        samples.append(Sample(RESETS, dict(_LABELS), resets_ms / 1000.0, now_ms))
    samples.append(Sample(OBSERVED, dict(_LABELS), reading["read_ms"] / 1000.0, now_ms))
    return samples


def _remembered(data):
    last = data.get("last") if isinstance(data, dict) else None
    if not isinstance(last, dict):
        return None
    return _reading(last.get("read_ms"), (_number(last.get("used")) or 0) * 100.0
                    if _number(last.get("used")) is not None else None, last.get("resets_ms"))


class GrokPlanLane:
    """Lane: the Grok Bot plan's weekly usage percentage and reset time."""

    name = "grok-plan"

    def collect(self, cfg: dict, state: dict) -> list:
        now_ms = int(time.time() * 1000)
        app_dir = Path(cfg.get("AIOBS_GROK_APP_DIR") or DEFAULT_APP_DIR).expanduser()
        live_file = Path(cfg.get("AIOBS_GROK_LIVE_FILE") or DEFAULT_LIVE_FILE).expanduser()
        reading = newest_reading(read_app_cache(app_dir), read_live_file(live_file),
                                 _remembered(state.get(STATE_KEY)))
        self.state_data = {"last": reading}
        return plan_samples(reading, now_ms)
