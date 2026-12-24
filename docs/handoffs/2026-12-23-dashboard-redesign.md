# Dashboard redesign: 2026-12-23

Owner request (Claude Code chat, 2026-12-23): a new pass over the Grafana dashboard, polished, easy for a person to
read, no overflow in any table, reviewed, then committed and pushed. Added during the work: top speed, and proof that
every Droid model, every Claude Code model, every CLI, and Codex through the ChatGPT app and the Codex CLI are
counted. After the review the owner asked to fix what the reviewers found, then commit and push.

## The pages now

`scripts/build_estate_dashboard.py` generates the AI Estate page. Two equal columns, which a phone stacks.

- First view, 10 panels: the total with its dates, what it was in the period before, and an arrow; the value over
  time; eight figures in four slim cards; then one table each for the clients, Claude Code, Codex and Droid. Those
  last three show every model used, its value, and the Fast and Ultrafast shares of that value (owner rulings of
  2026-10-20 and 2026-11-08). The dollars per model and speed are in "API value by speed", under Models in detail.
- Six folded sections: Models in detail, Tokens, Plans and limits, Local GPU and inference, Data feeds, About these
  numbers. A folded section sends no queries.
- Numbers are whole dollars, "33.6B", "81%", "40 mins". Under a dollar reads "<$1", none reads "–", a model with
  tokens but no published price reads "no price", and a share without a speed on record reads "n/a".
- The bars always add up to the total. A bar is one to three hours for a day, a day for a month and a week from six
  weeks on. The period buttons start at midnight in Dubai. The period before is equally long; under a day it is the
  same hours one day earlier.
- Colours belong to things, not ranks: one per client, one hue per model family with three shades for its versions. A
  hue can come back in a chart about something else, always with a legend.
- GPU and Inference use the same style: everyday names, one-sentence tooltips, cards at the top that always show the
  present, period buttons, and links between the three pages.

## Why nothing is cut off or scrolls sideways

`workstation/tests/test_dashboards.py` checks each of these on all three pages. The numbers were measured in Grafana
13.0.2 on 2026-12-23; measure again after an upgrade.

- Every column has a width or a minimum width, and exactly one column stretches. Grafana gives stretching columns
  equal shares, so a second one pushes a table past its edge. No column is under 50 px, which Grafana would widen.
- The widths fit a 360 px phone (318 px at the top level, 294 px inside a section) and a 1200 px window with the menu
  open (33.1 px for each grid column, less 26). The grid starts at about 855 px; below that everything is one column.
- Every name, header and five-digit amount (six for a client) fits its column. Grafana sets the height of a row by
  adding up single characters, about 2 px more than a long name really takes, so a name that looks as if it fits can
  still make its row 56 px high instead of 36, and then the table scrolls.
- A title has the width of its panel less 98 px. A period written beside it (`timeFrom`) takes over 110 px more, so it
  is hidden and named in the title.
- A table of models has pages and no limit, so a new model adds a row and never a scrollbar.

## What is counted, checked against the raw logs on 23 Dec

- Claude Code (app, CLI, background sessions, both logins): 0 differences over the last 7 closed days.
- Codex: the ChatGPT app, its Work mode and the CLI all write to `~/.codex/sessions`. GPT-6.3 Astra and GPT-6.2 Sol
  exact for 19 to 22 Dec, Auto-review within 0.3%. Short helper threads that Codex never saves, about 1% of its
  tokens, are in no local file and so in no number.
- Droid: all 21 models in its session files are on the page. Droid records one model per session, so a session that
  switched models is booked under one of them.
- OpenRouter 30 model ids, Antigravity 1, Grok CLI 1.
- Not counted: web and phone chats and cloud sessions (no local log), Grok Build (no token counts in its files),
  Hermes (has its own chart, by design). The Cursor agent was used for three test chats and was not checked.

## The Codex speeds

The Codex speed counter counts reopened sessions twice. The `codex-speed` lane rebuilds its totals from
`~/.codex/sessions/**/*.jsonl`. Codex compresses older files to `.jsonl.zst`, so they drop out and `monotonic.py`
banks the loss; when a session is reopened its whole history is added again. GPT-6 Astra read 138.5M tokens this month
against 87.1M real (a jump on 6 Dec). Dollars and token totals come from the `usage` lane and are not affected.

The page therefore takes only shares from this counter, and only for a model whose tokens agree with the `usage` lane
within 5% in the picked period (`codex_speed_split`). Checked on 4,648 model-and-period pairs: 62 shares were more
than a point off, against 1,964 without the rule. Otherwise the shares read "n/a", and the dollars stand in a row
"(n/a)" in "API value by speed". That is most Codex models in periods before December. The fix belongs in the
collector and is not part of this change. (Done later the same day, and there was more to it than reopened sessions:
see `2026-12-23-codex-speed-counter.md`.)

## The review

