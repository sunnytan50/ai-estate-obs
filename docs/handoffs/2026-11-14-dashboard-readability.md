# Dashboard readability, model accuracy and Grok bots: 2026-11-14

Owner request (Claude Code chat, 2026-11-14): make the AI Estate Grafana dashboard beautiful and easy for a
person to read and to switch between views; measure and show the models of Claude Code, Codex and Droid
accurately; add the Grok bots if possible.

## What changed

Dashboard (`scripts/build_estate_dashboard.py`, regenerated `hub/grafana/dashboards/estate.json`):

- Period buttons: Today, Last 7 days, This month, Last month, Last 30 days. The Provider filter is labelled Client.
- Headline row: API value with the equally long period before it, Today, Avg per day, Tokens, Codex limit with
  its reset time, Codex credits, Pipeline. Two-value cards put one value per line so they do not collide on a laptop.
- Clients and models show everyday names (Claude Code, Opus 5.5, GPT-6 Astra). Add a new model to `MODEL_NAMES`;
  an unlisted model shows its raw ID.
- Daily charts are bar charts labelled with the day (`14 Nov`), one bar per local day. Queries are unchanged.
- "Each client by model and speed": one table per client (Claude Code, Codex, Droid) with a Speed label
  (Standard, Fast, Ultrafast, no tag) and the amount with a bar. No row limit.
- The Codex table now lists every Codex model. A model the speed feed does not cover (GPT-6 Luna, older models)
  appears under no tag with its whole value; before, it was missing from that panel.
- Models table: Pricing has three states. `part estimate` means only some days lacked an official rate. Before,
  one estimated day labelled the whole row `estimate` (Fable 5.2 used before its 9 Nov price date).
- New strip above Models: Models used, At official prices, On an estimate, OpenRouter spend (moved from the top row).
- "Plans & limits": the Codex limit and credits are two single-axis charts (was one chart with two axes),
  Codex speed mix, and the new Grok bots plan card.
- "About these numbers" (collapsed, at the bottom) explains the page and the sources in plain words.
- Pipeline headline maps up to 11 feeds down (was 6).

Collector:

- New lane `grok-plan` (`workstation/aiobs_collector/lane_grok_plan.py`): the Grok Bot plan's weekly usage
  percentage, reset time and reading time, from the Grok Bot desktop app cache or `~/.local/state/grok-usage/live.json`,
  whichever is newer. Metrics `aiobs_grok_plan_used_ratio`, `aiobs_grok_plan_resets_at_seconds`,
  `aiobs_grok_plan_observed_at_seconds`. No reading is not a failure. Enabled in `config/estate.env` (`AIOBS_LANES`).
- `prices.py`: Sonnet 5.5 cache reads are $0.10 per million (0.05x input), not $0.20. New entry from 2026-11-13,
  the oldest day not yet frozen. Frozen days keep their values. All-time effect of the old rate: about $37 too high.

## What the audit found (read-only, 2026-11-14)

- Claude Code: the collector's transcript counts match tokscale per model for 6 to 14 Nov (0.00 to 0.01%). Both
  config folders are counted.
- Codex: an independent walk of the session logs matches tokscale exactly per model for the same days.
- Droid: tokscale equals Droid's own session files exactly, all time (2,393,286,799 tokens). Droid stores one total
  per session, so a session that crosses midnight is dated to one day (19 sessions, 343M tokens all time).
- Dashboard against sources for the same days: within 0.15% (the 10-minute push lag).
- Frozen days hold far more Codex usage for October than the logs on disk now show; the October session logs are
  no longer there. That is what the freeze is for, and it means those days can no longer be re-verified.
- Prices rechecked live with Firecrawl: Anthropic (Fable 5.2, Fable 5.1, Opus 5.5, Opus 5, Sonnet 5.5, Haiku 5.5)
  and OpenAI (Astra, Sol, Terra, Luna, with Fast 2x and Ultrafast 6x). Only Sonnet 5.5 cache reads differed.
  Moonshot (Kimi) was not rechecked.
- Grok: the `grok` client in tokscale is the Grok command-line tool, last used 2026-08-16. The Grok bots run on
  xAI's side: no per-model token data exists on this Mac, only the plan's weekly percentage. Work a bot hands to
  Claude Code, Codex or Droid here is already counted under those clients.

## State

- Tests: 383 pass (`cd workstation && python3 -m unittest discover -s tests`). Generator check and `git diff --check` pass.
- Live: published to the tailnet hub with the dashboards-only rsync; the live panels equal the repo file. Preview
  removed. Collector receipt HEALTHY with seven lanes, including `grok-plan`.
- Not committed, not pushed. The repo is public: scrub before any push.
- Evidence and rollback: `private/readability-20261114/` (`live-before.json`, `live-after.json`, `audit.json`,
  `drift.txt`, the audit scripts, price pages, screenshots `before-*`, `after-*`, `estate.env.before`,
  `build_estate_dashboard.py.before`, `estate.json.before`, `test_dashboards.py.before`).
- Rollback, display only: restore the dashboard object from `live-before.json` as the hub `estate.json`. To drop the
  Grok lane: remove `grok-plan` from `AIOBS_LANES`. Do not restore collector state or rewrite frozen days.

## Open

- Owner decision: commit and push these changes (also still uncommitted: the 11 Nov headline fix).
- Possible next step, not done: extend the Codex speed feed to GPT-6 Luna so its tiers show (about $5 a week now).
- "API value per day by model" still shows raw model IDs in its legend; the colour-by-client rule matches on them.
