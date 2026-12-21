#!/usr/bin/env python3
"""Build hub/grafana/dashboards/estate.json -- the AI Estate overview.

    python3 scripts/build_estate_dashboard.py            # (re)write estate.json
    python3 scripts/build_estate_dashboard.py --check    # exit 1 when estate.json is stale
    python3 scripts/build_estate_dashboard.py --uid aiobs-estate-preview --out /tmp/preview.json

Spec: docs/superpowers/specs/2026-10-05-aiobs-list-value-readable-dashboard-design.md (section 5).
Layout pass 2026-11-14: docs/handoffs/2026-11-14-dashboard-readability.md.
The local-GPU and pipeline panels are carried over verbatim, by panel id,
from the current estate.json, so their verified queries never drift; every
other panel is generated here. Query rules (workstation/tests/test_dashboards.py):
period totals subtract the counter at the picked range's two ends with
millisecond-exact anchors, daily bars look one day forward, live cards pin now().
"""

import argparse
import copy
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_OUT = os.path.join(ROOT, "hub", "grafana", "dashboards", "estate.json")
DS = {"type": "prometheus", "uid": "vm"}

VALUE = "aiobs_list_value_usd_total"
FALLBACK = "aiobs_list_value_fallback_usd_total"
TOKENS = "aiobs_usage_tokens_total"
OR_COST = "aiobs_cost_usd_total"
OR_TOKENS = "aiobs_tokens_total"
SPEED = "aiobs_codex_speed_tokens_total"
SPEED_VALUE = "aiobs_codex_speed_value_usd_total"
CLIENT_SPEED_VALUE = "aiobs_client_speed_value_usd_total"
LIMIT = "aiobs_codex_limit_used_ratio"
RESETS = "aiobs_codex_limit_resets_at_seconds"
CREDITS = "aiobs_codex_credits_balance"

GROK_USED = "aiobs_grok_plan_used_ratio"
GROK_RESETS = "aiobs_grok_plan_resets_at_seconds"
GROK_OBSERVED = "aiobs_grok_plan_observed_at_seconds"

COLORS = {"claude-code": "#d95926", "codex": "#3987e5", "droid": "#199e70",
          "grok": "#c98500", "openrouter": "#9085e9", "antigravity-cli": "#c2608f"}
# What a person calls each client; the raw label stays the matcher so colours follow the entity.
CLIENT_NAMES = {"claude-code": "Claude Code", "codex": "Codex", "droid": "Droid",
                "grok": "Grok CLI", "openrouter": "OpenRouter", "antigravity-cli": "Antigravity"}
# Codex models with speed tiers in the token speed mix.
# Keep the version visible when multiple generations appear together.
SPEED_MODELS = {"gpt-6.3-astra": "Astra 6.3",
                "gpt-6.2-astra": "Astra 6.2", "gpt-6.2-sol": "Sol 6.2", "gpt-6-astra": "Astra 6",
                "gpt-6.1-sol": "Sol 6.1", "gpt-6.1-terra": "Terra 6.1"}
# One cyan ramp, dim to bright: the brighter the pill, the dearer the tier.
SPEEDS = {"standard": ("Standard", "#48626e"), "fast": ("Fast", "#1f93b5"),
          "ultrafast": ("Ultrafast", "#63d6f5"), "unknown": ("no tag", "#55534e")}
# Model id (as a regex fragment; Droid writes dots as hyphens) -> the name people use.
MODEL_NAMES = {
    "claude-fable-5-2": "Fable 5.2", "claude-fable-5-1": "Fable 5.1", "claude-fable-5": "Fable 5",
    "claude-mythos-5-2": "Mythos 5.2", "claude-mythos-5-1": "Mythos 5.1",
    "claude-opus-5-6": "Opus 5.6", "claude-sonnet-5-6": "Sonnet 5.6", "claude-opus-5-5": "Opus 5.5", "claude-opus-5": "Opus 5",
    "claude-opus-4-8": "Opus 4.8", "claude-opus-4-7": "Opus 4.7", "claude-sonnet-5-5": "Sonnet 5.5",
    "claude-sonnet-5": "Sonnet 5", "claude-sonnet-4-5": "Sonnet 4.5", "claude-haiku-5-5": "Haiku 5.5",
    "claude-haiku-4-5": "Haiku 4.5", "claude-haiku-3-5": "Haiku 3.5",
    "gpt-6[.-]3-astra": "GPT-6.3 Astra",
    "gpt-6[.-]2-astra": "GPT-6.2 Astra", "gpt-6[.-]2-sol": "GPT-6.2 Sol", "gpt-6-sol": "GPT-6 Sol",
    "codex-auto-review": "Auto-review",
    "gpt-6-astra": "GPT-6 Astra", "gpt-6-luna": "GPT-6 Luna", "gpt-6[.-]1-sol": "GPT-6.1 Sol",
    "gpt-6[.-]1-terra": "GPT-6.1 Terra", "gpt-5[.-]6-sol": "GPT-5.6 Sol", "gpt-5[.-]6-luna": "GPT-5.6 Luna",
    "gpt-5[.-]5": "GPT-5.5", "gpt-5[.-]4": "GPT-5.4", "gpt-5[.-]3-codex": "GPT-5.3 Codex",
    "kimi-k3": "Kimi K3", "kimi-k3[.-]1-pro": "Kimi K3.1 Pro", "glm-5[.-]3": "GLM 5.3", "glm-5[.-]2": "GLM 5.2",
    "gemini-4-neon": "Gemini 4 Neon", "gemini-4-carbon": "Gemini 4 Carbon",
    "gemini-4-argon": "Gemini 4 Argon", "gemini-helium": "Gemini Helium",
    "gemini-3[.-]1-pro-preview": "Gemini 3.1 Pro", "gemini-3[.-]5-flash": "Gemini 3.5 Flash",
    "glm-5[.-]4": "GLM 5.4", "grok-4[.-]6": "Grok 4.6", "grok-4[.-]7": "Grok 4.7",
    "qwen4-omlx": "Qwen4 (local)",
    "gemini-4-hydrogen": "Gemini 4 Hydrogen", "deepseek-v4-pro": "DeepSeek V4 Pro",
    "deepseek-v4[.-]1-flash(?:-\\d+)?": "DeepSeek V4.1 Flash",
}
ACCENT, MUTED, GOOD, WARN, BAD = "#5fb7d4", "#898781", "#0ca30c", "#e0b400", "#d03b3b"

