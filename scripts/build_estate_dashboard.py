#!/usr/bin/env python3
"""Build hub/grafana/dashboards/estate.json -- the AI Estate overview.

    python3 scripts/build_estate_dashboard.py            # (re)write estate.json
    python3 scripts/build_estate_dashboard.py --check    # exit 1 when estate.json is stale
    python3 scripts/build_estate_dashboard.py --uid aiobs-estate-preview --out /tmp/preview.json

Spec: docs/superpowers/specs/2026-10-05-aiobs-list-value-readable-dashboard-design.md (section 5).
Layout: docs/handoffs/2026-12-23-dashboard-redesign.md. Two equal columns, so nothing is squeezed on a
laptop or a tablet and a phone simply stacks them: the total and its chart over time, eight figures, then one
table each for the clients, Claude Code, Codex and Droid. Everything else sits in folded sections, which
send no queries until they are opened.

Three rules keep every table inside its panel (workstation/tests/test_dashboards.py checks them):
- every column has a width or a minimum width, and one column at most is flexible (Grafana gives flexible
  columns equal shares, so a second one pushes the table past its edge);
- the widths add up to at most PHONE pixels, or ROW_PHONE inside a section, the space on a 360 px phone;
- a table of models has pages, so extra rows never scroll inside the panel.

The local-GPU panels are carried over verbatim, by panel id, from the current estate.json, so their verified
queries never drift; every other panel is generated here. Query rules (same test file): period totals subtract
the counter at the picked range's two ends with millisecond-exact anchors, a bar covers the time from its own start
to the next bar, and live cards pin now() inside the window.
"""

import argparse
import copy
import json
import os
import re
import sys
from urllib.parse import quote

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_OUT = os.path.join(ROOT, "hub", "grafana", "dashboards", "estate.json")
DS = {"type": "prometheus", "uid": "vm"}

VALUE = "aiobs_list_value_usd_total"
FALLBACK = "aiobs_list_value_fallback_usd_total"
TOKENS = "aiobs_usage_tokens_total"
OR_COST = "aiobs_cost_usd_total"
OR_TOKENS = "aiobs_tokens_total"
SPEED = "aiobs_codex_speed_tokens_v2_total"
SPEED_VALUE = "aiobs_codex_speed_value_usd_v2_total"
CLIENT_SPEED_VALUE = "aiobs_client_speed_value_usd_total"
LIMIT = "aiobs_codex_limit_used_ratio"
RESETS = "aiobs_codex_limit_resets_at_seconds"
CREDITS = "aiobs_codex_credits_balance"

GROK_USED = "aiobs_grok_plan_used_ratio"
GROK_RESETS = "aiobs_grok_plan_resets_at_seconds"
GROK_OBSERVED = "aiobs_grok_plan_observed_at_seconds"

COLORS = {"claude-code": "#d95926", "codex": "#3987e5", "droid": "#199e70",
          "grok": "#c98500", "openrouter": "#9085e9", "antigravity-cli": "#c2608f"}
# The same hues, dark enough for the white name inside a pill (4.9:1).
PILL_COLORS = {"claude-code": "#be4d20", "codex": "#2e71c1", "droid": "#12805a",
               "grok": "#9b6500", "openrouter": "#6f66b5", "antigravity-cli": "#ab547d"}
# What a person calls each client; the raw label stays the matcher so colours follow the entity.
# Their order is the order of the Client filter and of the stacked bars.
CLIENT_NAMES = {"claude-code": "Claude Code", "codex": "Codex", "droid": "Droid",
                "openrouter": "OpenRouter", "antigravity-cli": "Antigravity", "grok": "Grok CLI"}
# Model -> the name people use. The key is the id as canonical() leaves it: no vendor prefix, no speed suffix,
# no release stamp, and a dot in the version number. The order is the order of the Model filter.
MODEL_NAMES = {
    "claude-fable-5.2": "Fable 5.2", "claude-fable-5.1": "Fable 5.1", "claude-fable-5": "Fable 5",
    "claude-mythos-5.2": "Mythos 5.2", "claude-mythos-5.1": "Mythos 5.1",
    "claude-opus-5.6": "Opus 5.6", "claude-opus-5.5": "Opus 5.5", "claude-opus-5": "Opus 5",
    "claude-opus-4.8": "Opus 4.8", "claude-opus-4.7": "Opus 4.7",
    "claude-sonnet-5.6": "Sonnet 5.6", "claude-sonnet-5.5": "Sonnet 5.5", "claude-sonnet-5": "Sonnet 5",
    "claude-sonnet-4.6": "Sonnet 4.6", "claude-sonnet-4.5": "Sonnet 4.5",
    "claude-haiku-5.5": "Haiku 5.5", "claude-haiku-4.5": "Haiku 4.5", "claude-haiku-3.5": "Haiku 3.5",
    "gpt-6.3-astra": "GPT-6.3 Astra", "gpt-6.2-astra": "GPT-6.2 Astra", "gpt-6-astra": "GPT-6 Astra",
    "gpt-6.2-sol": "GPT-6.2 Sol", "gpt-6.1-sol": "GPT-6.1 Sol", "gpt-6-sol": "GPT-6 Sol",
    "gpt-6.1-terra": "GPT-6.1 Terra", "gpt-6-luna": "GPT-6 Luna",
    "gpt-5.6-sol": "GPT-5.6 Sol", "gpt-5.6-terra": "GPT-5.6 Terra", "gpt-5.6-luna": "GPT-5.6 Luna",
    "gpt-5.6-luna-pro": "GPT-5.6 Luna Pro", "gpt-5.5": "GPT-5.5", "gpt-5.4": "GPT-5.4",
    "gpt-5.4-mini": "GPT-5.4 Mini", "gpt-5.4-image-2": "GPT-5.4 Image 2",
    "gpt-5.3-codex": "GPT-5.3 Codex", "gpt-5.3-codex-spark": "GPT-5.3 Spark",
    "codex-auto-review": "Auto-review",
    "gemini-4-neon": "Gemini 4 Neon", "gemini-4-argon": "Gemini 4 Argon", "gemini-4-carbon": "Gemini 4 Carbon",
    "gemini-4-hydrogen": "Gemini 4 Hydrogen", "gemini-helium": "Gemini Helium",
    "gemini-3.5-flash": "Gemini 3.5 Flash", "gemini-3.1-pro-preview": "Gemini 3.1 Pro",
    "gemini-3.1-flash-lite": "Gemini 3.1 Flash Lite", "gemini-3-pro-image": "Gemini 3 Pro Image",
    "gemini-nano-banana-2.1": "Nano Banana 2.1",
    "grok-4.7": "Grok 4.7", "grok-4.6": "Grok 4.6",
    "kimi-k3.1-pro": "Kimi K3.1 Pro", "kimi-k3": "Kimi K3",
    "glm-5.4": "GLM 5.4", "glm-5.3": "GLM 5.3", "glm-5.3-flash": "GLM 5.3 Flash", "glm-5.2": "GLM 5.2",
    "glm-5.1": "GLM 5.1", "glm-4.7": "GLM 4.7",
    "deepseek-v4.1-flash": "DeepSeek V4.1 Flash", "deepseek-v4-pro": "DeepSeek V4 Pro",
    "deepseek-v4-flash": "DeepSeek V4 Flash", "deepseek-v4-flash-vision-exp": "DeepSeek V4 Vision",
    "minimax-m2.7": "MiniMax M2.7", "mimo-v2.6-pro": "MiMo 2.6 Pro", "mimo-v2.6-flash": "MiMo 2.6 Flash",
    "mimo-v2.6-pro-ultraspeed": "MiMo 2.6 Ultraspeed", "mercury-2.5": "Mercury 2.5",
    "nemotron-3-ultra": "Nemotron 3 Ultra", "qwen4-omlx": "Qwen4 (local)", "auto": "Droid Auto",
}
# Ids that need more than canonical()'s general rules (as those rules leave them) -> the canonical id.
MODEL_ALIASES = {"openrouter-deepseek-v4.1-flash-3": "deepseek-v4.1-flash", "z-ai-glm-4.7-0": "glm-4.7",
                 "gemini-3-pro-image-preview": "gemini-3-pro-image"}
# What each data feed brings in, for the Data feeds section (the lane name is the collector's own).
FEED_NAMES = {"usage": "Tokens and value", "client-speed": "Client speeds", "codex-speed": "Codex speeds",
              "codex-limits": "Codex limits", "grok-plan": "Grok bots plan", "openrouter": "OpenRouter bill",
              "tokscale": "Token cross-check", "gpu": "GPU box", "llm": "Local AI server"}
