# AGENTS.md — ai-estate-obs

Rules for any agent (Claude, Droid, Codex) working in this repository. Global context: `~/.claude/CLAUDE.md`.

## Scope
- Dashboards: `hub/grafana/dashboards/*.json` (provisioned from the repo — no click-built panels).
- Collector: `workstation/aiobs_collector/`; hub stack: `hub/`; GPU box: `gpu-box/`.
- This repo is edited by more than one session. Re-read a file from disk immediately before editing it, and never overwrite changes you did not make.

## Safety
- Grafana (:3000) and VictoriaMetrics (:8428) stay bound to the tailnet only. Never expose them publicly.
- No secrets in commits or output. `config/estate.env` is gitignored; the Grafana admin password lives on the hub at the path in `AIOBS_GRAFANA_ADMIN_PASSWORD_FILE`.
- Do not change the tested cost/token query rules without a reason and a passing lint: no `increase()` on the pushed counters, forward-looking bars (`offset -$__interval`, whose size follows the period, the first and the last cut at its edges so that the bars add up to the total; until 2026-12-23 `offset -1d`), estate period totals anchored to the picked range with millisecond-exact `@ (${__from} / 1000)` / `@ (${__to} / 1000)` (whole-second `${__to:date:seconds}` drops the 23:59:59.999 day-end sample), live cards pinned with `@ now()` inside the window (`f(m[w] @ now())`; outside it, the answer can be five minutes old), tables never in Grafana's table format (one tap on a cell would filter the page empty). See `workstation/tests/test_dashboards.py` and the README.
- `estate.json` is generated: edit `scripts/build_estate_dashboard.py`, rerun it, and the lint checks the two match. Its nine local-GPU panels (`LOCAL_PANELS`) are carried over by id, so edit those in the JSON and rerun the generator.
- Dashboard dollars are API list-price value from the `usage` lane (`workstation/aiobs_collector/prices.py`). Never edit a price entry to correct the past; add a new entry with a later `since`. Frozen days are never re-pushed.

## Tests
- Run the full suite from `workstation/` before any deploy: `python3 -m unittest discover -s tests` (451 tests on 2026-12-24). It must pass.

## Deploy
- Dashboards only: `rsync -az hub/grafana/dashboards/ remy-bot:/opt/observability/grafana/dashboards/`. Grafana re-reads provisioned files within ~10 s; no restart.
- Preview first: a copy with uid `aiobs-estate-preview` goes to the hub's dashboard dir only (never the repo — the uid test expects exactly 3 files), gets screenshotted at 1920 and 1440 wide, then is deleted.
- Rollback: `git checkout` the file, then the same rsync.
- A full `scripts/deploy-hub.sh` run needs explicit owner approval.

## Git
- Commits and pushes each need the owner's explicit go. Commit by explicit pathspec.