FILTER = 'provider=~"$provider",model=~"$model"'
SEL = 'origin="client",' + FILTER
SEL_OR = 'origin="client",provider="openrouter",' + FILTER
TO, FROM = "(${__to} / 1000)", "(${__from} / 1000)"
# The start of the equally long period just before the picked one.
BEFORE = "((2 * ${__from} - ${__to}) / 1000)"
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

# Carried-over panels: id -> (x, y offset inside the row, w, h).
LOCAL_PANELS = {24: (0, 0, 6, 4), 25: (6, 0, 18, 4), 3: (0, 4, 8, 8), 5: (8, 4, 8, 8),
                4: (16, 4, 8, 8), 19: (0, 12, 8, 8), 28: (8, 12, 8, 8), 8: (16, 12, 8, 8)}
PIPELINE_PANELS = {26: (0, 0, 16, 7), 17: (16, 0, 8, 7), 16: (0, 7, 24, 8)}

TEXT = {
    "value": "What this period's AI usage would cost at the vendors' official API list prices -- Claude Code, "
             "Codex (including Fast and Ultrafast) and Droid -- plus real OpenRouter spend. Claude and Codex "
             "are subscriptions, so this is value used, not money charged. 'Before' is the equally long period "
             "just before the picked one. Follows the time picker.",
    "tokens": "Every token this period, cache reads included (usually most of them). Follows the time picker.",
    "today": "API list-price value since local midnight, whatever the time picker says.",
    "average": "This period's API value divided by its length in days. Follows the time picker.",
    "openrouter": "Real money spent on OpenRouter this period (its own billing data). Follows the time picker.",
    "limit": "Share of your Codex weekly limit used, as OpenAI reported it on your latest Codex request, and the "
             "time until it resets. Reads 0% once a reset has passed, until Codex is used again.",
    "credits": "Purchased Codex credits left, from your latest Codex request.",
    "pipeline": "Data paths down right now: each collector lane (fresh within 20 minutes) and the GPU exporter "
                "(2 minutes). Details in Pipeline & Hermes at the bottom.",
    "per_day": "API list-price value per local day, stacked by client; today is the last bar. A day's numbers "
               "freeze once it is two days old.",
    "by_provider": "API list-price value per client for the period (OpenRouter: real spend).",
    "models": "Every model used this period, ranked by API value. Output includes reasoning tokens. Pricing: "
              "list price = official vendor rate; estimate = no official rate, tokscale's estimate; part "
              "estimate = some days had no official rate yet; real spend = OpenRouter's own bill. A Droid model run in Fast or Ultrafast is its own row.",
    "models_used": "Client and model pairs with any usage this period.",
    "official": "Share of this period's API value priced at the vendors' official list rates. The rest has no "
                "official rate and uses tokscale's estimate (marked estimate in Models).",
    "estimated": "API value this period that rests on an estimate, not an official list rate.",
    "per_model": "The 10 biggest models over the period, one bar per local day; each model is a shade of its "
                 "client's colour.",
    "tokens_day": "Tokens per local day by client.",
    "kinds": "Where this period's tokens went. Cache reads are context re-sent from the provider's cache, billed "
             "at a fraction of the input price.",
    "speed": "GPT-6.3 Astra and GPT-6.1 Terra support Standard and Fast. GPT-6.2 Astra, GPT-6.2 Sol, GPT-6 Astra "
             "and GPT-6.1 Sol also support Ultrafast. Missing speed metadata is labelled no tag. "
             "The seven largest token counts appear here. Codex by model & speed shows all rows.",
    "codex_speed": "Every Codex model this period, split by speed. Each model's total from Models is split "
                   "using its speed-tagged API value. Requests with no speed metadata are no tag, valued at "
                   "Standard. A model the speed feed does not cover (GPT-6 Luna and older models) shows its "
                   "whole value under no tag. The bar compares rows within Codex.",
    "client_speed": "API list-price value by model and speed. Claude Code uses response speed tags; Droid uses "
                    "the recorded model ID, including Fast and Ultrafast suffixes. Each model's rows add "
                    "up to its Models total. Missing history is labelled no tag. Unknown prices retain the "
                    "estimate shown in Models. The bar compares rows within this client. These are API equivalents, not "
                    "subscription charges or Factory credits.",
    "limit_chart": "Share of the Codex weekly limit used over time, from your Codex logs. It drops to 0% at each "
                   "weekly reset.",
    "credit_chart": "Purchased Codex credits left over time, from your Codex logs.",
    "grok": "The Grok Bot plan's own weekly usage figure, read from the Grok Bot app on this Mac. The bots run "
            "on xAI's side, so there are no per-model token counts for them; work a bot hands to Claude Code, "
            "Codex or Droid on this Mac is already counted under those clients. 'read' is how old the figure "
            "is: it refreshes when the Grok Bot app checks its usage.",
}