ACCENT, MUTED, GOOD, WARN, BAD = "#3a9abb", "#898781", "#0ca30c", "#a87900", "#d03b3b"
USD = "currency:financial:$"  # whole dollars with separators ("$22,532"); currencyUSD shortens to "$22.5K"
COUNT = "count:"  # "33.4B", not "33.4 Bil"

# The room a table has on a 360 px wide phone: at the top level, and inside a section (which Grafana indents).
PHONE, ROW_PHONE = 318, 294
# The width that shows the longest name in MODEL_NAMES on one line. No name may wrap: Grafana fits a page of rows to
# the average row height, so a page with a few taller rows would scroll.
ANY_MODEL = 156

# The Model filter's choices are patterns, so they are joined as they are (`pipe`), not escaped.
FILTER = 'provider=~"$provider",model=~"${model:pipe}"'
SEL = 'origin="client",' + FILTER
SEL_OR = 'origin="client",provider="openrouter",' + FILTER
CODEX_SEL = 'origin="client",provider="codex",' + FILTER
TO, FROM = "(${__to} / 1000)", "(${__from} / 1000)"
# The period it is compared with: as long, and just before it. Under a day that would be the evening before, so it is
# the same hours of the day before instead.
BACK = "clamp_min(${__to} - ${__from}, 86400000)"
BEFORE_FROM, BEFORE_TO = f"((${{__from}} - {BACK}) / 1000)", f"((${{__to}} - {BACK}) / 1000)"
DAYS = "((${__to} - ${__from}) / 86400000)"
# Dubai is UTC+04:00 year-round. Date formatting variables can inherit
# the viewer's time zone, so calculate the Today card from UTC directly.
REPORTING_ZONE = "Asia/Dubai"
OFFSET = 4 * 3600
MIDNIGHT = f"(floor((now() + {OFFSET}) / 86400) * 86400 - {OFFSET})"
# Anchor each source window: an outer @ now() makes VictoriaMetrics round the
# expression's implicit subquery, delaying recovery and outage indications.
PIPELINE = ("((sum((1 - last_over_time(aiobs_lane_up[20m] @ now()))"
            " or (last_over_time(aiobs_lane_up[30d] @ now()) * 0 + 1)) or vector(0))"
            " + (sum((1 - max(last_over_time(up{job=\"gpu\"}[2m] @ now())))"
            " or (max(last_over_time(up{job=\"gpu\"}[30d] @ now())) * 0 + 1)) or vector(0)))")

# Carried-over panels: id -> (x, y offset inside the section, w, h).
LOCAL_PANELS = {24: (0, 0, 6, 4), 25: (6, 0, 18, 2), 29: (6, 2, 18, 2), 3: (0, 4, 8, 8), 5: (8, 4, 8, 8),
                4: (16, 4, 8, 8), 19: (0, 12, 8, 8), 28: (8, 12, 8, 8), 8: (16, 12, 8, 8)}

# The periods to pick from: the name in the period list, the button at the top, start and end. They begin at midnight,
# so that the first bar is a whole day and the bars add up to the total.
PERIODS = (("Today", "Today", "now/d", "now"), ("Yesterday", "", "now-1d/d", "now-1d/d"),
           ("Last 7 days", "7 days", "now-6d/d", "now"), ("Last 30 days", "30 days", "now-29d/d", "now"),
           ("This month", "This month", "now/M", "now"), ("Last month", "Last month", "now-1M/M", "now-1M/M"),
           ("Last 90 days", "", "now-89d/d", "now"))
NOTHING = "Nothing for this period and filter"
TEXT = {
    "value": "What this period's AI usage would cost at the vendors' official API prices: Claude Code, Codex and "
             "Droid, with Fast and Ultrafast at their higher rates, plus the real OpenRouter bill. Claude Code and "
             "Codex are subscriptions, so this is value used, not money charged. The arrow compares it with the "
             "amount in the line above: the equally long period just before, or, under a day, the same hours of the "
             "day before.",
    "today": "API value since midnight in Dubai, whatever period is picked.",
    "average": "This period's API value divided by its number of days. Under a day, it is simply the value so far.",
    "tokens": "Every token in this period, including context read again from the cache, which is usually most of "
              "them.",
    "limit": "Share of the Codex weekly limit used, as OpenAI reported it on your latest Codex request. It reads 0% "
             "once a reset has passed, until Codex is used again.",
    "resets": "Time left until the Codex weekly limit resets.",
    "credits": "Purchased Codex credits left, as of your latest Codex request.",
    "feeds": "Whether everything this page needs is arriving: each data feed within 20 minutes, the GPU box within "
             "2. The Data feeds section at the bottom shows each one.",
    "over_time": "API value by client. Each bar covers one to three hours for a single day, a day for a week or a "
                 "month, and a week for longer periods. The label is when the bar starts, in Dubai time, and the last "
                 "bar is still filling.",
    "clients": "Every tool this page tracks, whether or not it was used in this period. Value is at official API "
               "prices (for OpenRouter, its real bill), and Share is its part of the total. Last used is how long "
               "ago, whatever period is picked.",
    "claude": "Every model Claude Code used in this period: desktop app, command line and background sessions, both "
              "logins. Value is at official API prices. Fast is the share of that value that ran in fast mode.",
    "codex": "Every model Codex used in this period, in the ChatGPT desktop app and on the command line. Value is at "
             "official API prices. Fast and Ultrafast are the shares of that value that ran at those speeds. 'n/a' "
             "means the speeds are not on record for this period. Auto-review is Codex checking its own work.",
    "droid": "Every model Droid used in this period. Value is at official API prices, or an estimate when the vendor "
             "lists none. Fast is the share of that value that ran on a faster version of the model. 'no price' means "
             "the tokens are counted but nobody publishes a price: Droid Auto does not say which model answered.",
    "models_used": "Different models used in this period, across all clients.",
    "openrouter": "Real money OpenRouter billed in this period. It is part of the API value.",
    "official": "Share of this period's API value that uses the vendors' own list prices. The rest is estimated, and "
                "'Priced on an estimate' below lists it.",
    "estimated": "API value in this period that rests on an estimate instead of an official price.",
    "per_model": "The six biggest models of the period and all others together, all clients combined. Versions of one "
                 "model are shades of one colour. Each bar covers the same stretch as in the chart at the top.",
    "by_speed": "API value of Codex, Claude Code and Droid by model and speed. 'n/a' is value whose speed is not on "
                "record.",
    "all_models": "Every model used in this period, all clients together. Value is at official API prices (for "
                  "OpenRouter, its real bill). Per 1M is the average price of a million of the model's tokens, cache "
                  "reads included.",
    "openrouter_models": "Every model used through OpenRouter in this period, with what OpenRouter really billed.",
    "antigravity": "Every model Antigravity used in this period, from its own session files. Value is at official API "
                   "prices.",
    "grok_cli": "Every model Grok CLI used in this period, from its own session files. Value is at official API "
                "prices.",
    "estimates": "Models whose value is estimated, in part or in full: the vendor's price was not on file at the "
                 "time, or it depends on the size of each request, which daily totals do not show (GPT-6.2 Sol). "
                 "Estimate is that part of the value, and Share is how much of the model's value it is.",
    "tokens_time": "Tokens by client. The label is when each bar starts, in Dubai time, and the last bar is still "
                   "filling.",
    "kinds": "Where this period's tokens went. Cache reads are context sent again from the provider's cache, billed "
             "at a fraction of the input price.",
    "tokens_model": "Tokens per model in this period, all clients together. Output includes the model's reasoning.",
    "tokens_speed": "Codex tokens by model and speed. 'n/a' is use whose speed is not on record.",
    "limit_chart": "Share of the Codex weekly limit used over time. It drops to 0% at each reset, and OpenAI "
                   "sometimes resets it early.",
    "credit_chart": "Purchased Codex credits left over time.",
    "grok": "The Grok Bot plan's own weekly usage figure, read from the Grok Bot app on this Mac. The bots run at "
            "xAI, which shares no token counts. Work a bot hands to Claude Code, Codex or Droid on this Mac is "
            "counted under those clients.",
    "grok_resets": "Time left until the Grok Bot plan's weekly usage resets.",
    "grok_read": "How long ago the Grok Bot app last checked its usage.",
    "feed_table": "Each source of this page's numbers. Up means it delivered within the last 20 minutes (the GPU "
                  "box and the local AI server: 2 minutes). Client speeds are those of Claude Code and Droid. The "
                  "local AI server is often switched off on purpose, so Off is not a fault.",
    "feed_history": "When each source delivered over the picked period, and which engine the local AI server ran. "
                    "Blank means nothing arrived at all, for example while the Mac or the GPU box was off.",
    "hermes": "Tokens of the Hermes agent by model. It mixes local and cloud models, so it is never added to the "
              "totals above.",
}

