# Latest models on the dashboard — 2026-11-28

Owner ask (Claude Code chat, 2026-11-28): the Grafana AI dashboard still lists older models; update it for the
newer ChatGPT and Claude models, and bring the whole thing up to date. Read as: the dashboard and its collector,
not any tool's model settings (none were changed).

## What was wrong

The dashboard had no name, no official price and no speed coverage for models in use since 17 Nov:
`gpt-6.2-astra` (Codex's main model now), `gpt-6.2-sol`, `codex-auto-review`, `gemini-4-neon` (Droid). They showed
as raw IDs on tokscale's estimate, and the Codex speed panels ignored them. Mythos 5.2 was also missing.

## Changed

- `workstation/aiobs_collector/prices.py`
  - `gpt-6.2-astra`: $8 in, $0.40 cached, $10 / $20 cache writes (30 min / 12 h), $40 out. Fast 2x, Ultrafast 3x
    through 2027-02-28, then 6x (a second entry, `since="2027-03-01"`). No >272K tier modelled: Codex runs it with a
    258,400-token window (largest prompt 244,959 of 10,277 requests).
  - `gpt-6.2-sol`: $2 / $0.10 / $2.50 / $5 / $10, same speed rule, 272K tier as Terra (2x input and cache, 1.5x
    output). Codex runs it with a 475,000 window and 40 of 534 requests were over 272K, so daily usage keeps the
    estimate, as Terra does.
  - `claude-mythos-5-2`: same rates as Fable 5.2, Fast 2x. Not in use yet.
  - Both vendors' pricing pages were re-read: no existing entry differed.
- `workstation/aiobs_collector/lane_codex_speed.py`: the two 6.2 models are tracked. Credit rates 200 / 10 / 1,000
  (Astra) and 50 / 2.5 / 250 (Sol). Their own multipliers: included usage Fast 2, Ultrafast 6; purchased credits
  Fast 2, Ultrafast 3 until 2027-03-01, then 6 (`multipliers()`). Older models keep 2.5 / 8 and 2 / 6.
- `scripts/build_estate_dashboard.py` and the generated `estate.json`: everyday names for GPT-6.2 Astra, GPT-6.2
  Sol, GPT-6 Sol, Auto-review, Mythos 5.2, Gemini 4 Neon / Carbon / Hydrogen, GLM 5.2, DeepSeek V4 Pro. Codex speed
  mix covers the 6.2 models; its labels carry the version ("Astra 6.2", "Astra 6", "Sol 6.1", "Terra 6.1"; they were
  "Astra", "Sol", "Terra"), its text is smaller (11 px) and it shows the seven biggest rows (`topk(7)`), because
  This month has about 14 and the panel only holds seven. The full split is in "Codex by model & speed". Cost
  and token query rules unchanged.
- Tests: 5 new, 388 pass. README: the Ultrafast multiplier line.

Sources fetched 2026-11-28 (Firecrawl, live):
- https://developers.openai.com/api/docs/pricing
- https://developers.openai.com/api/docs/models/gpt-6.2-astra and `/gpt-6.2-sol`
- https://learn.chatgpt.com/docs/pricing and `/docs/agent-configuration/speed`
- https://platform.claude.com/docs/en/about-claude/pricing

## Live state (2026-11-28, about 22:45 local)

- Built and tested in a `git archive` copy, copied into the working tree straight after the 22:40 collector run,
  then one `--backfill` run: 10,727 samples, receipt HEALTHY, all seven lanes up.
- Dashboard published with the dashboards-only rsync: live version 42, panels equal the repo file. The 22:50
  scheduled run on the new code was HEALTHY (377 samples, no failed lanes). Preview
  (`aiobs-estate-preview`) screenshotted at 1920 and 1440, then deleted from the hub (404 confirmed).
- Check: for GPT-6.2 Astra the usage value equals the speed feed for today ($132.83) and since 27 Nov ($190.28).
- Committed as 7c5e59c and pushed to `main` on 2026-11-28 at the owner's go ("Commit and push it"), after a
  public-repo scrub. The push also carried fbd8bb4 (the 11-14 readability work), which was committed but unpushed.

## Limits the owner should know

- **Before 27 Nov the speed of GPT-6.2 use is not recorded.** Codex's diagnostic log keeps about 30 hours and the
  collector only kept speed tags for models it tracked. So 17 to 26 Nov ($1,202) is valued at Standard and shows
  as "no tag" and "part estimate". If that use was Ultrafast, its API value was up to 3x that. It cannot be
  recovered. Those days are frozen as well.
- 17 and 18 Nov session logs are already compressed, so the speed feed starts on 19 Nov. The Codex table splits
  each model's Models total in the proportions the speed feed has, so its rows still add up.
- "On an estimate" over a period that includes 17 Nov (This month, for example) reads about $94 high: that
  counter cannot go down when a model moves from estimate to list price, and after the backfill the extra sits
  at the start of the series (same as GPT-5.6 Luna on 10-15). Periods starting 18 Nov or later are right
  (checked: since 27 Nov reads $0.00).
- GPT-6.2 Sol's daily value stays on tokscale's Standard estimate (Terra rule). Today that was $6.15 against
  $17.93 in the request-level speed feed. Pricing it from the speed feed would change a tested cost rule: not done.
- Gemini 4 Neon ($44 in 14 days, Droid) has a name now but stays on the estimate: Google's page gave $3 / $15 /
  $0.15, and whether it has prompt-size tiers was not confirmed.
- Auto-review (`codex-auto-review`) has no published price and stays on the estimate.
- GPT-5.6 Sol's promotional price ends 30 Nov 2026. It is not in recent use. If it comes back, add a new entry
  with a later `since`.

## Evidence and rollback

- `private/latest-models-20261128/`: `before/` (the seven files as they were), `live-before.json`,
  `live-after.json`, `collector-state.before.json`, `preview-*.png` (7 days and This month, 1920 and 1440), `live-1440.png`, `live-month-*.png` (before the top-7 fix).
- Rollback, display only: `git checkout` `hub/grafana/dashboards/estate.json` and `scripts/build_estate_dashboard.py`,
  then the dashboards rsync. Collector: `git checkout` the two collector files. Do not restore collector state or
  rewrite frozen days; the new series can stay stored.

## Open

- Still uncommitted, not part of this work: the `com.aiobs.collector.plist.tmpl` edit and the untracked 11-11
  handoff. Owner decision.
- Possible next steps, not done: confirm Gemini 4 Neon's tiers and price it; value Terra and 6.2 Sol days from the
  request-level speed feed.