ABOUT = """\
### How to read this page

**API value** is what your usage would cost at each vendor's official API list price. Claude Code and Codex
are subscriptions, so it is value used, not money charged. OpenRouter is the one real bill, shown as *real spend*.

**Pick a period** with the buttons at the top (Today, Last 7 days, This month, Last month, Last 30 days) or the
time picker. **Client** and **Model** filter every panel. The cards for Today, the Codex limit, credits and
Pipeline always show the present.

### Where the numbers come from

| Client | Source on this Mac | Speed (Standard / Fast / Ultrafast) |
|---|---|---|
| Claude Code | its own transcripts, both logins, each request counted once | the speed tag on each response |
| Codex | its session logs | Codex's own request metadata |
| Droid | its session files | the model ID Droid recorded |
| OpenRouter | OpenRouter's billing API | not applicable |
| Grok bots | the Grok Bot app's weekly plan figure | not available: no per-model tokens are exposed |

A day's numbers freeze once it is two days old, so later log clean-ups cannot change history. Droid records
one total per session, so a session that runs past midnight is dated to a single day; its totals are still exact.

**Pricing** in the Models table: *list price* is the vendor's official rate, *estimate* means no official rate
exists (tokscale's estimate is used), *real spend* is OpenRouter's bill.

Checked on 21 Dec 2026: Droid's token counts matched its own session files exactly, and the Anthropic, OpenAI and
Google rates were read from the vendors' live pricing pages. Checked on 14 Nov 2026: token counts for Claude Code, Codex and Droid matched the raw logs for the previous
eight days, and the Anthropic and OpenAI rates were rechecked against the vendors' live pricing pages.
"""


def period(metric, sel, by=None, start=FROM, end=TO):
    """Counter growth over the picked range: the counter at its end minus at its start."""
    end = f"max_over_time({metric}{{{sel}}}[400d] @ {end})"
    start = f"max_over_time({metric}{{{sel}}}[400d] @ {start})"
    inner = f"{end} - ({start} or {end} * 0)"
    return f"sum by ({by})({inner})" if by else f"sum({inner})"


def speed_split(sel):
    """Each model's usage-lane value, split in the proportions of its speed-lane value."""
    by_speed = period(SPEED_VALUE, sel, "model,speed")
    return (f"({by_speed} / on(model) group_left {period(SPEED_VALUE, sel, 'model')})"
            f" * on(model) group_left {period(VALUE, sel, 'model')}")



def client_speed_split(sel):
    """Provider/model joins prevent the same model in two clients mixing.

    A model absent from retained speed history still appears under no tag.
    """
    weights = period(CLIENT_SPEED_VALUE, sel, "provider,model,speed")
    total = period(CLIENT_SPEED_VALUE, sel, "provider,model")
    value = period(VALUE, sel, "provider,model")
    split = f"({weights} / on(provider,model) group_left() ({total} > 0)) * on(provider,model) group_left {value}"
    missing = f'label_replace(({value} unless on(provider,model) ({total} > 0)), "speed", "unknown", "model", ".*")'
    return f"({split}) or ({missing})"


def since_midnight(metric, sel):
    end = f"max_over_time({metric}{{{sel}}}[400d] @ now())"
    start = f"max_over_time({metric}{{{sel}}}[400d] @ {MIDNIGHT})"
    return f"sum({end} - ({start} or {end} * 0))"


def daily(metric, sel, by):
    """Forward-looking daily delta: the bar at local midnight D carries D's usage."""
    ahead = f"max_over_time({metric}{{{sel}}}[400d] offset -1d)"
    here = f"max_over_time({metric}{{{sel}}}[400d])"
    return f"(sum by ({by})({ahead} - ({here} or {ahead} * 0)) > 0)"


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


def codex_speed_split(sel):
    """speed_split() for every Codex model: one with no speed-lane data still appears, under no tag."""
    weights = period(SPEED_VALUE, sel, "model,speed")
    total = period(SPEED_VALUE, sel, "model")
    value = period(VALUE, sel, "model")
    split = f"({weights} / on(model) group_left() ({total} > 0)) * on(model) group_left {value}"
    missing = f'label_replace(({value} unless on(model) ({total} > 0)), "speed", "unknown", "model", ".*")'
    return f"({split}) or ({missing})"


def provider_colors(shades=False):
    if shades:
        return [override(f"^{p} / .*", ("color", {"mode": "shades", "fixedColor": c}), regexp=True)
                for p, c in COLORS.items()]
    return [override(p, ("color", {"mode": "fixed", "fixedColor": c}), ("displayName", CLIENT_NAMES[p]))
            for p, c in COLORS.items()]


def model_mappings(with_speed):
    """Value mappings that show a model id as its everyday name. With `with_speed`, an id that carries a
    speed suffix (Droid's -fast / -ultrafast) keeps it, because that table has no Speed column."""
    mappings, index = [], 0
    for fragment, name in MODEL_NAMES.items():
        forms = ([(f"^{fragment}$", name), (f"^{fragment}-(fast|ultrafast)$", name + " ($1)")] if with_speed
                 else [(f"^{fragment}(?:-fast|-ultrafast)?$", name)])
        for pattern, text in forms:
            mappings.append({"type": "regex", "options": {"pattern": pattern, "result": {"text": text, "index": index}}})
            index += 1
    return mappings


