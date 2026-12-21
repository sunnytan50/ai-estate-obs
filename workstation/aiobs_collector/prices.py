"""Owned API list-price table for the usage lane.

Spec: docs/superpowers/specs/2026-10-05-aiobs-list-value-readable-dashboard-design.md (section 4.1).

Rates are USD per million tokens, copied from the vendors' own pricing pages:

    Anthropic  https://platform.claude.com/docs/en/about-claude/pricing  (fetched 2026-10-05; rechecked 2026-11-14)
    OpenAI     https://developers.openai.com/api/docs/pricing            (fetched 2026-10-05; rechecked 2026-11-14)
    OpenAI     https://developers.openai.com/api/docs/models/gpt-5.6-luna (fetched 2026-10-15)
    Moonshot   https://platform.kimi.ai/docs/pricing/chat                (fetched 2026-10-15)
    OpenAI     https://learn.chatgpt.com/docs/agent-configuration/speed  (fetched 2026-10-20)
    OpenAI     https://developers.openai.com/api/docs/models/gpt-6.2-astra and /gpt-6.2-sol (fetched 2026-11-28)
    Anthropic  the pricing page above, for Opus 5.6 and Sonnet 5.6       (fetched 2026-12-21)
    Google     https://ai.google.dev/gemini-api/docs/pricing             (fetched 2026-12-21)

Both main pricing pages were fetched again on 2026-11-28: no existing entry differed.

A model with no entry here has no official rate: the caller values it some
other way (tokscale's own estimate) and reports that share separately.

Change rule: never edit an existing entry to correct the past. A future
price change is a NEW entry with a later `since` (days before it keep the
old price); correcting a past price is a deliberate rebuild under a new
metric version.
"""

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Rate:
    """$/MTok for one model from `since` (a local YYYY-MM-DD date) onward."""

    input: float
    output: float  # reasoning tokens are billed as output
    cache_read: float
    cache_write_5m: float
    cache_write_1h: float
    speed_multipliers: tuple = ()  # e.g. (("fast", 2.0), ("ultrafast", 6.0))
    since: str = "2000-01-01"
    long_context_threshold: int = 0
    long_context_multiplier: float = 1.0
    long_context_output_multiplier: float | None = None

    def multiplier(self, speed: str) -> float:
        """Price multiplier for a speed tier; standard, unknown or unlisted -> 1.0."""
        return dict(self.speed_multipliers).get(speed, 1.0)


def _anthropic(inp, out, read=0.1, fast=None):
    # Cache writes: 1.25x input (5-minute TTL), 2x input (1-hour TTL).
    speeds = (("fast", fast),) if fast else ()
    return Rate(inp, out, inp * read, inp * 1.25, inp * 2.0, speeds)


def _openai(inp, cached, write, out, fast=None, ultrafast=None):
    speeds = tuple((name, m) for name, m in (("fast", fast), ("ultrafast", ultrafast)) if m)
    return Rate(inp, out, cached, write, write, speeds)