ABOUT = {
    "What the numbers mean": """\
**API value** is what your usage would cost at each vendor's official API price. Claude Code and Codex are
subscriptions, so it is value used, not money charged. OpenRouter is the one real bill.

**The arrow** compares the big number with the amount in the line above it.

**Fast** and **Ultrafast** are the shares of a model's value that ran at those speeds. The dollars are under Models in
detail.

**<$1** is under a dollar. **–** is none. **n/a** is not on record.

**Client** and **Model** at the top narrow down everything about usage. The plan limits, the GPU box, Hermes and the
data feeds stay as they are.
""",
    "What is counted": """\
- **Claude Code**: the desktop app, the command line and background sessions, both logins
- **Codex**: the ChatGPT desktop app and the Codex command line
- **Droid**: every session and every model
- **OpenRouter**: its own billing records
- **Antigravity** and **Grok CLI**: their own session files

Checked on 23 Dec 2026 against the raw logs. Claude Code matched exactly over seven days, Codex to within 0.3% over
four, and all 21 models in Droid's files are here.
""",
    "What is not counted, and why": """\
- **Chats on the web or a phone** (ChatGPT, Claude) and cloud coding sessions: they run elsewhere, so this Mac has
  no log of them
- **Some Codex helper threads**, about 1% of its tokens: Codex never saves them
- **Grok bots**: xAI shares only a weekly plan figure, shown under Plans and limits
- **Grok Build**: its files hold no token counts
- **Hermes**: it mixes local and cloud models, so it has its own chart under Data feeds
- **Droid Auto**: its tokens count, but it has no price because Droid does not say which model answered
""",
    "Prices and settled days": """\
Prices come from the vendors' own price pages, with Fast, Ultrafast, cache and long-context rates. Where there is
none, the value is an estimate by tokscale, an open-source tool. Models in detail lists those models.

A day's numbers freeze after two days, so clearing old logs cannot change history. Days run midnight to midnight in
Dubai.

Droid keeps one total per session. One that runs past midnight falls on a single day, and one with several models is
booked under one of them.

**Codex speeds** come from Codex's session files. Where those are more than 5% off a model's tokens, as on 17 November
2026, the speeds read n/a.
""",
}


def period(metric, sel, by=None, start=FROM, end=TO):
    """Counter growth over the picked range: the counter at its end minus at its start."""
    end = f"max_over_time({metric}{{{sel}}}[400d] @ {end})"
    start = f"max_over_time({metric}{{{sel}}}[400d] @ {start})"
    inner = f"{end} - ({start} or {end} * 0)"
    return f"sum by ({by})({inner})" if by else f"sum({inner})"


def client_speed_split(sel):
    """Provider/model joins prevent the same model in two clients mixing.

    A model absent from retained speed history still appears, with "none" for its speed.
    """
    weights = period(CLIENT_SPEED_VALUE, sel, "provider,model,speed")
    total = period(CLIENT_SPEED_VALUE, sel, "provider,model")
    value = period(VALUE, sel, "provider,model")
    split = f"({weights} / on(provider,model) group_left() ({total} > 0)) * on(provider,model) group_left {value}"
    missing = f'label_replace(({value} unless on(provider,model) ({total} > 0)), "speed", "none", "model", ".*")'
    return f"({split}) or ({missing})"


def codex_speed_split(sel, weight=SPEED_VALUE, amount=VALUE):
    """`amount` per Codex model and speed. A model whose speeds are not on record appears with "none".

    The speed feed only gives the proportions, and only when the two feeds agree on a model's tokens to within 5% for
    the period: it reads Codex's own session files, and some were deleted before their day was closed. Of the 186
    models and days up to 22 Dec 2026 this leaves out four, three of them on 17 Nov.
    """
    agree = f"(abs({period(SPEED, sel, 'model')} / on(model) {period(TOKENS, sel, 'model')} - 1) < 0.05)"
    # A model that only has "unknown" in the speed feed is not on record either.
    known = f"""({period(weight, sel + ',speed!="unknown"', 'model')} > 0)"""
    total = f"({period(weight, sel, 'model')} and on(model) {known} and on(model) {agree})"
    whole = period(amount, sel, "model")
    split = f"({period(weight, sel, 'model,speed')} / on(model) group_left() {total}) * on(model) group_left() {whole}"
    missing = f'label_replace(({whole} unless on(model) {total}), "speed", "none", "model", ".*")'
    return f"({split}) or ({missing})"


def since_midnight(metric, sel):
    end = f"max_over_time({metric}{{{sel}}}[400d] @ now())"
    start = f"max_over_time({metric}{{{sel}}}[400d] @ {MIDNIGHT})"
    return f"sum({end} - ({start} or {end} * 0))"


def over_time(metric, sel, by):
    """What each bar's own stretch of time added: the bar drawn at T covers T up to the next bar. Bars start at fixed
    moments (weekly ones on a Thursday), so the first and the last are cut where the period starts and ends: that way
    the bars of any period add up to its total."""
    counter = f"max_over_time({metric}{{{sel}}}[400d]"
    early, late = f"(time() < {FROM})", f"(time() + $__interval_ms / 1000 > {TO})"
    here = f"(({counter}) ifnot {early}) or ({counter} @ {FROM}) if {early}))"
    ahead = f"(({counter} offset -$__interval) ifnot {late}) or ({counter} @ {TO}) if {late}))"
    return f"(sum by ({by})({ahead} - ({here} or {ahead} * 0)) > 0)"


def filled(query, label):
    """A zero where a series has no value, so that a day without use keeps its place on the axis. The sum changes no
    number: it drops the series left without any value, which `default` would draw, and list in the legend, as zeros.
    `default` also turns "nothing at all" into a line of zeros; that one has no `label`, so it goes."""
    return f'label_match(sum by ({label})({query}) default 0,"{label}",".+")'


def union(a, b):
    """Two series sets whose label sets never overlap (the provider differs)."""
    return f"({a} or {b})"


def add(a, b):
    """Two series sets that may share label sets: their sum, keeping one-sided series."""
    return f"(({a} or {b} * 0) + ({b} or {a} * 0))"


def scalar_sum(a, b):
    return f"({a} or vector(0)) + ({b} or vector(0))"


def target(ref, expr, legend, instant=False, table=False):
    t = {"datasource": DS, "refId": ref, "expr": expr, "legendFormat": legend,
         "instant": instant, "range": not instant}
    if table:
        t["format"] = "table"
    return t


def steps(*pairs):
    return {"mode": "absolute", "steps": [{"color": color, "value": value} for value, color in pairs]}


def override(name, *props, regexp=False):
    return {"matcher": {"id": "byRegexp" if regexp else "byName", "options": name},
            "properties": [{"id": key, "value": value} for key, value in props]}


def pairs(names):
    """{"a": "b"} as the argument list label_map() takes."""
    return ",".join(f'"{old}","{new}"' for old, new in names.items())


def tidy(query):
    """Model ids without the vendor prefix, speed suffix and release stamp, and with a dot in the version."""
    query = f'label_transform({query},"model","^[^/]+/|(-(fast|ultrafast|[0-9]{{4}}))+$","")'
    return f'label_transform({query},"model","([0-9])-([0-9])","$1.$2")'


def canonical(query):
    """tidy() with the odd ids folded in, so each model has exactly one id."""
    return f'label_map({tidy(query)},"model",{pairs(MODEL_ALIASES)})'


def named(query, families=("",)):
    """The same series with everyday model names; a model without one keeps its tidy id. `families` limits the
    list to the ids one client can have, which keeps the query short."""
    names = {**MODEL_NAMES, **{alias: MODEL_NAMES[model] for alias, model in MODEL_ALIASES.items()}}
    return f'label_map({tidy(query)},"model",{pairs({i: n for i, n in names.items() if i.startswith(families)})})'


def model_pattern(model):
    """The Model filter's pattern for one model: every raw id that canonical() turns into it."""
    ids = [model] + [alias for alias, target_id in MODEL_ALIASES.items() if target_id == model]
    forms = "|".join(re.sub(r"(?<=[0-9])\.(?=[0-9])", "[.-]", i) for i in ids)
    return f"(?:[^/]+/)?(?:{forms})(?:-fast|-ultrafast|-[0-9]{{4}})*"