def model_series_names():
    """Everyday names for the "client / model" series of the per-model chart."""
    return [override(f"^{client} / (?:[^/]+/)?{fragment}{suffix}$",
                     ("displayName", f"{name}{tag} · {CLIENT_NAMES[client]}"), regexp=True)
            for client, family in (("claude-code", "claude-"), ("codex", ("gpt-", "codex-")), ("droid", ""))
            for fragment, name in MODEL_NAMES.items() if fragment.startswith(family)
            for suffix, tag in (("", ""),) + ((("-fast", " Fast"), ("-ultrafast", " Ultrafast"))
                                              if client == "droid" and fragment.startswith(("claude-", "gpt-")) else ())]


def pill_mapping(entries):
    """{raw value: (shown text, colour)} -> value mappings for a pill cell. The pill takes its colour
    from the text it shows, so the shown text is mapped to the colour as well."""
    options = {}
    for i, (raw, (text, color)) in enumerate(entries.items()):
        options[raw] = {"text": text, "color": color, "index": 2 * i}
        options.setdefault(text, {"color": color, "index": 2 * i + 1})
    return [{"type": "value", "options": options}]


def stat(pid, pos, exprs, unit, decimals, text, title="", color=None, thresholds=None, mappings=None,
         overrides=None, value_size=26, lines=False):
    x, y, w, h = pos
    return {
        "id": pid, "type": "stat", "title": title, "description": text, "datasource": DS,
        "gridPos": {"x": x, "y": y, "w": w, "h": h},
        "targets": [target(chr(65 + i), expr, legend, instant=True) for i, (legend, expr) in enumerate(exprs)],
        "options": {"reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
                    # lines: one line per value, its name on the left and the value on the right
                    "orientation": "horizontal" if lines else "auto",
                    "textMode": "value" if title and len(exprs) == 1 else "value_and_name", "wideLayout": lines,
                    "colorMode": "value" if thresholds or color else "none", "graphMode": "none",
                    "justifyMode": "auto", "showPercentChange": False,
                    "text": {"valueSize": value_size, "titleSize": 13}},
        "fieldConfig": {"defaults": {
            "color": {"mode": "thresholds"} if thresholds else {"mode": "fixed", "fixedColor": color or MUTED},
            "unit": unit, "decimals": decimals, "mappings": mappings or [],
            "thresholds": thresholds or steps((None, "green"))}, "overrides": overrides or []},
    }


def named_text(*names):
    """The help text of a card that shows several values: one paragraph per value."""
    return "\n\n".join(f"**{name}:** {TEXT[key]}" for name, key in names)


def card(pid, x, w, exprs, unit, decimals, text, **kwargs):
    """A headline card: the top row, always instant."""
    return stat(pid, (x, 0, w, 3), exprs, unit, decimals, text, **kwargs)


BAR_FIELD = {"lineWidth": 0, "fillOpacity": 90, "gradientMode": "none", "axisPlacement": "auto",
             "axisBorderShow": False, "axisCenteredZero": False, "axisColorMode": "text", "axisSoftMin": 0,
             "axisGridShow": True, "scaleDistribution": {"type": "linear"},
             "thresholdsStyle": {"mode": "off"}, "hideFrom": {"legend": False, "tooltip": False, "viz": False}}


def bars(pid, pos, title, text, expr, legend, unit, shades=False, legend_table=False):
    """One stacked bar per local day, labelled with the day itself."""
    x, y, w, h = pos
    legend_opts = ({"showLegend": True, "displayMode": "table", "placement": "right", "calcs": ["sum"],
                    "sortBy": "Total", "sortDesc": True, "width": 380} if legend_table
                   else {"showLegend": True, "displayMode": "list", "placement": "bottom", "calcs": []})
    return {"id": pid, "type": "barchart", "title": title, "description": text, "datasource": DS,
            "gridPos": {"x": x, "y": y, "w": w, "h": h}, "interval": "1d",
            "targets": [target("A", expr, legend)],
            "transformations": [{"id": "joinByField", "options": {"byField": "Time", "mode": "outer"}}],
            "options": {"orientation": "vertical", "xField": "Time", "xTickLabelRotation": 0,
                        "xTickLabelSpacing": 80, "showValue": "never", "stacking": "normal",
                        "groupWidth": 0.72, "barWidth": 0.94, "barRadius": 0, "fullHighlight": True,
                        "legend": legend_opts, "tooltip": {"mode": "multi", "sort": "desc", "hideZeros": True}},
            "fieldConfig": {"defaults": {"color": {"mode": "palette-classic-by-name"}, "unit": unit, "min": 0,
                                         "custom": copy.deepcopy(BAR_FIELD), "mappings": [],
                                         "thresholds": steps((None, "green"))},
                            "overrides": [override("Time", ("unit", "time:D MMM"))] + provider_colors(shades)
                            + (model_series_names() if shades else [])}}


def bar_list(pid, pos, title, text, expr, legend, unit, decimals, overrides, title_size=13, value_size=17,
             name_placement="left"):
    x, y, w, h = pos
    return {"id": pid, "type": "bargauge", "title": title, "description": text, "datasource": DS,
            "gridPos": {"x": x, "y": y, "w": w, "h": h},
            "targets": [target("A", expr, legend, instant=True)],
            "options": {"reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
                        "orientation": "horizontal", "displayMode": "basic", "valueMode": "text",
                        "namePlacement": name_placement, "showUnfilled": True, "sizing": "manual",
                        "minVizWidth": 8, "minVizHeight": 18, "maxVizHeight": 34,
                        "legend": {"showLegend": False, "displayMode": "list", "placement": "bottom", "calcs": []},
                        "text": {"titleSize": title_size, "valueSize": value_size}},
            "fieldConfig": {"defaults": {"color": {"mode": "fixed", "fixedColor": MUTED}, "unit": unit,
                                         "min": 0, "decimals": decimals, "mappings": [],
                                         "thresholds": steps((None, "green"))},
                            "overrides": overrides}}


