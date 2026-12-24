"""Per-day Codex speed split for every model (spec section 4.2) -- metadata only.

The requests and their speeds come from codex_sessions, as in the speed lane, but
kept for every model and returned as token counts per (local date, model, kind,
speed). The usage lane turns them into shares; unknown stays unknown.
"""

import math
from collections import defaultdict

from aiobs_collector.codex_sessions import speed_of, usage_events
from aiobs_collector.prices import rate_for


def speed_tokens(paths, modes: dict, since_date=None, now_ms=math.inf) -> dict:
    """-> {(local date, model, kind, speed): tokens}; kind is input (uncached),
    cache_read or output (reasoning included); speed is standard, fast,
    ultrafast or unknown. Astra 6.3 long requests use a separate long_context_
    kind so the daily split preserves both price tier and speed."""
    split = defaultdict(float)
    for event in usage_events(paths):
        if since_date is not None and event.day < since_date:
            continue
        speed, _billing = speed_of(event, modes, now_ms)
        prefix = ""
        if event.model == "gpt-6.3-astra" and event.prompt > rate_for(event.model, event.day).long_context_threshold:
            prefix = "long_context_"
        for kind, value in (("input", event.input), ("cache_read", event.cache_read), ("output", event.output)):
            if value:
                split[(event.day, event.model, prefix + kind, speed)] += value
    return dict(split)