TABLE = {
    # Fable 5.2: official pricing/overview verified 2026-11-10; released Nov 9.
    # Standard $8/$40, cache read $0.20, writes $10/$16; Fast doubles all.
    "claude-fable-5-2": (Rate(8, 40, 0.20, 10, 16, (("fast", 2.0),),
                               since="2026-11-09"),),
    # Mythos 5.2 lists the same rates as Fable 5.2 (pricing page fetched 2026-11-28).
    "claude-mythos-5-2": (Rate(8, 40, 0.20, 10, 16, (("fast", 2.0),)),),
    # Anthropic. Cache read 0.1x input, except Fable 5.1 / Mythos 5.1 (0.025x)
    # and Opus 5.5 (0.05x). Fast mode: Opus 5.5 $8/$40 and Opus 5 $10/$50,
    # i.e. 2x, with the cache multipliers on top. Claude 4.6+ models have no
    # long-context surcharge; no Sonnet 4.5 request here exceeded 200K input
    # (checked 2026-10-05), so its long-context rate is not modelled.
    "claude-fable-5-1": (_anthropic(10, 50, read=0.025),),
    "claude-mythos-5-1": (_anthropic(10, 50, read=0.025),),
    "claude-opus-5-5": (_anthropic(4, 20, read=0.05, fast=2.0),),
    # Opus 5.6 and Sonnet 5.6: pricing page fetched 2026-12-21, first used here that day. Same rates
    # as 5.5: Opus $4/$20, cache read $0.20, writes $5/$8, Fast $8/$40; Sonnet $2/$10, cache read
    # $0.10, writes $2.50/$4, no Fast price listed.
    "claude-opus-5-6": (_anthropic(4, 20, read=0.05, fast=2.0),),
    "claude-sonnet-5-6": (_anthropic(2, 10, read=0.05),),
    # Sonnet 5.5 cache reads are 0.05x input ($0.10), not 0.1x: official pricing page checked
    # 2026-11-14. The corrected entry starts on the oldest day not yet frozen.
    "claude-sonnet-5-5": (_anthropic(2, 10), Rate(2, 10, 0.10, 2.5, 4.0, since="2026-11-13")),
    # Haiku 5.5 official overview/pricing fetched 2026-10-07.
    # All token categories cost 5x when the request prompt exceeds 100K.
    "claude-haiku-5-5": (Rate(0.10, 0.50, 0.01, 0.125, 0.20,
                                since="2026-10-07", long_context_threshold=100_000,
                                long_context_multiplier=5.0),),
    "claude-haiku-4-5": (_anthropic(1, 5),),
    "claude-fable-5": (_anthropic(10, 50),),
    "claude-opus-5": (_anthropic(5, 25, fast=2.0),),
    "claude-opus-4-8": (_anthropic(5, 25, fast=2.0),),  # fast $10/$50
    "claude-opus-4-7": (_anthropic(5, 25),),  # no fast mode
    "claude-sonnet-5": (_anthropic(2, 10),),
    "claude-sonnet-4-5": (_anthropic(3, 15),),
    "claude-haiku-3-5": (_anthropic(0.8, 4),),
    # OpenAI Standard tier: input / cached input / cache writes / output.
    # Fast = 2x every category; Ultrafast (Astra, and Sol from 2026-10-19) = 6x. Every Codex model
    # here runs with a 258,400-token window, so the >272K tier never applies.
    "gpt-6-astra": (_openai(10, 1, 12.5, 50, fast=2.0, ultrafast=6.0),),
    # https://developers.openai.com/api/docs/models/gpt-6.3-astra and /api/docs/pricing,
    # verified 2026-12-11. Fast only. Cache writes are 30 minutes and 12 hours.
    "gpt-6.3-astra": (Rate(8, 40, 0.40, 10, 20, (("fast", 2.0),),
                           long_context_threshold=272_000, long_context_multiplier=2.0,
                           long_context_output_multiplier=1.5),),
    # GPT-6.2 Astra and Sol: pricing page and model pages fetched 2026-11-28; first used here on
    # 2026-11-17. Cache writes: 30-minute price, then the 12-hour price. Fast is 2x. Ultrafast is
    # 3x through 2027-02-28 and 6x from 2027-03-01 (Pacific time; local days are used here).
    # Codex runs 6.2 Astra with a 258,400-token window (largest prompt seen 244,959 of 10,277
    # requests, 2026-11-28), so its >272K tier never applies and is not modelled.
    "gpt-6.2-astra": (Rate(8, 40, 0.40, 10, 20, (("fast", 2.0), ("ultrafast", 3.0))),
                      Rate(8, 40, 0.40, 10, 20, (("fast", 2.0), ("ultrafast", 6.0)), since="2027-03-01")),
    # Codex runs 6.2 Sol with a 475,000-token window and 40 of 534 requests exceeded 272K, so it
    # follows Terra: daily usage keeps its estimate; request-level speed data resolves the tier.
    "gpt-6.2-sol": (Rate(2, 10, 0.10, 2.5, 5, (("fast", 2.0), ("ultrafast", 3.0)),
                         long_context_threshold=272_000, long_context_multiplier=2.0,
                         long_context_output_multiplier=1.5),
                    Rate(2, 10, 0.10, 2.5, 5, (("fast", 2.0), ("ultrafast", 6.0)), since="2027-03-01",
                         long_context_threshold=272_000, long_context_multiplier=2.0,
                         long_context_output_multiplier=1.5)),
    # Sol Ultrafast (6x) was missing until 2026-10-20; the entry starts on the
    # oldest day not yet frozen, so frozen days keep the value they were pushed with.
    "gpt-6.1-sol": (_openai(2, 0.10, 2.5, 10, fast=2.0),
                    Rate(2, 10, 0.10, 2.5, 2.5, (("fast", 2.0), ("ultrafast", 6.0)), since="2026-10-19")),
    # Official model page fetched 2026-10-27. Daily usage keeps its estimate:
    # Terra requests can exceed 272K; only request-level speed data resolves the tier.
    "gpt-6.1-terra": (Rate(1, 5, 0.05, 1.25, 2.50, (("fast", 2.0),),
                            long_context_threshold=272_000, long_context_multiplier=2.0,
                            long_context_output_multiplier=1.5),),
    "gpt-6-luna": (_openai(0.10, 0.01, 0.125, 0.50, fast=2.0),),
    "gpt-5.6-sol": (_openai(4, 0.40, 5, 20),),
    "gpt-5.6-luna": (_openai(0.20, 0.02, 0.25, 1.20),),  # no Fast price is listed
    "gpt-5.3-codex": (_openai(1.75, 0.175, 1.75, 14, fast=2.0),),
    # Moonshot: cache writes 1x input (5-minute TTL), 2x (1-hour).
    "kimi-k3": (Rate(3.00, 15.00, 0.30, 3.00, 6.00),),
    # Google Gemini 4: pricing page fetched 2026-12-21. One flat rate, no prompt-size tier; thinking
    # is billed as output; cached input 0.05x. Cache writes cost plain input until 2027-01-11 and
    # 1.25x input from 2027-01-12. Entries start on the oldest day not yet frozen.
    "gemini-4-neon": (Rate(3, 15, 0.15, 3, 3, since="2026-12-21"),
                      Rate(3, 15, 0.15, 3.75, 3.75, since="2027-01-12")),
    "gemini-4-carbon": (Rate(4, 20, 0.20, 4, 4, since="2026-12-21"),
                        Rate(4, 20, 0.20, 5, 5, since="2027-01-12")),
    "gemini-4-hydrogen": (Rate(1.5, 7.5, 0.075, 1.5, 1.5, since="2026-12-21"),
                          Rate(1.5, 7.5, 0.075, 1.875, 1.875, since="2027-01-12")),
    # Deliberately absent: DeepSeek (priced by time of day; off-peak is half) and
    # gpt-5.5 (2x input past 272K, window unverified). Daily aggregates resolve
    # neither, so tokscale's estimate stays, flagged as such.
}