def row(pid, y, title, collapsed=False, panels=None):
    return {"id": pid, "type": "row", "title": title, "collapsed": collapsed,
            "gridPos": {"x": 0, "y": y, "w": 24, "h": 1}, "panels": panels or []}


def header_cards():
    # `@ now()` sits inside the window: VictoriaMetrics rounds an outer `f(m[w]) @ t` back to an earlier
    # grid point, which hid the reset time (its only samples are minutes old).
    used = f'last_over_time({LIMIT}{{window="weekly"}}[2h] @ now())'
    # `> 0` hides a reset time that has already passed (the last sample stays in the window).
    resets = f'(last_over_time({RESETS}{{window="weekly"}}[2h] @ now()) - now()) > 0'
    pipeline_map = [{"type": "value", "options": {"0": {"text": "✓ All up", "color": GOOD, "index": 0},
                                                  **{str(n): {"text": f"✕ {n} down", "color": BAD, "index": n}
                                                     for n in range(1, 12)}}}]
    value = scalar_sum(period(VALUE, SEL), period(OR_COST, SEL_OR))
    before = scalar_sum(period(VALUE, SEL, start=BEFORE, end=FROM), period(OR_COST, SEL_OR, start=BEFORE, end=FROM))
    quiet = ("color", {"mode": "fixed", "fixedColor": MUTED})
    return [
        card(101, 0, 6, [("API value", value), ("Before", before)], "currencyUSD", 2, TEXT["value"], color=ACCENT,
             overrides=[override("Before", quiet)], value_size=24, lines=True),
        # Grafana stacks panels one per line on a phone, so values that belong together share a card.
        card(103, 6, 8, [("Today", scalar_sum(since_midnight(VALUE, SEL), since_midnight(OR_COST, SEL_OR))),
                         ("Avg per day", f"({value}) / {DAYS}"),
                         ("Tokens", scalar_sum(period(TOKENS, SEL), period(OR_TOKENS, SEL_OR)))],
             "currencyUSD", 2, named_text(("Today", "today"), ("Avg per day", "average"), ("Tokens", "tokens")),
             overrides=[override("Tokens", ("unit", "short"), ("decimals", 1))], value_size=22),
        card(105, 14, 4, [("Codex limit", used), ("resets in", resets)], "percentunit", 0, TEXT["limit"],
             thresholds=steps((None, GOOD), (0.7, WARN), (0.9, BAD)),
             overrides=[override("resets in", ("unit", "s"), ("decimals", 1), quiet)], value_size=22, lines=True),
        card(106, 18, 6, [("Codex credits", f"last_over_time({CREDITS}[2h] @ now())"), ("Pipeline", PIPELINE)],
             "short", 1, named_text(("Codex credits", "credits"), ("Pipeline", "pipeline")),
             color="text", overrides=[override("Pipeline", ("unit", "none"), ("decimals", 0),
                                               ("mappings", pipeline_map), ("color", {"mode": "thresholds"}),
                                               ("thresholds", steps((None, GOOD), (1, BAD))))], value_size=22),
    ]


def table_base(pid, pos, title, text, exprs):
    x, y, w, h = pos
    return {
        "id": pid, "type": "table", "title": title, "description": text, "datasource": DS,
        "gridPos": {"x": x, "y": y, "w": w, "h": h},
        "targets": [target(ref, expr, "__auto", instant=True, table=True) for ref, expr in exprs.items()],
        "options": {"showHeader": True, "cellHeight": "sm",
                    "footer": {"show": False, "reducer": ["sum"], "countRows": False, "fields": ""}},
    }


def table_transforms(keys, names, order, sort_field, limit=None):
    refs = list(names)
    # A lone table query names its value column "Value"; several name theirs "Value #<ref>".
    column = (lambda ref: "Value") if len(refs) == 1 else (lambda ref: f"Value #{ref}")
    steps_ = [
        {"id": "merge", "options": {}},
        {"id": "sortBy", "options": {"sort": [{"field": "Time", "desc": False}]}},
        {"id": "groupBy", "options": {"fields": {
            **{key: {"aggregations": [], "operation": "groupby"} for key in keys},
            **{column(ref): {"aggregations": ["lastNotNull"], "operation": "aggregate"} for ref in refs}}}},
        {"id": "organize", "options": {
            "excludeByName": {},
            "indexByName": {**{key: i for i, key in enumerate(keys)},
                            **{f"{column(ref)} (lastNotNull)": i + len(keys) for i, ref in enumerate(order)}},
            "renameByName": {**keys, **{f"{column(ref)} (lastNotNull)": names[ref] for ref in refs}}}},
        {"id": "filterByValue", "options": {"filters": [{"fieldName": sort_field, "config": {
            "id": "greater", "options": {"value": 0}}}], "type": "include", "match": "all"}},
        {"id": "sortBy", "options": {"sort": [{"field": sort_field, "desc": True}]}},
    ]
    if limit:
        steps_.append({"id": "limit", "options": {"limitField": limit}})
    return steps_


def table_defaults():
    return {"color": {"mode": "thresholds"}, "unit": "short",
            "custom": {"align": "auto", "cellOptions": {"type": "auto"}, "filterable": False, "inspect": False},
            "thresholds": steps((None, "text")), "mappings": []}


