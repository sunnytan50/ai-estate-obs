# Opus 5.6, Gemini 4 prices and the phone layout: 2026-12-21

Owner request (Claude Code chat, 2026-12-21): update the Grafana dashboard with Opus 5.6, include Droid and bring
everything else up to date; then polish the dashboard on phone and desktop.

## Changed

- `workstation/aiobs_collector/prices.py`: Opus 5.6 ($4 / $20, cache read $0.20, writes $5 / $8, Fast 2x) and
  Sonnet 5.6 ($2 / $10, cache read $0.10, writes $2.50 / $4, no Fast price). Gemini 4 Neon, Carbon and Hydrogen at
  Google's flat rates from 2026-12-21 (the oldest day not yet frozen), with 1.25x cache writes from 2027-01-12.
- `scripts/build_estate_dashboard.py` and the generated `estate.json`:
  - everyday names for Opus 5.6, Sonnet 5.6, more Gemini, GLM and Grok models and the local Qwen4; Antigravity has a
    name and its own colour (it shared Codex's blue);
  - the per-model chart legend shows everyday names (was raw IDs);
  - four headline cards instead of seven and two summary cards instead of four, since a phone stacks panels one per
    line. No value was removed;
  - Models table: Model, Client and API value come first and fit a phone; column filter icons removed (they clipped
    the headers; the Client and Model pickers remain);
  - period buttons have no icons; GPU Detail and Inference Detail are now labelled GPU and Inference;
  - Tokens by kind puts names above the bars ("Output + reasoning" was cut off).
- Cost and token query rules, frozen days and the collector schedule are unchanged. No backfill was run.

Sources, fetched live 2026-12-21: platform.claude.com pricing, developers.openai.com API pricing,
ai.google.dev Gemini API pricing.

## Checked

- Droid: tokscale's all-time tokens per model equal Droid's own session files exactly.
- 398 tests pass (4 new). Preview checked at 390, 1440 and 1920 wide, then removed. Live version 45 equals the repo.

## Limits

- Opus 5.6 was on an estimate for its first hours, so $48.11 stays in "On an estimate" for periods that include
  21 Dec and its Pricing reads "part estimate" there. That counter cannot go down.
- Gemini 4 days up to 20 Dec are frozen on the estimate; for Neon it equals Google's price on the days compared.
- Still on an estimate: Auto-review (no published price), GPT-6.2 Sol and GPT-6.1 Terra (request-size tiers).
- OpenAI now lists a >272K tier for GPT-6 Luna; it is not modelled (use here is a few cents).
- On a phone Grafana's own floating side-panel button can cover a value; adding `&kiosk` to the address hides it.
- Droid's 5-hour plan limit was not found in its local files, so there is no Droid limit card.

## State and rollback

- Live on the tailnet hub. After the 21:30 collector run Opus 5.6 read $60.57 at list price and its estimate stayed at $48.11.
- Committed and pushed at the owner's go on 2026-12-21, together with the 12-11 Dubai-day work, which shares these
  files. Committed separately on 2026-12-22: the collector plist template (3e26d9a) and the qwengine telemetry
  (bc837f8). The 11-11 handoff stays local.
- The layout described here was replaced on 2026-12-23: see `2026-12-23-dashboard-redesign.md`.
- Evidence and the previous files: `private/opus56-polish-20261221/` (`before/`, `live-before.json`,
  `collector-state.before.json`, screenshots). To undo the display, restore `before/estate.json` and
  `before/build_estate_dashboard.py`, then rsync `estate.json`. Do not restore collector state.
