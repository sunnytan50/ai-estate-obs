# 2026-12-23: the Codex speed counter

Owner: "Fix the counter", after the dashboard redesign of the same day showed "n/a" where the counter of Codex speeds
disagreed with the tokens that were used.

## What was wrong

1. **Sessions vanished and came back.** Codex compresses a session exactly a week after its last change
   (`rollout-*.jsonl` becomes `.jsonl.zst`, same file time) and writes it out again when it is reopened. The lane read
   only `sessions/**/*.jsonl` and added everything up afresh on each run. A compressed session dropped out,
   `monotonic.py` banked the loss, and on reopening the whole session was counted a second time.
2. **`--backfill` spoiled the past.** The offset is added to every sample, so a backfill sent past days again with all
   that had vanished since on top, and VictoriaMetrics keeps the higher value. Runs on 20 and 27 October and
   28 November did this. GPT-6 Astra read 37% too high for October and 65% too low for November.
3. **Forked sessions were looked up under the wrong id.** A sub-agent's file carries its own header first and its
   parent's below it. The last one was used; Codex logs the requests under the first.
4. **Codex's log misses requests.** Those had no speed at all. Session files hold it since 9 July 2026
   (`thread_settings_applied`, `service_tier`; the field is left out until a speed is chosen, which is Standard).

3 and 4 also affect the dollars of the `usage` lane, which uses the same lookup: Fast and Ultrafast work without a
speed was priced at Standard.

## What changed

- `codex_sessions.py` (new): one walk over the session files for both lanes. Compressed and archived sessions too, the
  session's own id, and the speed of a request: Codex's log first, else what the session was set to when the turn
  began. Where the log knows the speed, the setting agrees on 96.9% of tokens and differs on 1.7%, mostly to the
  faster side (147,601 requests).
- `day_ledger.py` (new): the closed-days ledger, moved out of `lane_usage.py`. The speed lane uses it as well: a day
  closes after two days and is not read again.
- `lane_codex_speed.py`: new names, `aiobs_codex_speed_tokens_v2_total`, `aiobs_codex_speed_value_usd_v2_total`,
  `aiobs_codex_allowance_estimate_v2_total`, `aiobs_codex_purchased_credits_estimate_v2_total`. The old series stay
  stored and are no longer sent. A normal run takes 1.4 s instead of 3.8 s; a rebuild reads 27 GB in about 100 s and
  needs `zstd`.
- `__main__.py`: `--backfill` leaves out the days already sent of a counter that carries an offset.
- `lane_usage.py`: the same walk. Its closed days are unchanged. A session file that cannot be read now fails the run
  instead of being skipped, like its other missing sources.
- The page reads the new names. The 5% rule stays as a guard.

## Checks

- The rebuild covers 107 days. An independent reviewer's own count of the same session files gave the same tokens in all
  385 day-and-model cells.
- Against the closed days of the `usage` lane: October and December equal, September 0.4% higher, November 0.5% to 2.6%
  lower for three models (sessions deleted since).
- After the first live run, all 2,223 points of closed days in the store equal the lane's ledger, no series falls
  anywhere, the new counters carry no correction, and no closed day of the `usage` lane changed.
- 448 tests pass. 45 deliberate breaks of the new code were all caught.
- The page at 1920, 1440 and 390 pixels wide: no error, nothing cut off or overflowing.
- The page's dollars and tokens per client (the `usage` lane) do not have this fault: they are within 1.6% of the lane's
  closed days in every month since September, most of them equal. Hermes tokens come from an older counter without closed
  days, so there is nothing to compare them with; not checked (no use since October).

Share of Codex value that shows its speeds:

| Period | Before | After |
|---|---|---|
| Today | 0% | 99% |
| Yesterday | 99% | 100% |
| 7 days | 100% | 100% |
| 30 days | 98% | 99% |
| This month | 98% | 99% |
| Last month | 0% | 100% |
| 90 days | 79% | 99% |

The rest is work by models outside the counter.

## Live state

- **Collector:** running from the working tree since the evening of 23 December. The first run took three minutes to
  rebuild; runs are back to normal since.
- **Store:** one point per closed day, plus 20,404 points for the hours within past days, sent once by hand
  (`private/codex-speed-20261223/tools/fill.py`), so that a part of a past day shows its speeds too.
- **Page:** only `estate.json` was sent. The other two pages were left as they are.
- **Backup** of the collector's state from before: `private/codex-speed-20261223/`.
- **Committed and pushed** to `main` on 24 December at the owner's go, in a commit of its own. The 448 tests above
  include three for Glimmer on the Inference page, which went in with the commit after it.

## Known limits

- **17 November 2026 stays "n/a"** for GPT-6 Astra, GPT-6.1 Sol and GPT-6.2 Astra: sessions deleted before the rebuild
  are missing from it. November as a whole and the last 90 days are within 5% and show their speeds; a hand-picked week
  or month around that day may not. GPT-6.2 Sol on 8 December (2 million tokens) is the only other day more than 5% apart.
- **Hand-picked hours in the past** can read "n/a": the `usage` counter moved at the time of a collector run, the filled-in
  speeds at the time of each request. In 30 random periods of six hours, 38 of 43 models showed their speeds, in 30 of a
  day 56 of 60.
- **"Today" can read "n/a" for one refresh.** The two counters that the 5% rule compares carry timestamps about three
  seconds apart, so every ten minutes there are a few seconds in which the store shows the new reading of only one.
  Seen once, early in a day, when a single run was 7% of the day's tokens; gone seconds later. The old counter had the
  same gap. One timestamp per collector run would close it.
- **No speed known:** 15% of September's tokens, 4% of October's, none since. They are valued at Standard.
- **Models outside the counter** (GPT-6 Luna, GPT-5.6, automatic reviews) never have speeds: under 1% of Codex value in
  November and December, a third of it in September.
- **Deleting a session that was used today** moves its tokens from today to yesterday; totals stay right. The `usage`
  lane has always done the same (`apply_monotonic` lifts yesterday's point, which is sent again until the day closes).
- **A push that was stored but reported as failed** can show a request at two speeds until later days make up for it.
  This also needs Codex's log to have rotated before the next good run.
- **A GPT-6.3 Astra request that takes more than two nights** counts for the day it began, which is closed by then, so it
  is lost. The longest so far waited 19.6 hours.

## Rollback

The new lane keeps its notes where the old one looks for them, and the old one would misread them. So put both back:

1. `git checkout c9196f8 -- workstation/aiobs_collector`, then remove `codex_sessions.py` and `day_ledger.py` there.
2. In `collector-state.json`, put `lane:codex-speed:data` back from the copy in `private/codex-speed-20261223/`, between
   two runs. Leave everything else in the file as it is.
3. `git checkout c9196f8 -- hub/grafana/dashboards/estate.json` and send that one file to the hub. Since 24 December this
   also takes Glimmer off the page. `git revert ca2820f` does steps 1 and 3 and keeps it; only `AGENTS.md` and this file
   conflict.

The `_v2` series can stay in the store; nothing else reads them.

## Open decision

The **closed days of the `usage` lane keep their dollars**, priced without the speeds that the log missed: about 11% too
low for Codex from September to 22 December 2026, most of it in November and December. Open days are right from now on.
Correcting the past means a rebuild under a new metric version (see the README), which only the owner can order.