def share_bar(color, width):
    return (("custom.width", width), ("unit", "percentunit"), ("decimals", 1), ("min", 0), ("max", 1),
            ("color", {"mode": "fixed", "fixedColor": color}),
            ("custom.cellOptions", {"type": "gauge", "mode": "basic", "valueDisplayMode": "text"}))


def speed_table(pid, pos, title, text, split, color):
    """One client's models, one row per model and speed setting."""
    panel = table_base(pid, pos, title, text, {"A": split})
    panel["fieldConfig"] = {"defaults": table_defaults(), "overrides": [
        # Model and API value share the width left over, so the table also fits a third of a laptop screen.
        override("Model", ("custom.minWidth", 84), ("mappings", model_mappings(with_speed=False))),
        override("Speed", ("custom.width", 92), ("mappings", pill_mapping(SPEEDS)),
                 ("custom.cellOptions", {"type": "pill"})),
        # One cell carries the amount and its bar; the longest bar is this client's biggest row.
        override("API value", ("custom.minWidth", 112), ("unit", "currencyUSD"), ("decimals", 2), ("min", 0),
                 ("color", {"mode": "fixed", "fixedColor": color}),
                 ("custom.cellOptions", {"type": "gauge", "mode": "basic", "valueDisplayMode": "text"})),
    ]}
    panel["transformations"] = table_transforms({"model": "Model", "speed": "Speed"},
                                                {"A": "API value"}, ["A"], "API value")
    return panel


def models_table(pid, pos):
    by = "provider,model"
    value = union(period(VALUE, SEL, by), period(OR_COST, SEL_OR, by))
    tokens = union(period(TOKENS, SEL, by), period(OR_TOKENS, SEL_OR, by))
    output = union(period(TOKENS, SEL + ',kind="output"', by), period(OR_TOKENS, SEL_OR + ',kind="output"', by))
    # Share of a model's value that rests on an estimate: all of it, part of it, or (no series) none.
    estimated = f"(({period(FALLBACK, SEL, by)} > 0) / {period(VALUE, SEL, by)})"
    pricing = union(union(f"({estimated} >= 0.995) * 0 + 1", f"({estimated} < 0.995) * 0 + 3"),
                    f"({period(OR_COST, SEL_OR, by)} > 0) * 0 + 2")
    exprs = {"A": tokens, "B": output, "C": value, "D": f"{value} / scalar(sum({value}))",
             "E": f"{value} / {tokens} * 1e6", "F": pricing}
    names = {"A": "Tokens", "B": "Output", "C": "API value", "D": "Share", "E": "$ / 1M tokens", "F": "Pricing"}
    clients = {p: (CLIENT_NAMES[p], c) for p, c in COLORS.items()}
    pricing_map = [{"type": "value", "options": {"1": {"text": "estimate", "color": WARN, "index": 0},
                                                 "2": {"text": "real spend", "color": COLORS["openrouter"],
                                                       "index": 1},
                                                 "3": {"text": "part estimate", "color": WARN, "index": 3}}},
                   {"type": "special", "options": {"match": "null",
                                                   "result": {"text": "list price", "color": MUTED, "index": 2}}}]
    panel = table_base(pid, pos, "Models", TEXT["models"], {ref: exprs[ref] for ref in "ABCDEF"})
    # No per-column filter icons: the Client and Model pickers do that job, and the icons clip the headers.
    panel["fieldConfig"] = {"defaults": table_defaults(), "overrides": [
        override("Client", ("custom.width", 112), ("mappings", pill_mapping(clients)),
                 ("custom.cellOptions", {"type": "pill"})),
        override("Model", ("custom.minWidth", 124), ("mappings", model_mappings(with_speed=True))),
        override("API value", ("custom.width", 88), ("unit", "currencyUSD"), ("decimals", 2),
                 ("custom.align", "right")),
        override("Share", *share_bar(MUTED, 150)),
        override("Tokens", ("custom.width", 106), ("decimals", 2), ("custom.align", "right")),
        override("Output", ("custom.width", 106), ("decimals", 2), ("custom.align", "right")),
        override("$ / 1M tokens", ("custom.width", 118), ("unit", "currencyUSD"),
                 ("decimals", 2), ("custom.align", "right")),
        override("Pricing", ("custom.width", 116), ("mappings", pricing_map),
                 ("custom.cellOptions", {"type": "color-text"})),
    ]}
    panel["transformations"] = table_transforms({"model": "Model", "provider": "Client"}, names,
                                                ["C", "D", "A", "B", "E", "F"], "API value", limit=60)
    # Rows with no tokens (a zero-value leftover series) stay out, as before.
    panel["transformations"][4]["options"]["filters"][0]["fieldName"] = "Tokens"
    return panel


LINE = {"drawStyle": "line", "lineInterpolation": "stepAfter", "lineWidth": 2, "fillOpacity": 12,
        "gradientMode": "opacity", "showPoints": "never", "pointSize": 4, "spanNulls": True,
        "insertNulls": False, "axisPlacement": "auto", "axisBorderShow": False, "axisCenteredZero": False,
        "axisColorMode": "text", "scaleDistribution": {"type": "linear"},
        "stacking": {"mode": "none", "group": "A"}, "thresholdsStyle": {"mode": "off"},
        "hideFrom": {"legend": False, "tooltip": False, "viz": False}}