def tagged(label, **queries):
    """Several queries as one, each told apart by `label`: one request, and one pivot turns them into columns."""
    return " or ".join(f'label_set({query},"{label}","{value}")' for value, query in queries.items())


def fixed(color):
    return ("color", {"mode": "fixed", "fixedColor": color})


def panel(pid, kind, pos, title, text, targets, options, defaults, overrides=(), **extra):
    x, y, w, h = pos
    return {"id": pid, "type": kind, "title": title, "description": text, "datasource": DS,
            "gridPos": {"x": x, "y": y, "w": w, "h": h}, "targets": targets, "options": options,
            "fieldConfig": {"defaults": {"mappings": [], "thresholds": steps((None, "green")), **defaults},
                            "overrides": list(overrides)}, **extra}


def stat_options(value_size, **more):
    return {"reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False}, "orientation": "vertical",
            "textMode": "value_and_name", "wideLayout": False, "colorMode": "value", "graphMode": "none",
            "justifyMode": "auto", "showPercentChange": False, "text": {"valueSize": value_size, "titleSize": 13},
            **more}


# Under a dollar, but not nothing.
UNDER_A_DOLLAR = {"type": "range", "options": {"from": 0.000001, "to": 0.9999, "result": {"text": "<$1", "index": 0}}}


MONEY = (("unit", USD), ("decimals", 0), ("mappings", [UNDER_A_DOLLAR]))
AMOUNT = (("unit", COUNT), ("decimals", 1), ("mappings", [
    {"type": "value", "options": {"0": {"text": "0", "index": 0}}}]))
CENTS = (("unit", USD), ("decimals", 2), ("mappings", [
    {"type": "range", "options": {"from": 0.000001, "to": 0.004999, "result": {"text": "<$0.01", "index": 0}}},
    {"type": "value", "options": {"0": {"text": "$0", "index": 1}}},
    {"type": "special", "options": {"match": "null+nan", "result": {"text": "–", "color": MUTED, "index": 2}}}]))


def money(zero="–"):
    """Whole dollars. Under a dollar reads "<$1", and none at all reads `zero`."""
    none = {"text": zero, "color": MUTED}
    return (("unit", USD), ("decimals", 0), ("custom.align", "right"), ("mappings", [
        UNDER_A_DOLLAR,
        {"type": "range", "options": {"from": -0.000001, "to": 0.000001, "result": {**none, "index": 1}}},
        {"type": "special", "options": {"match": "null+nan", "result": {"text": "–", "color": MUTED, "index": 2}}}]))


def count(decimals):
    """A plain number, right-aligned; none at all reads "–"."""
    return (("unit", COUNT if decimals else "none"), ("decimals", decimals), ("custom.align", "right"), ("mappings", [
        {"type": "value", "options": {"0": {"text": "–", "color": MUTED, "index": 0}}},
        {"type": "special", "options": {"match": "null+nan", "result": {"text": "–", "color": MUTED, "index": 1}}}]))


def ago():
    """How long ago, in whole units. Grafana only writes plurals ("1 hours"), so each singular has its own text."""
    units = {"1 min": 60, "1 hour": 3600, "1 day": 86400, "1 week": 604800, "1 year": 31536000}
    return (("unit", "s"), ("decimals", 0), ("custom.align", "right"), ("mappings", [
        *({"type": "range", "options": {"from": size, "to": 1.5 * size - 0.001, "result": {"text": text, "index": i}}}
          for i, (text, size) in enumerate(units.items())),
        {"type": "special", "options": {"match": "null+nan", "result": {"text": "–", "color": MUTED, "index": 5}}}]))


def share(unknown="–"):
    """A part of a total. "100%" is the widest it gets, however large the amounts grow. `unknown` stands where there
    is nothing to divide by."""
    return (("unit", "percentunit"), ("decimals", 0), ("custom.align", "right"), ("mappings", [
        {"type": "range", "options": {"from": 0.000001, "to": 0.004999, "result": {"text": "<1%", "index": 0}}},
        {"type": "value", "options": {"0": {"text": "–", "color": MUTED, "index": 1}}},
        {"type": "special",
         "options": {"match": "null+nan", "result": {"text": unknown, "color": MUTED, "index": 2}}}]))


def figures(pid, pos, *values, size=20):
    """A slim card of a few figures side by side, each under its own name: (name, TEXT key, query, properties)."""
    return panel(pid, "stat", pos, "", "\n\n".join(f"**{name}:** {TEXT[key]}" for name, key, _, _ in values),
                 [target(chr(65 + i), query, name, instant=True) for i, (name, _, query, _) in enumerate(values)],
                 stat_options(size), {"color": {"mode": "fixed", "fixedColor": "text"}, "noValue": "–"},
                 [override(name, *props) for name, _, _, props in values if props])


def limits(*levels):
    return (("color", {"mode": "thresholds"}), ("thresholds", steps(*levels)))


BAR_FIELD = {"lineWidth": 0, "fillOpacity": 90, "gradientMode": "none", "axisPlacement": "auto",
             "axisBorderShow": False, "axisCenteredZero": False, "axisColorMode": "text", "axisSoftMin": 0,
             "axisGridShow": True, "scaleDistribution": {"type": "linear"},
             "thresholdsStyle": {"mode": "off"}, "hideFrom": {"legend": False, "tooltip": False, "viz": False}}


def client_colors():
    return [override(client, fixed(color), ("displayName", CLIENT_NAMES[client])) for client, color in COLORS.items()]


def in_client_order(query):
    """The stack and the legend always list the clients in the same order, biggest names first."""
    order = pairs({client: str(i) for i, client in enumerate(CLIENT_NAMES)})
    return f'sort_by_label(label_map(label_copy({query},"provider","order"),"order",{order}),"order")'


def axis(*formats):
    """The words under a chart: (condition on the period, format) pairs, as a query. Grafana's own dates put the
    month first, so 1 December reads as 12/01."""
    return " or ".join(f'label_set(1 if ({when}),"axis","time:{form}")' for when, form in formats)


HOUR, DAY_HOUR, DAY = "HH:mm", "ddd HH:mm", "D MMM"  # 14:00, Sat 14:00, 5 Dec
# Bars are named by the time they start at; a line's axis has a mark every few hours up to three days.
BAR_AXIS = axis(("$__range_s <= 86400", HOUR), ("$__range_s > 86400 and $__interval_ms < 86400000", DAY_HOUR),
                ("$__interval_ms >= 86400000", DAY))
LINE_AXIS = axis(("$__range_s <= 86400", HOUR), ("$__range_s > 86400 and $__range_s <= 259200", DAY_HOUR),
                 ("$__range_s > 259200", DAY))
DATED = {"id": "configFromData", "options": {"configRefId": "axis", "applyTo": {"id": "byType", "options": "time"},
                                             "mappings": [{"fieldName": "axis", "handlerKey": "unit"}]}}


def dated(query):
    """The request that names the dates under a chart; DATED applies it."""
    return target("axis", query, "", instant=True, table=True)


def bars(pid, pos, title, text, query, legend, unit, decimals, overrides, empty=NOTHING):
    """Stacked bars. Grafana picks their size from the period: about a sixth of it, rounded to a whole number of
    hours, a day or a week. Up to a day that gives bars of 1 to 3 hours, from six days on one per day, and from six
    weeks on one per week. It must never give 50 daily bars: from 50 points on, VictoriaMetrics moves the start of
    every day to midnight UTC."""
    return panel(pid, "barchart", pos, title, text, [target("A", query, legend), dated(BAR_AXIS)],
                 {"orientation": "vertical", "xField": "Time", "xTickLabelRotation": 0, "xTickLabelSpacing": 80,
                  "showValue": "never", "stacking": "normal", "groupWidth": 0.72, "barWidth": 0.9, "barRadius": 0,
                  "fullHighlight": True,
                  "legend": {"showLegend": True, "displayMode": "list", "placement": "bottom", "calcs": []},
                  "tooltip": {"mode": "multi", "sort": "desc", "hideZeros": True}},
                 {"color": {"mode": "palette-classic-by-name"}, "unit": unit, "min": 0,
                  **({} if decimals is None else {"decimals": decimals}),
                  "custom": copy.deepcopy(BAR_FIELD), "noValue": empty},
                 [override("Time", ("noValue", ""))] + overrides, interval="1h", maxDataPoints=6,
                 transformations=[DATED, {"id": "joinByField", "options": {"byField": "Time", "mode": "outer"}}])


def column(name, *props, width=None, least=None):
    """A table column: `width` fixes it; `least` lets it stretch, but never below that many pixels."""
    return override(name, ("custom.width", width) if width else ("custom.minWidth", least), *props)