## Owner decisions
- 2026-10-14: Recheck and stop the identified stuck home-wide search and orphaned tokscale processes; fix whole-process-group timeout cleanup and use the installed pinned tokscale binary; verify live dashboard lane recovery. Leave all code changes uncommitted. (Committed and pushed as 59e5190 on 2026-10-15 at the owner's go.)
- 2026-10-15: Keep the dashboard current on every model Claude Code, Codex and Droid use: official list-price entries for models in use, and every Claude Code config dir counted (`AIOBS_CLAUDE_PROJECTS` comma list). See `docs/handoffs/2026-10-15-model-coverage.md`.
- 2026-10-20: Show GPT-6.1 Sol's Standard / Fast / Ultrafast on the dashboard, in "Where the value went" at the top; Sol Ultrafast priced at 6x from 2026-10-19. Live; committed and pushed as 35a784d at the owner's go. See `docs/handoffs/2026-10-20-sol-speed-tiers.md`.

- 2026-10-27: Add GPT-6.1 Terra to the live dashboard and speed collector. Standard/Fast supported; keep daily API value labelled estimate where request-level long-context tiers are unavailable. See `docs/handoffs/2026-10-27-terra-dashboard.md`. Included in the owner-authorized dashboard commit/push on 2026-11-08.

- 2026-11-08: Show and account for Astra Fast/Ultrafast, Claude Code Opus 5.5 Fast, and Droid speed modes on the live dashboard. Preserve frozen usage totals and prior Terra work. Owner subsequently authorized committing and pushing the dashboard changes in this chat. See `docs/handoffs/2026-11-08-client-speed-coverage.md`.

- 2026-11-10: Add Fable 5.2 to the live dashboard with verified Standard/Fast API list prices. Preserve frozen history and existing model rates. See `docs/handoffs/2026-11-10-fable52-dashboard.md`. Owner subsequently authorized committing and pushing these changes on 2026-11-10.

- 2026-11-14: Make the AI Estate dashboard easy for a person to read, measure and show the models of Claude Code, Codex and Droid accurately, and add the Grok bots if possible (owner, Claude Code chat). Done as a layout pass in `scripts/build_estate_dashboard.py` (period buttons, everyday client and model names, one model-and-speed table per client, three pricing states, About section), a `grok-plan` collector lane (the Grok Bot plan's weekly usage figure; per-model Grok tokens do not exist on this machine), and a corrected Sonnet 5.5 cache-read rate from 2026-11-13. Cost and token query rules unchanged. Live on the tailnet hub; not committed or pushed. See `docs/handoffs/2026-11-14-dashboard-readability.md`.

- 2026-11-28: Bring the dashboard up to date on the newest models (owner, Claude Code chat: "it is still listing older models"). Added GPT-6.2 Astra and GPT-6.2 Sol (official rates, Fast 2x, Ultrafast 3x until 2027-03-01 then 6x, Codex speed coverage), Mythos 5.2, and everyday names for Auto-review and the Gemini 4 models. Frozen days and query rules unchanged; no tool's model settings changed. Live on the tailnet hub. Committed and pushed as 7c5e59c at the owner's go on 2026-11-28 (the push also carried fbd8bb4, the 11-14 work). See `docs/handoffs/2026-11-28-latest-models.md`.

- 2026-12-11: Owner authorized adding GPT-6.3 Astra to live AI Estate Grafana and its existing Mac collector with one refresh. Standard and Fast, with request-level long-context pricing for Codex. Version 43 verified at 1920 and 1440. Schedule unchanged. The owner subsequently authorized a commit and push of the Astra changes to main.

- 2026-12-11: Owner chose Dubai time consistently for the AI Estate dashboard and collector and authorized the tested live fix. Match Tokscale's Asia/Dubai date buckets even when the Mac travels. Version 44 verified. Astra 6.3 requests crossing midnight follow Tokscale 4.14 request dates. No frozen ledger rewrite or schedule change. See `docs/handoffs/2026-12-11-astra-dubai.md`.

- 2026-12-21: Owner asked to add Opus 5.6, include Droid and bring everything else up to date, and to polish the dashboard on phone and desktop. Added Opus 5.6, Sonnet 5.6 and Gemini 4 official rates, everyday names, and fewer, combined summary cards. Version 45 is live. Query rules, frozen days and schedule unchanged. Owner then authorized the commit and push, which also carried the 12-11 Dubai-day changes. See `docs/handoffs/2026-12-21-opus56-and-phone-layout.md`.

- 2026-12-23: Owner asked for a new pass over the dashboard: polished, easy for a person to read, no overflow in any table, fast, and every Droid model, every Claude Code model, every CLI, and Codex through the ChatGPT app and the CLI counted; then a review, its findings fixed, and a commit and push. Done on all three pages. Choices made in that pass: the Client and Model filters take one choice at a time (several were lost on a touch screen), Codex speeds read "n/a" where the speed counter disagrees with the usage lane, and bars follow the length of the period. Standard, Fast and Ultrafast stay visible. Prices, frozen days, the collector and its schedule unchanged. See `docs/handoffs/2026-12-23-dashboard-redesign.md`.

- 2026-12-23: Owner: "Fix the counter" (the Codex speed counter), so that the missing speeds show again. The `codex-speed` lane now reads compressed sessions too, closes a day after two days, and takes a speed the log missed from the session's own setting; its history was rebuilt once under new names (`_v2`). `--backfill` leaves days already sent of a corrected counter alone. Prices, frozen days of the `usage` lane and the schedule unchanged. See `docs/handoffs/2026-12-23-codex-speed-counter.md`.

- 2026-12-23: Owner said "Add Glimmer": readings for Glimmer 1.5 on the Inference page. Its launcher in `local-llm-console` logs one line of figures per answer, `gpu-box/qwengine_metrics.py` reads that line as `muse:*`, and the page has Muse as its fifth engine. The yes covered one reload of Glimmer, the adapter's restart and that one page. Live on the tailnet hub. See `docs/handoffs/2026-12-23-inference-no-readings.md`.

- 2026-12-24: Owner said "Add it too": Glimmer on the AI Estate page as well. Both pages now read the same five engines. `muse:engine_info` only says that the server is there, so it never counts as a running request. "Cache used" shows "–" instead of -1 when an engine does not report it. Live as version 48. Owner then said "Commit push": the Codex speed counter and Glimmer were committed separately and pushed the same day. See `docs/handoffs/2026-12-23-inference-no-readings.md`.