def line_chart(pid, pos, title, text, expr, legend, unit, decimals, color, **defaults):
    """One measure, one axis: the title names the single series, so there is no legend."""
    x, y, w, h = pos
    return {"id": pid, "type": "timeseries", "title": title, "description": text,
            "datasource": DS, "gridPos": {"x": x, "y": y, "w": w, "h": h},
            "targets": [target("A", expr, legend)],
            "options": {"legend": {"showLegend": False, "displayMode": "list", "placement": "bottom", "calcs": []},
                        "tooltip": {"mode": "single", "sort": "none"}},
            "fieldConfig": {"defaults": {"color": {"mode": "fixed", "fixedColor": color}, "unit": unit,
                                         "decimals": decimals, "custom": copy.deepcopy(LINE), "mappings": [],
                                         "thresholds": steps((None, "green")), **defaults},
                            "overrides": []}}


def body_panels():
    kinds = {"cache_read": "Cache reads", "input": "Input", "output": "Output + reasoning",
             "cache_write": "Cache writes"}
    codex_sel = 'origin="client",provider="codex",' + FILTER
    speed_sel = 'origin="client",provider="codex",model=~"{models}",'.format(models='|'.join(SPEED_MODELS)) + FILTER
    speed_mix = [override(f"{model} {speed}", ("displayName", f"{name} {label}"),
                          ("color", {"mode": "fixed", "fixedColor": color}))
                 for model, name in SPEED_MODELS.items() for speed, (label, color) in SPEEDS.items()
                 if model not in {"gpt-6.1-terra", "gpt-6.3-astra"} or speed != "ultrafast"]
    by = "provider,model"
    value_by_model = union(period(VALUE, SEL, by), period(OR_COST, SEL_OR, by))
    fallback = f"({period(FALLBACK, SEL)} or vector(0))"
    grok_used = f'last_over_time({GROK_USED}{{window="weekly"}}[2h] @ now())'
    grok_resets = f'(last_over_time({GROK_RESETS}{{window="weekly"}}[2h] @ now()) - now()) > 0'
    grok_age = f'now() - last_over_time({GROK_OBSERVED}{{window="weekly"}}[2h] @ now())'
    quiet = ("color", {"mode": "fixed", "fixedColor": MUTED})
    return [
        row(300, 3, "Where the value went"),
        bars(310, (0, 4, 16, 9), "API value per day", TEXT["per_day"],
             union(daily(VALUE, SEL, "provider"), daily(OR_COST, SEL_OR, "provider")), "{{provider}}", "currencyUSD"),
        bar_list(311, (16, 4, 8, 9), "By client", TEXT["by_provider"],
                 f"sort_desc({union(period(VALUE, SEL, 'provider'), period(OR_COST, SEL_OR, 'provider'))} > 0)",
                 "{{provider}}", "currencyUSD", 2, provider_colors()),

        row(306, 13, "Each client by model and speed"),
        speed_table(319, (0, 14, 8, 11), "Claude Code by model & speed", TEXT["client_speed"],
                    client_speed_split(SEL + ',provider="claude-code"'), COLORS["claude-code"]),
        speed_table(318, (8, 14, 8, 11), "Codex by model & speed", TEXT["codex_speed"],
                    codex_speed_split(codex_sel), COLORS["codex"]),
        speed_table(320, (16, 14, 8, 11), "Droid by model & speed", TEXT["client_speed"],
                    client_speed_split(SEL + ',provider="droid"'), COLORS["droid"]),

        row(301, 25, "All models"),
        stat(324, (0, 26, 12, 3), [("Models used", f"count(({value_by_model}) > 0) or vector(0)"),
                                   ("OpenRouter spend", f"{period(OR_COST, SEL_OR)} or vector(0)")],
             "currencyUSD", 2, named_text(("Models used", "models_used"), ("OpenRouter spend", "openrouter")),
             color="text", value_size=22, overrides=[
                 override("Models used", ("unit", "none"), ("decimals", 0)),
                 override("OpenRouter spend", ("color", {"mode": "fixed", "fixedColor": COLORS["openrouter"]}))]),
        stat(325, (12, 26, 12, 3), [("At official prices", f"1 - ({fallback} / {period(VALUE, SEL)})"),
                                    ("On an estimate", fallback)],
             "currencyUSD", 2, named_text(("At official prices", "official"), ("On an estimate", "estimated")),
             color="text", value_size=22, overrides=[
                 override("At official prices", ("unit", "percentunit"), ("decimals", 1),
                          ("color", {"mode": "thresholds"}), ("thresholds", steps((None, WARN), (0.9, GOOD))))]),
        models_table(312, (0, 29, 24, 11)),
        bars(313, (0, 40, 24, 10), "API value per day by model", TEXT["per_model"],
             f"topk_max(10, {union(daily(VALUE, SEL, 'provider,model'), daily(OR_COST, SEL_OR, 'provider,model'))})",
             "{{provider}} / {{model}}", "currencyUSD", shades=True, legend_table=True),

        row(302, 50, "Tokens"),
        bars(314, (0, 51, 16, 8), "Tokens per day", TEXT["tokens_day"],
             union(daily(TOKENS, SEL, "provider"), daily(OR_TOKENS, SEL_OR, "provider")), "{{provider}}", "short"),
        bar_list(315, (16, 51, 8, 8), "Tokens by kind", TEXT["kinds"],
                 f"sort_desc({add(period(TOKENS, SEL, 'kind'), period(OR_TOKENS, SEL_OR, 'kind'))} > 0)",
                 "{{kind}}", "short", 2,
                 [override(k, ("displayName", v)) for k, v in kinds.items()], name_placement="top"),

        row(303, 59, "Plans & limits"),
        line_chart(317, (0, 60, 7, 8), "Codex weekly limit used", TEXT["limit_chart"],
                   f'max(max_over_time({LIMIT}{{window="weekly"}}[$__interval]))', "weekly limit used",
                   "percentunit", 0, COLORS["codex"], min=0, max=1),
        line_chart(321, (7, 60, 5, 8), "Codex credits", TEXT["credit_chart"],
                   f"max(last_over_time({CREDITS}[$__interval]))", "credits left", "short", 0, COLORS["codex"]),
        bar_list(316, (12, 60, 6, 8), "Codex speed mix", TEXT["speed"],
                 f"sort_desc(topk(7, {period(SPEED, speed_sel + ',billing!=\"api\"', 'model,speed')} > 0))",
                 "{{model}} {{speed}}", "short", 2, speed_mix, title_size=11, value_size=11, name_placement="top"),
        stat(322, (18, 60, 6, 8), [("used this week", grok_used), ("resets in", grok_resets), ("read", grok_age)],
             "percentunit", 1, TEXT["grok"], title="Grok bots plan",
             thresholds=steps((None, GOOD), (0.75, WARN), (0.85, BAD)),
             overrides=[override("resets in", ("unit", "s"), ("decimals", 1), quiet),
                        override("read", ("unit", "s"), ("decimals", 0), quiet,
                                 ("displayName", "figure read (ago)"))], value_size=22, lines=True),
    ]