PILL = ("custom.cellOptions", {"type": "pill"})
WRAP = ("custom.cellOptions", {"type": "auto", "wrapText": True})


def client_pills():
    """The pill takes its colour from the text it shows, so that text is mapped to the colour as well."""
    options = {}
    for i, (client, color) in enumerate(PILL_COLORS.items()):
        options[client] = {"text": CLIENT_NAMES[client], "color": color, "index": 2 * i}
        options.setdefault(CLIENT_NAMES[client], {"color": color, "index": 2 * i + 1})
    return ("mappings", [{"type": "value", "options": options}])


def table(pid, pos, title, text, query, columns, transformations, empty=NOTHING, pages=True):
    return panel(pid, "table", pos, title, text, [target("A", query, "", instant=True)],
                 {"showHeader": True, "cellHeight": "sm", **({"enablePagination": True} if pages else {})},
                 {"color": {"mode": "thresholds"}, "thresholds": steps((None, "text")), "noValue": empty,
                  "custom": {"align": "auto", "cellOptions": {"type": "auto"}, "filterable": False, "inspect": False}},
                 columns, transformations=transformations)


def summed(name, parts=()):
    """A column with the sum of the columns named in `parts` (one that is missing counts as 0), or of all of them."""
    return {"id": "calculateField", "options": {"mode": "reduceRow", "alias": name, "reduce": {
        "reducer": "sum", **({"include": list(parts)} if parts else {})}}}


def quotient(name, top, bottom):
    def side(field):
        return {"matcher": {"id": "byName", "options": field}}
    return {"id": "calculateField", "options": {"mode": "binary", "alias": name, "binary": {
        "left": side(top), "operator": "/", "right": side(bottom)}}}


def rows_by(*labels):
    """The first steps of every table: one row per series, with its labels and its value ("Amount").

    The data source could return a table itself, but it marks every name in it as something to filter by. Grafana then
    shows two funnels in a cell that is touched, and one tap on them adds a filter that no query here understands: the
    whole page goes empty. Grouping changes nothing, except that an empty answer leaves the table without columns."""
    return [{"id": "reduce", "options": {"mode": "seriesToRows", "reducers": ["lastNotNull"], "labelsToFields": True}},
            {"id": "groupBy", "options": {"fields": {
                **{label: {"aggregations": [], "operation": "groupby"} for label in labels},
                "Last *": {"aggregations": ["lastNotNull"], "operation": "aggregate"}}}},
            {"id": "organize", "options": {"excludeByName": {}, "indexByName": {},
                                           "renameByName": {"Last * (lastNotNull)": "Amount"}}}]


def pivot(label, shown, sort, hidden=(), extra=(), row="model", name="Model"):
    """One line per `row` label and one column per value of `label`. `shown` maps those values to column names, in
    order; `extra` are steps that add columns, whose names come after them. The biggest `sort` comes first; it may be
    one of the `hidden` columns."""
    corner = f"{row}\\{label}"
    order = [corner, *shown, *(step["options"]["alias"] for step in extra)]
    return [*rows_by(row, label),
            {"id": "groupingToMatrix", "options": {"columnField": label, "rowField": row, "valueField": "Amount",
                                                   "emptyValue": "null"}},
            *extra,
            {"id": "sortBy", "options": {"sort": [{"field": sort, "desc": True}]}},
            {"id": "organize", "options": {"excludeByName": {column: True for column in hidden},
                                           "indexByName": {column: i for i, column in enumerate(order)},
                                           "renameByName": {corner: name, **shown}}}]


def by_speed(total, ultrafast):
    """The pivot of a table by speed: the total, and the shares of what is on record that ran faster than standard.
    Where nothing is on record the share is 0 / 0, which reads "n/a"."""
    known = ("standard", "fast", "ultrafast", "unknown")
    faster = {"Fast": "fast", **({"Ultrafast": "ultrafast"} if ultrafast else {})}
    # A speed nobody used has no column of its own, so each share is taken from a sum, which always exists.
    return pivot("speed", {}, total, hidden=(*known, "none", "on record", *(f"in {name}" for name in faster)), extra=[
        summed(total), summed("on record", known), *(summed(f"in {name}", [speed]) for name, speed in faster.items()),
        *(quotient(name, f"in {name}", "on record") for name in faster)])


def plain(label, name, amount):
    """One row per `label`, called `name`, with one figure called `amount`; the biggest comes first."""
    out = rows_by(label)
    out[-1]["options"] = {"excludeByName": {}, "indexByName": {label: 0, "Last * (lastNotNull)": 1},
                          "renameByName": {label: name, "Last * (lastNotNull)": amount}}
    return [*out, {"id": "sortBy", "options": {"sort": [{"field": amount, "desc": True}]}}]


def speeds(split, used, families, ultrafast):
    """A client's value by model and speed, plus a zero for every model that was used but has no price, so that no
    model is ever left out."""
    query = named(f'(({split}) > 0) or label_set(({used} > 0) * 0,"speed","none")', families)
    if not ultrafast:  # Droid sells one faster speed, whichever name the model has
        query = f'label_map({query},"speed","ultrafast","fast")'
    return f"sum by (model,speed)({query})"


# The columns of a table by speed. "n/a": the model's speeds are not on record for this period.
FAST = {"Fast": column("Fast", *share("n/a"), width=52), "Ultrafast": column("Ultrafast", *share("n/a"), width=71)}


def client_table(pid, pos, title, key, client, split, families, model_width):
    """One client, one row per model: its value, and the share of it that ran faster than standard."""
    codex = client == "codex"
    used = period(TOKENS, f'{SEL},provider="{client}"', "model")
    return table(pid, pos, title, TEXT[key], speeds(split, used, families, ultrafast=codex),
                 [column("Model", WRAP, least=model_width), column("Value", *money("no price"), width=75),
                  FAST["Fast"], *([FAST["Ultrafast"]] if codex else [])], by_speed("Value", ultrafast=codex))


def section(pid, y, title, *panels):
    """A folded section. Its panels send no queries until it is opened."""
    for item in panels:
        item["gridPos"]["y"] += y + 1
    return {"id": pid, "type": "row", "title": title, "collapsed": True,
            "gridPos": {"x": 0, "y": y, "w": 24, "h": 1}, "panels": list(panels)}


def markdown(pid, pos, title, content):
    x, y, w, h = pos
    return {"id": pid, "type": "text", "title": title, "gridPos": {"x": x, "y": y, "w": w, "h": h},
            "options": {"mode": "markdown", "content": content}}


BY = "provider,model"