_DATE_SUFFIX = re.compile(r"-\d{8}$")
_HYPHENATED_GPT = re.compile(r"^gpt-(\d+)-(\d+)(-[a-z].*)?$")


def normalize_model(model: str) -> tuple:
    """A client's model id -> (table key, speed implied by the id).

    'anthropic/' and 'openai/' prefixes and Anthropic date suffixes are
    dropped; Droid's hyphenated GPT ids become dotted ('gpt-5-6-sol' ->
    'gpt-5.6-sol'); '-fast' and '-ultrafast' select a speed on the base model.
    """
    key = model.strip().lower()
    for prefix in ("anthropic/", "openai/"):
        if key.startswith(prefix):
            key = key[len(prefix):]
    speed = "standard"
    key = _DATE_SUFFIX.sub("", key)
    for suffix in ("ultrafast", "fast"):
        if key.endswith("-" + suffix):
            key, speed = key[: -len(suffix) - 1], suffix
            break
    key = _DATE_SUFFIX.sub("", key)
    match = _HYPHENATED_GPT.match(key)
    if match:
        key = f"gpt-{match.group(1)}.{match.group(2)}{match.group(3) or ''}"
    return key, speed


def rate_for(model: str, day: str):
    """The Rate in force on local `day` (YYYY-MM-DD) for `model`, else None."""
    key, _speed = normalize_model(model)
    current = None
    for entry in TABLE.get(key, ()):
        if entry.since <= day:
            current = entry
    return current


def value_usd(rate: Rate, tokens: dict, speed: str = "standard") -> float:
    """List-price USD for token counts keyed input / output / cache_read /
    cache_write_5m / cache_write_1h (missing keys count as zero)."""
    per_million = (
        tokens.get("input", 0) * rate.input
        + tokens.get("output", 0) * rate.output
        + tokens.get("cache_read", 0) * rate.cache_read
        + tokens.get("cache_write_5m", 0) * rate.cache_write_5m
        + tokens.get("cache_write_1h", 0) * rate.cache_write_1h
    )
    # These are subsets of the real token counts, marked per request before
    # daily aggregation; add only their premium, never count them twice.
    for kind in ("input", "output", "cache_read", "cache_write_5m", "cache_write_1h"):
        multiplier = (rate.long_context_output_multiplier if kind == "output"
                      and rate.long_context_output_multiplier is not None else rate.long_context_multiplier)
        per_million += tokens.get("long_context_" + kind, 0) * getattr(rate, kind) * (multiplier - 1)
    return per_million * rate.multiplier(speed) / 1e6