Two independent reviewers, one for the numbers and the code, one for the look on phone, tablet and desktop sizes. Both
found nothing critical and asked for fixes. Every finding was fixed or is under Limits. The ones worth remembering:

- Bars drawn inside table cells had the wrong length on phones. The tables have no bars now; Clients shows a share.
- The filters lost the pick on a touch screen when several choices were allowed. They take one choice now.
- "7 days" and "30 days" started at the present hour, so the total and the bars disagreed.
- From 50 days on, daily bars ran from 04:00 to 04:00.
- Tables in Grafana's table format show a filter button in every cell, and one tap emptied the whole page.
- 24 of 51 planted mistakes got past the old tests. The tests now catch all 114 planted at the end.

## Speed

Measured from the Mac over the tailnet on one evening, the old page (version 45) against the new one:

- Opening the page sends 16 queries instead of 33 and builds half as many page elements. All the queries together take
  0.8 to 0.9 s without any cache, against 1.1 to 1.3 s.
- Picking a period takes 160 to 440 ms until the last answer, against 210 to 630 ms.
- Opening the page again takes 1.2 to 1.4 s, the same as before. Most of that is Grafana's own start, which a page
  cannot change. The first visit takes 2.9 to 3.6 s, against 3.4 to 4.0 s; nearly all of its 3.9 MB is Grafana itself.
- The GPU and Inference pages are as fast as before: about 2 s for all their queries without a cache.

## Know this before changing a query

- `@ now()` goes inside the window. VictoriaMetrics rounds `f(m[w]) @ now()` back to an earlier grid point, up to five
  minutes old: a 9-second-old GPU sample read as 3 minutes old, and "Running" was blank while an engine worked.
- A query with 50 points or more has its start moved to a UTC multiple of its step. The bars stay under that.
- Grafana starts bars at fixed moments, weekly ones on a Thursday. The first and the last bar are therefore cut at the
  edges of the period. Without that, 90 days of weekly bars added one day from before the period, 2% more than the
  total.
- VictoriaMetrics keeps a series whose values all fell to `> 0`; `default 0` then draws it. Wrap it in `sum by`.
- Grafana has no page setting for date labels, and its own put the month first. Each time chart has a small request
  named `axis`, whose answer names the format; "Config from query results" applies it.
- `noValue` on a bar chart is printed over the dates too, unless the `Time` field has its own empty one.
- GPU page. `integrate()` runs in 5-minute windows, because a whole-day window carries the last reading through an
  outage (0.0366 kWh against 0.0287 real on 10 Sep). Memory traffic is busy time scaled by the memory clock: unscaled,
  an idle card read 51%. Slowed-down time comes from the 15-second flags, because the driver's own counter froze at
  235 s; the umbrella hardware flag is left out, because it also fires when the power state changes. The power state
  is the most common one in each step. The Use chart has a 2-minute step, to stay under VictoriaMetrics' limit of
  100,000 points in a subquery.
- Inference page. vLLM's and SGLang's prompt totals include reused words, llama.cpp's do not, so "read" and "reused"
  each come from their own counter (counting reuse as reading overstated vLLM 5.7 times). SGLang counts aborted
  requests as finished, so "completed" is the one less the other. llama.cpp has no response-time histograms and no
  request counter; its time per word is worked out from two totals. Qwengine does not report waiting requests or how
  full its cache is.

## Limits

- Not tested on a real phone or in real Safari, only in emulated ones (Chromium and WebKit).
- The pager shows even when there is one page.
- On a phone Grafana's own floating side-panel button can cover a value; adding `&kiosk` to the address hides it.
- A period of more than about 252 days gets bars of a year.
- GPT-6.2 Sol and GPT-6.1 Terra stay on an estimate, because their long-context price depends on each request's size.

## State

- Live on the tailnet hub since the evening of 2026-12-23: AI Estate version 46, GPU Detail 6, Inference Detail 5,
  each equal to its file in the repo. Checked live: no console errors, no failed requests, no overflow.
- Committed and pushed to `main` at the owner's go, with this file. The test copies on the hub are deleted.
- All 418 tests pass. Prices, frozen days, the collector and its schedule are as they were.
- Evidence (review notes, pictures, measuring scripts) is in `private/redesign-20261223/`, which git ignores.
- To undo: check out `hub/grafana/dashboards`, `scripts/build_estate_dashboard.py`,
  `workstation/tests/test_dashboards.py` and `workstation/tests/test_reporting_day.py` from `bc837f8`, then run the
  dashboards rsync in `AGENTS.md`.

Next, each a task of its own:

1. The Codex speed counter (see above): read `.jsonl.zst` files too, stop banking a reopened session, and rebuild its
   history under a new metric version. Frozen days stay as they are.
2. The local AI server has sent nothing since 21 Dec 16:29 UTC, though the GPU's memory is 78% full. The likely reason
   is a model that the Qwengine adapter (`gpu-box/qwengine_metrics.py`) does not know; not confirmed.