def period_dates():
    """The period as text, "1 Dec to 23 Dec", in a label. Grafana would write dates in a title in the viewer's own
    time zone, which can be a day off, so the query works them out in Dubai time."""
    months = pairs({str(i + 1): name for i, name in enumerate(
        ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"))})

    def date(at):
        here = f"vector({at} + {OFFSET})"
        day, month = f'count_values("day",day_of_month({here}))', f'count_values("month",month({here}))'
        return (f'label_join({day} * on() group_left(month) label_map({month},"month",{months}),'
                '"date"," ","day","month")')
    first, last = date(FROM), f'label_move({date(TO)},"date","last")'
    both = f"({first} * on() group_left(last) {last})"
    days = f"vector(floor(({TO} + {OFFSET}) / 86400) - floor(({FROM} + {OFFSET}) / 86400))"
    return (f'(label_join({both} if ({days} == 0),"dates","","date")'
            f' or label_join({both} if ({days} > 0),"dates"," to ","date","last"))')


def headline(before):
    """The line above the big number, in a label: the period and what the arrow compares it with, "1 Dec to 23 Dec ·
    $14,210 before". Under a dollar there is nothing to compare with, so only the period is left."""
    amount = f'count_values("amount",round(({before}) >= 1))'
    for _ in range(2):  # one comma for the thousands, one for the millions
        amount = f'label_transform({amount},"amount","([0-9])([0-9]{{3}})($|,)","$1,$2$3")'
    after = ('(label_set(1 if ($__range_s >= 86400),"dot"," · $","after"," before")'
             ' or label_set(1 if ($__range_s < 86400),"dot"," · $","after"," a day earlier"))')
    words = f'label_join({amount} * on() group_left(dot,after) {after},"words","","dot","amount","after")'
    return (f'label_join({period_dates()} * on() group_left(words) ({words} or on() vector(1)),'
            '"dates","","dates","words")')


def main_view():
    value = scalar_sum(period(VALUE, SEL), period(OR_COST, SEL_OR))
    before = scalar_sum(*(period(metric, sel, start=BEFORE_FROM, end=BEFORE_TO)
                          for metric, sel in ((VALUE, SEL), (OR_COST, SEL_OR))))
    # `@ now()` sits inside the window: VictoriaMetrics rounds an outer `f(m[w]) @ t` back to an earlier
    # grid point, which hid the reset time (its only samples are minutes old).
    used = f'last_over_time({LIMIT}{{window="weekly"}}[2h] @ now())'
    # `> 0` hides a reset time that has already passed (the last sample stays in the window).
    resets = f'(last_over_time({RESETS}{{window="weekly"}}[2h] @ now()) - now()) > 0'
    feeds = [{"type": "value", "options": {"0": {"text": "✓ OK", "color": GOOD, "index": 0},
                                           **{str(n): {"text": f"{n} down", "color": BAD, "index": n}
                                              for n in range(1, 12)}}}]
    # Every client this page tracks, so one that was not used still has its row. `$provider` applies here too.
    everyone = 'label_match(({}),"provider","$provider")'.format(
        ", ".join(f'label_set(0,"provider","{client}")' for client in CLIENT_NAMES))
    by_client = union(period(VALUE, SEL, "provider"), period(OR_COST, SEL_OR, "provider"))
    last_used = " or ".join(f"max by (provider)(tlast_change_over_time({metric}{{{sel}}}[400d] @ now()))"
                            for metric, sel in ((TOKENS, SEL), (OR_TOKENS, SEL_OR)))
    return [
        # Two rows, what came before and then this period: that is what the arrow compares. Infinity stands for "nothing
        # before", because no arrow is drawn from it.
        panel(101, "stat", (0, 0, 12, 4), "API value", TEXT["value"],
              [target("A", f'sort_by_label(label_set((({before}) >= 1) or vector(inf),"n","1")'
                           f' or label_set({value},"n","2"),"n")', "", instant=True, table=True),
               target("B", headline(before), "", instant=True, table=True)],
              stat_options(44, showPercentChange=True, percentChangeColorMode="same_as_value"),
              {"color": {"mode": "fixed", "fixedColor": ACCENT}, "unit": USD, "decimals": 0,
               "mappings": [UNDER_A_DOLLAR]},
              transformations=[{"id": "configFromData", "options": {
                  "configRefId": "B", "applyTo": {"id": "byType", "options": "number"},
                  "mappings": [{"fieldName": "dates", "handlerKey": "displayName"}]}}]),
        bars(310, (12, 0, 12, 8), "API value over time", TEXT["over_time"],
             in_client_order(filled(union(over_time(VALUE, SEL, "provider"), over_time(OR_COST, SEL_OR, "provider")),
                                    "provider")),
             "{{provider}}", USD, 0, client_colors()),
        figures(102, (0, 4, 6, 2),
                ("Today", "today", scalar_sum(since_midnight(VALUE, SEL), since_midnight(OR_COST, SEL_OR)), MONEY),
                ("Per day", "average", f"({value}) / clamp_min(vector({DAYS}), 1)", MONEY)),
        figures(103, (6, 4, 6, 2),
                ("Tokens", "tokens", scalar_sum(period(TOKENS, SEL), period(OR_TOKENS, SEL_OR)), AMOUNT),
                ("OpenRouter", "openrouter", f"{period(OR_COST, SEL_OR)} or vector(0)", CENTS)),
        figures(104, (0, 6, 6, 2),
                ("Codex limit", "limit", used, (("unit", "percentunit"), ("decimals", 0),
                                                *limits((None, "text"), (0.7, WARN), (0.9, BAD)))),
                ("Resets in", "resets", resets, (("unit", "s"), ("decimals", 1)))),
        figures(105, (6, 6, 6, 2),
                ("Credits", "credits", f"last_over_time({CREDITS}[2h] @ now())", (("unit", "locale"), ("decimals", 0))),
                ("Data feeds", "feeds", PIPELINE, (("mappings", feeds),))),

        table(311, (0, 8, 12, 11), "Clients", TEXT["clients"],
              tagged("part", value=f"(({by_client} > 0) or {everyone})",
                     share=f"({by_client} / on() group_left() ({value}) or {everyone})",
                     used=f"(now() - ({last_used}))"),
              [column("Client", PILL, client_pills(), least=101), column("Value", *money(), width=82),
               column("Share", *share(), width=54), column("Last used", *ago(), width=81)],
              pivot("part", {"value": "Value", "share": "Share", "used": "Last used"}, "value",
                    row="provider", name="Client"), pages=False),
        client_table(319, (12, 8, 12, 11), "Claude Code (app and CLI)", "claude", "claude-code",
                     client_speed_split(SEL + ',provider="claude-code"'), ("claude-",), 92),
        client_table(318, (0, 19, 12, 12), "Codex (ChatGPT app and CLI)", "codex", "codex",
                     codex_speed_split(CODEX_SEL), ("gpt-", "codex-"), 120),
        client_table(320, (12, 19, 12, 12), "Droid", "droid", "droid",
                     client_speed_split(SEL + ',provider="droid"'), ("",), 166),
    ]


# One hue per model family, and one shade of it per version: as listed, a tint lighter, a tint darker, then again.
FAMILY_COLORS = {"Opus": "#d95926", "Fable": "#d55181", "Mythos": "#e66767", "Sonnet": "#c98500", "Haiku": "#a98a5d",
                 "Astra": "#3987e5", "Sol": "#9085e9", "Terra": "#3fa7a0", "Luna": "#5fb7d4", "Gemini": "#199e70"}


def shade(color, step):
    """The colour itself, 45% towards white, or 30% towards black."""
    goal, part = ((0, 0.0), (255, 0.45), (0, 0.3))[step % 3]
    return "#" + "".join(f"{round(c + (goal - c) * part):02x}" for c in bytes.fromhex(color[1:]))


def model_colors():
    """A model keeps its colour whatever its rank or the period."""
    out = [override("^(?!All others$)", fixed("#6f8f9f"), regexp=True), override("All others", fixed(MUTED))]
    for family, color in FAMILY_COLORS.items():
        versions = [name for name in MODEL_NAMES.values() if family in name]
        for step in range(min(3, len(versions))):
            names = "|".join(re.escape(name).replace("\\ ", " ").replace("\\-", "-") for name in versions[step::3])
            out.append(override(f"^({names})$", fixed(shade(color, step)), regexp=True))
    return out


SPEED_NAMES = {"standard": "Standard", "fast": "Fast", "ultrafast": "Ultrafast", "unknown": "(n/a)", "none": "(n/a)"}


def speed_table(pid, pos, title, text, split, families, *amount):
    """One row per model and speed, in one column: a second one would not fit a phone beside the longest name."""
    runs = f'label_join(label_map({named(split, families)},"speed",{pairs(SPEED_NAMES)}),"run"," ","model","speed")'
    return table(pid, pos, title, text, f"sum by (run)({runs}) > 0",
                 [column("Model and speed", WRAP, least=221), column(*amount, width=72)],
                 plain("run", "Model and speed", amount[0]))


def models_section(pid, y):
    value = union(period(VALUE, SEL, BY), period(OR_COST, SEL_OR, BY))
    tokens = union(period(TOKENS, SEL, BY), period(OR_TOKENS, SEL_OR, BY))
    estimate = period(FALLBACK, SEL, BY)
    all_estimates = f"({period(FALLBACK, SEL)} or vector(0))"
    per_bar = named(union(over_time(VALUE, SEL, BY), over_time(OR_COST, SEL_OR, BY)))
    per_bar = filled(f"sum by (model)({per_bar})", "model")
    per_bar = filled(f'topk_avg(6, {per_bar}, "model=All others") > 0', "model")
    split = union(f"({codex_speed_split(CODEX_SEL)})", "({})".format(
        client_speed_split(SEL + ',provider=~"claude-code|droid"')))

    def priced(query, used):
        """The value of every model that was used, with a zero for one that has tokens but no price."""
        return f"(({query} > 0) or (({used} > 0) * 0))"

    def small_client(item, pos, client, key):
        """A client with a model or two: just their value."""
        sel = f'{SEL},provider="{client}"'
        return table(item, pos, CLIENT_NAMES[client], TEXT[key],
                     f"sum by (model)({named(priced(period(VALUE, sel, 'model'), period(TOKENS, sel, 'model')))})",
                     [column("Model", WRAP, least=ANY_MODEL), column("Value", *money("no price"), width=80)],
                     plain("model", "Model", "Value"))
    billed = priced(period(OR_COST, SEL_OR, "model"), period(OR_TOKENS, SEL_OR, "model"))
    return section(
        pid, y, "Models in detail",
        figures(324, (0, 0, 24, 2),
                ("Models used", "models_used", f"count(sum by (model)({canonical(tokens)}) > 0) or vector(0)",
                 (("unit", "none"),)),
                ("At list price", "official", f"1 - ({all_estimates} / {period(VALUE, SEL)})",
                 (("unit", "percentunit"), ("decimals", 1))),
                ("Estimated", "estimated", all_estimates, MONEY)),
        bars(313, (0, 2, 24, 10), "API value over time by model", TEXT["per_model"],
             # Stacked by name, so versions of one model sit together; "~" puts the rest last.
             f'sort_by_label(label_map(label_copy({per_bar},"model","order"),"order","All others","~"),"order")',
             "{{model}}", USD, 0, model_colors()),
        table(329, (0, 12, 12, 12), "All models", TEXT["all_models"],
              # Tokens in millions, so that the quotient is dollars per million.
              "sum by (model,part)({})".format(named(tagged(
                  "part", value=priced(value, tokens), millions=f"(({tokens} > 0) / 1e6)"))),
              [column("Model", WRAP, least=ANY_MODEL), column("Value", *money("no price"), width=74),
               column("Per 1M", *CENTS, ("custom.align", "right"), width=63)],
              pivot("part", {"value": "Value"}, "value", hidden=("millions",),
                    extra=[quotient("Per 1M", "value", "millions")])),
        speed_table(328, (12, 12, 12, 12), "API value by speed", TEXT["by_speed"], split, ("",), "Value", *money()),
        table(327, (0, 24, 12, 12), "Priced on an estimate", TEXT["estimates"],
              "sum by (model,part)({})".format(named(tagged(
                  "part", value=f"({value} and on({BY}) ({estimate} > 0))", estimate=f"({estimate} > 0)"))),
              [column("Model", WRAP, least=ANY_MODEL), column("Estimate", *money(), width=74),
               column("Share", *share(), width=54)],
              pivot("part", {"estimate": "Estimate"}, "estimate", hidden=("value",),
                    extra=[quotient("Share", "estimate", "value")])),
        table(326, (12, 24, 12, 12), "OpenRouter", TEXT["openrouter_models"],
              f"sum by (model)({named(billed)})",
              [column("Model", WRAP, least=ANY_MODEL),
               column("Bill", *CENTS, ("custom.align", "right"), width=80)],
              plain("model", "Model", "Bill")),
        small_client(330, (0, 36, 12, 6), "antigravity-cli", "antigravity"),
        small_client(331, (12, 36, 12, 6), "grok", "grok_cli"))


def tokens_section(pid, y):
    kinds = {"cache_read": "Cache reads", "input": "Input", "output": "Output and reasoning",
             "cache_write": "Cache writes"}
    tokens = union(period(TOKENS, SEL, BY), period(OR_TOKENS, SEL_OR, BY))
    output = union(period(TOKENS, SEL + ',kind="output"', BY), period(OR_TOKENS, SEL_OR + ',kind="output"', BY))
    return section(
        pid, y, "Tokens",
        bars(314, (0, 0, 12, 9), "Tokens over time", TEXT["tokens_time"],
             in_client_order(filled(union(over_time(TOKENS, SEL, "provider"), over_time(OR_TOKENS, SEL_OR, "provider")),
                                    "provider")),
             "{{provider}}", COUNT, None, client_colors()),
        panel(315, "bargauge", (12, 0, 12, 9), "Tokens by kind", TEXT["kinds"],
              [target("A", f"sort_desc({add(period(TOKENS, SEL, 'kind'), period(OR_TOKENS, SEL_OR, 'kind'))} > 0)",
                      "{{kind}}", instant=True)],
              {"reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
               "orientation": "horizontal", "displayMode": "basic", "valueMode": "text", "namePlacement": "top",
               "showUnfilled": True, "sizing": "manual", "minVizWidth": 8, "minVizHeight": 18, "maxVizHeight": 34,
               "legend": {"showLegend": False, "displayMode": "list", "placement": "bottom", "calcs": []},
               "text": {"titleSize": 13, "valueSize": 17}},
              {"color": {"mode": "fixed", "fixedColor": MUTED}, "unit": COUNT, "min": 0, "decimals": 1,
               "noValue": NOTHING},
              [override(kind, ("displayName", name)) for kind, name in kinds.items()]),
        table(312, (0, 9, 12, 12), "Tokens by model", TEXT["tokens_model"],
              "sum by (model,part)({}) > 0".format(named(tagged("part", tokens=tokens, output=output))),
              [column("Model", WRAP, least=ANY_MODEL), column("Tokens", *count(1), width=68),
               column("Output", *count(1), width=67)],
              pivot("part", {"tokens": "Tokens", "output": "Output"}, "tokens")),
        speed_table(316, (12, 9, 12, 12), "Codex tokens by speed", TEXT["tokens_speed"],
                    codex_speed_split(CODEX_SEL, weight=SPEED, amount=TOKENS), ("gpt-", "codex-"),
                    "Tokens", *count(1)))


LINE = {"drawStyle": "line", "lineInterpolation": "stepAfter", "lineWidth": 2, "fillOpacity": 12,
        "gradientMode": "opacity", "showPoints": "never", "pointSize": 4, "spanNulls": True,
        "insertNulls": False, "axisPlacement": "auto", "axisBorderShow": False, "axisCenteredZero": False,
        "axisColorMode": "text", "scaleDistribution": {"type": "linear"},
        "stacking": {"mode": "none", "group": "A"}, "thresholdsStyle": {"mode": "off"},
        "hideFrom": {"legend": False, "tooltip": False, "viz": False}}


def line_chart(pid, pos, title, text, query, legend, unit, color, **defaults):
    """One measure, one axis: the title names the single series, so there is no legend."""
    return panel(pid, "timeseries", pos, title, text, [target("A", query, legend), dated(LINE_AXIS)],
                 {"legend": {"showLegend": False, "displayMode": "list", "placement": "bottom", "calcs": []},
                  "tooltip": {"mode": "single", "sort": "none"}},
                 {"color": {"mode": "fixed", "fixedColor": color}, "unit": unit, "decimals": 0,
                  "custom": copy.deepcopy(LINE), "noValue": "No readings in this period", **defaults},
                 maxDataPoints=400, transformations=[DATED])


def plans_section(pid, y):
    grok = lambda metric: f'last_over_time({metric}{{window="weekly"}}[2h] @ now())'
    return section(
        pid, y, "Plans and limits",
        line_chart(317, (0, 0, 12, 8), "Codex weekly limit used", TEXT["limit_chart"],
                   f'max(max_over_time({LIMIT}{{window="weekly"}}[$__interval]))', "weekly limit used",
                   "percentunit", COLORS["codex"], min=0, max=1),
        line_chart(321, (12, 0, 12, 8), "Codex credits left", TEXT["credit_chart"],
                   f"max(last_over_time({CREDITS}[$__interval]))", "credits left", "locale", COLORS["codex"], min=0),
        figures(322, (0, 8, 24, 2),
                ("Grok bots", "grok", grok(GROK_USED),
                 (("unit", "percentunit"), ("decimals", 1),
                  *limits((None, "text"), (0.75, WARN), (0.85, BAD)))),
                ("Resets in", "grok_resets", f"({grok(GROK_RESETS)} - now()) > 0",
                 (("unit", "s"), ("decimals", 1))),
                ("Last read", "grok_read", f"now() - {grok(GROK_OBSERVED)}", ago())))


def feeds_section(pid, y):
    names = pairs(FEED_NAMES)
    lanes = "(last_over_time(aiobs_lane_up[20m] @ now()) or (last_over_time(aiobs_lane_up[30d] @ now()) * 0))"
    scrapes = ('(last_over_time(up{{job="{0}"}}[2m] @ now()) or (last_over_time(up{{job="{0}"}}[30d] @ now()) * 0))')
    # The local AI server is often switched off: 2 is off and 3 is up, so it never reads as a fault.
    status = (f"max by (lane)({lanes}) or label_set(max({scrapes.format('gpu')}),\"lane\",\"gpu\")"
              f" or label_set(max({scrapes.format('llm')}) + 2,\"lane\",\"llm\")")
    engine = ('{__name__=~"vllm:num_requests_running|sglang:num_running_reqs|llamacpp:requests_processing'
              '|qwengine:num_requests_running|muse:engine_info"}')
    seen = ("max by (lane)(now() - last_over_time(aiobs_lane_last_success_timestamp[30d] @ now()))"
            ' or label_set(now() - max(tlast_over_time(nvidia_smi_power_draw_watts[30d] @ now())),"lane","gpu")'
            f' or label_set(now() - max(tlast_over_time({engine}[30d] @ now())),"lane","llm")')
    up, down = {"text": "✓ Up", "color": GOOD}, {"text": "✕ Down", "color": BAD}
    off = {"text": "○ Off", "color": MUTED}
    states = {str(i): {**state, "index": i} for i, state in enumerate((down, up, off, up))}
    history = [target("A", "(max(max_over_time(muse:engine_info[$__interval])) * 0 + 8)"
                           " or (max(max_over_time(qwengine:num_requests_running[$__interval])) * 0 + 7)"
                           " or (max(max_over_time(vllm:num_requests_running[$__interval])) * 0 + 6)"
                           " or (max(max_over_time(sglang:num_running_reqs[$__interval])) * 0 + 5)"
                           " or (max(max_over_time(llamacpp:requests_processing[$__interval])) * 0 + 4)", "AI engine"),
               target("B", 'min(min_over_time(up{job="llm"}[$__interval])) + 2', FEED_NAMES["llm"]),
               target("C", 'min(min_over_time(up{job="gpu"}[$__interval]))', FEED_NAMES["gpu"]),
               target("D", f'label_map(max by (lane)(last_over_time(aiobs_lane_up[20m])),"lane",{names})', "{{lane}}"),
               dated(LINE_AXIS)]
    hermes = over_time(OR_TOKENS, 'provider="hermes",origin="client"', "model")
    faded = "rgba(12, 163, 12, 0.38)"
    return section(
        pid, y, "Data feeds",
        table(17, (0, 0, 12, 12), "Feeds", TEXT["feed_table"],
              f'label_map({tagged("part", status=f"({status})", seen=f"({seen})")},"lane",{names})',
              [column("Feed", WRAP, least=144),
               column("Status", ("custom.cellOptions", {"type": "color-text"}),
                      ("mappings", [{"type": "value", "options": states}]), width=69),
               column("Last seen", *ago(), width=80)],
              pivot("part", {"status": "Status", "seen": "Last seen"}, "seen", row="lane", name="Feed"), pages=False),
        panel(26, "state-timeline", (12, 0, 12, 12), "Feed history", TEXT["feed_history"], history,
              {"mergeValues": True, "showValue": "never", "alignValue": "left", "rowHeight": 0.7,
               "legend": {"showLegend": True, "displayMode": "list", "placement": "bottom"},
               "tooltip": {"mode": "single", "sort": "none", "hideZeros": False}},
              {"color": {"mode": "fixed", "fixedColor": MUTED},
               "mappings": [{"type": "value", "options": {
                   "0": {"text": "down", "color": BAD, "index": 0}, "1": {"text": "up", "color": faded, "index": 1},
                   "2": {"text": "off", "color": "rgba(137, 135, 129, 0.35)", "index": 2},
                   "3": {"text": "up", "color": faded, "index": 3},
                   "4": {"text": "llama.cpp", "color": "#c98500", "index": 4},
                   "5": {"text": "SGLang", "color": "#d55181", "index": 5},
                   "6": {"text": "vLLM", "color": "#3987e5", "index": 6},
                   "7": {"text": "Qwengine", "color": "#379582", "index": 7},
                   "8": {"text": "Muse", "color": "#8a56b0", "index": 8}}}],
               "custom": {"lineWidth": 0, "fillOpacity": 80, "insertNulls": False, "spanNulls": False,
                          "hideFrom": {"legend": False, "tooltip": False, "viz": False}}}, interval="1m",
              transformations=[DATED]),
        bars(16, (0, 12, 24, 7), "Hermes tokens (not in totals)", TEXT["hermes"],
             filled(f"topk_max(6, sum by (model)({named(hermes)}))", "model"), "{{model}}",
             COUNT, None, model_colors(), empty="Not used in this period"))


def _walk(panels):
    for item in panels:
        yield item
        yield from _walk(item.get("panels") or [])


def build(existing: dict, uid: str) -> dict:
    carried = {p["id"]: p for p in _walk(existing.get("panels", []))}

    def carry(pid, pos):
        if pid not in carried:
            raise SystemExit(f"panel {pid} is missing from the current estate.json")
        x, y, w, h = pos
        return {**copy.deepcopy(carried[pid]), "gridPos": {"x": x, "y": y, "w": w, "h": h}}

    y = 31  # the main view ends here
    panels = main_view() + [
        models_section(301, y), tokens_section(302, y + 1), plans_section(303, y + 2),
        section(304, y + 3, "Local GPU and inference", *(carry(pid, pos) for pid, pos in LOCAL_PANELS.items())),
        feeds_section(305, y + 4),
        section(307, y + 5, "About these numbers",
                *(markdown(332 + i, (12 * (i % 2), 13 * (i // 2), 12, 13), title, text)
                  for i, (title, text) in enumerate(ABOUT.items())))]

    def choice(name, label, options):
        """A filter with a fixed list: nothing to fetch before the panels can load. All is `.*`, so a client or
        model that is not on the list yet is still counted and still has its row. One choice at a time: with several,
        Grafana drops the pick when the list is closed by touch."""
        return {"type": "custom", "name": name, "label": label,
                "query": ",".join(f"{text} : {value}" for text, value in options.items()),
                "includeAll": True, "multi": False, "allValue": ".*",
                "current": {"selected": True, "text": "All", "value": "$__all"},
                "options": [], "hide": 0, "skipUrlSync": False}

    def link(title, tip, url, filters=False):
        """`filters` keeps the picked client and model; the other pages have filters of their own."""
        return {"asDropdown": False, "icon": "", "includeVars": filters, "keepTime": False, "tags": [],
                "targetBlank": False, "title": title, "tooltip": tip, "type": "link", "url": url}

    return {
        "id": None, "uid": uid, "title": "AI Estate" if uid == "aiobs-estate" else "AI Estate (preview)",
        "description": "What your AI usage is worth at official API list prices, by client and model, with your plan "
                       "limits. Pick a period with the buttons at the top. How to read it: About these numbers, at "
                       "the bottom.",
        "tags": ["aiobs"], "timezone": REPORTING_ZONE, "editable": True, "graphTooltip": 1, "schemaVersion": 39,
        "version": existing.get("version", 1), "refresh": "5m",
        "time": {"from": "now/M", "to": "now"},
        "timepicker": {"refresh_intervals": ["1m", "5m", "15m", "1h"],
                       "quick_ranges": [{"display": name, "from": start, "to": end}
                                        for name, _, start, end in PERIODS]},
        "fiscalYearStartMonth": 0, "liveNow": False,
        "links": [*(link(button, name, f"/d/{uid}/ai-estate?from={quote(start, '')}&to={quote(end, '')}", filters=True)
                    for name, button, start, end in PERIODS if button),
                  link("GPU", "The GPU box in detail", "/d/aiobs-gpu/gpu-detail"),
                  link("Inference", "The local AI server in detail", "/d/aiobs-inference/inference-detail")],
        "templating": {"list": [
            choice("provider", "Client", {name: client for client, name in CLIENT_NAMES.items()}),
            choice("model", "Model", {name: model_pattern(model) for model, name in MODEL_NAMES.items()})]},
        # Grafana adds its own annotation lookup to every load unless it is listed and off.
        "annotations": {"list": [{"builtIn": 1, "datasource": {"type": "grafana", "uid": "-- Grafana --"},
                                  "enable": False, "hide": True, "iconColor": "rgba(0, 211, 255, 1)",
                                  "name": "Annotations & Alerts", "type": "dashboard"}]},
        "panels": panels,
    }


def render(dash: dict) -> str:
    return json.dumps(dash, indent=2, ensure_ascii=False) + "\n"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Build the AI Estate dashboard JSON.")
    parser.add_argument("--check", action="store_true", help="exit 1 when the output file is stale")
    parser.add_argument("--uid", default="aiobs-estate")
    parser.add_argument("--out", default=DEFAULT_OUT)
    args = parser.parse_args(argv)
    with open(DEFAULT_OUT, encoding="utf-8") as handle:
        existing = json.load(handle)
    text = render(build(existing, args.uid))
    if args.check:
        with open(args.out, encoding="utf-8") as handle:
            if handle.read() != text:
                print(f"{args.out} is stale: run python3 scripts/build_estate_dashboard.py", file=sys.stderr)
                return 1
        return 0
    with open(args.out, "w", encoding="utf-8") as handle:
        handle.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