def _walk(panels):
    for panel in panels:
        yield panel
        yield from _walk(panel.get("panels") or [])


def build(existing: dict, uid: str) -> dict:
    carried = {p["id"]: p for p in _walk(existing.get("panels", []))}

    def carry(pid, pos, base):
        if pid not in carried:
            raise SystemExit(f"panel {pid} is missing from the current estate.json")
        panel = copy.deepcopy(carried[pid])
        x, y, w, h = pos
        panel["gridPos"] = {"x": x, "y": base + y, "w": w, "h": h}
        return panel

    about = {"id": 330, "type": "text", "title": "", "gridPos": {"x": 0, "y": 71, "w": 24, "h": 15},
             "options": {"mode": "markdown", "content": ABOUT}}
    panels = header_cards() + body_panels()
    panels.append(row(304, 68, "Local GPU & inference", collapsed=True,
                      panels=[carry(pid, pos, 69) for pid, pos in LOCAL_PANELS.items()]))
    panels.append(row(305, 69, "Pipeline & Hermes", collapsed=True,
                      panels=[carry(pid, pos, 70) for pid, pos in PIPELINE_PANELS.items()]))
    panels.append(row(307, 70, "About these numbers", collapsed=True, panels=[about]))

    def variable(name, label, expr, text):
        query = f"query_result(sum by ({name})({expr}))"
        return {"type": "query", "name": name, "label": label, "description": text, "datasource": DS,
                "definition": query, "query": query, "regex": f'/{name}="([^"]+)"/', "refresh": 1, "sort": 1,
                "includeAll": True, "multi": True, "allValue": ".*",
                "current": {"selected": True, "text": ["All"], "value": ["$__all"]},
                "options": [], "hide": 0, "skipUrlSync": False}

    def link(title, url, tip, period_link):
        return {"asDropdown": False, "icon": "",
                "includeVars": period_link, "keepTime": not period_link, "tags": [], "targetBlank": False,
                "title": title, "tooltip": tip, "type": "link", "url": url}

    base = "/d/aiobs-estate/ai-estate"
    return {
        "id": None, "uid": uid, "title": "AI Estate" if uid == "aiobs-estate" else "AI Estate (preview)",
        "description": "What your AI usage is worth at official API list prices, where it went (client, model, "
                       "speed, tokens), your plan limits and the local GPU box. Pick a period with the buttons "
                       "or the time picker; totals follow it. How to read it: About these numbers, at the bottom.",
        "tags": ["aiobs"], "timezone": REPORTING_ZONE, "editable": True, "graphTooltip": 1, "schemaVersion": 39,
        "version": existing.get("version", 1), "refresh": "5m",
        "time": {"from": "now/M", "to": "now"},
        "timepicker": {"refresh_intervals": ["1m", "5m", "15m", "1h"]},
        "fiscalYearStartMonth": 0, "liveNow": False,
        "links": [link("Today", f"{base}?from=now%2Fd&to=now", "Today so far", True),
                  link("Last 7 days", f"{base}?from=now-7d&to=now", "A rolling 7 days", True),
                  link("This month", f"{base}?from=now%2FM&to=now", "This calendar month so far", True),
                  link("Last month", f"{base}?from=now-1M%2FM&to=now-1M%2FM", "The whole previous calendar month", True),
                  link("Last 30 days", f"{base}?from=now-30d&to=now", "A rolling 30 days", True),
                  link("GPU", "/d/aiobs-gpu/gpu-detail", "Open the GPU detail dashboard", False),
                  link("Inference", "/d/aiobs-inference/inference-detail",
                       "Open the inference detail dashboard", False)],
        "templating": {"list": [
            variable("provider", "Client",
                     f'max_over_time({VALUE}{{origin="client"}}[400d]) or '
                     f'max_over_time({OR_COST}{{origin="client",provider="openrouter"}}[400d])',
                     "Clients (Claude Code, Codex, Droid, OpenRouter) with any priced usage in the last 400 days."),
            variable("model", "Model",
                     f'max_over_time({VALUE}{{origin="client",provider=~"$provider"}}[400d]) or '
                     f'max_over_time({OR_COST}{{origin="client",provider="openrouter",provider=~"$provider"}}[400d])',
                     "Models of the selected clients with any priced usage in the last 400 days."),
        ]},
        "annotations": existing.get("annotations", {"list": []}),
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
