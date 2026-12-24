# Inference page without readings since 21 December: the cause, and readings for Glimmer

The cause was found on 2026-12-23, 21:00 to 21:20 UTC. It answers point 2 at the end of
`2026-12-23-dashboard-redesign.md`. The owner then said "Add Glimmer". Readings have arrived since 21:37 UTC that day, and
the page has shown them since 21:43 UTC. On 24 December the owner said "Add it too", for the AI Estate page, which has
shown Glimmer since 00:04 UTC that day. Committed and pushed to `main` on 24 December at the owner's go, with this file.
The Codex speed counter went in just before it, in a commit of its own.

## Cause

At 16:29:16 UTC on 21 December the GPU box was switched from Qwen 4 (engine: Qwengine) to Glimmer 1.5 (engine: Meta's
muse-inference server).

`gpu-box/qwengine_metrics.py` read only Qwengine. For any other engine it passes on that engine's own `/metrics` page.
Glimmer's server has no such page (404), so the adapter answered 503 and the scrape counted as down.

The adapter was not broken. It had run since 19 December without a restart and was the same program as `bc837f8`.
Readings had come back by themselves each time Qwen was loaded.

## Evidence

| Check | Result |
|---|---|
| Process holding the GPU memory | Glimmer's worker, 25.5 of 32.6 GB, card idle |
| Model port | answers as `glimmer_1_5`, owner `executorch`; `/health` 200, `/metrics` 404 |
| Adapter | running, 0 restarts; its retained log, about 8 hours, holds only `scrape failed OSError` |
| What the scrape gets | 503 from the adapter: `up{job="llm"}` 0, no samples |
| Last switch, 21 Dec | last good scrape 16:29:03, Qwengine stopped 16:29:15, Glimmer started 16:29:16, first failed scrape 16:29:18 |
| Switches back to Qwen, 20 Dec | restored 10:58:39, scrape up 10:58:39; restored 17:49:53, scrape up 17:49:59 |
| Scrapes answered per day | 15 to 18 Dec 99.8 to 100%, 19 Dec 97.4%, 20 Dec 45.0%, 21 Dec 7.5%, 22 and 23 Dec 0% |

## Why a change to the adapter alone was not enough

- Glimmer's log said only that a request was answered: no tokens, no times.
- The server builds a line with the figures of each request, but at INFO level, and its launcher left Python's logging at
  WARNING with no handler. The line was never written: 0 lines for 21,044 requests in 46 runs.
- The Inference page knew four engines: vLLM, SGLang, llama.cpp and Qwengine. Sending Glimmer's figures under one of
  those names would have shown the wrong engine.

The level alone does not help, because without a handler still nothing is written. With a handler on that one logger
(`muse_inference._vendor.llm_server.serving_chat`) this comes out, as one line:

    2026-12-24 01:16:53,756 llm_turn_stats session_id=client-id reason=None prompt_tokens=31 reused_prompt_tokens=5
    prefilled_prompt_tokens=26 completion_tokens=3 prefill_ms=198.0 prefill_tok_s=131.3 decode_ms=84.3
    decode_tok_s=35.6 total_ms=282.4 finish=stop

Requests with an image add ` vision_encoder_ms=`. Failed ones write `llm_turn_error session_id=... error=...`. Neither
line holds message text. The session id comes from the client and must never be exported. The same logger writes message
text at DEBUG, so it stays at INFO and no lower.

## What was added

| Part | Change | Live since |
|---|---|---|
| Launcher of the model server, `remote/serve-glimmer15.py` in `local-llm-console` | writes that line to the server log | 23 Dec 21:33 UTC, with one reload of Glimmer (12 s) |
| `gpu-box/qwengine_metrics.py` | recognises Glimmer's server and turns the lines into `muse:*` metrics | 23 Dec 21:36 UTC, service restarted |
| `hub/grafana/dashboards/inference-detail.json` | Muse as the fifth engine, colour `#8a56b0` | 23 Dec 21:43 UTC; as it is now 21:56 UTC, Grafana version 7 |
| `hub/grafana/dashboards/estate.json`, with `feeds_section` of `scripts/build_estate_dashboard.py` | the same for the AI Estate page | 24 Dec 00:04 UTC, Grafana version 48 |

The pages call the engine "Muse", after muse-inference. The model keeps its name, `glimmer_1_5`.

`muse:engine_info` only says that the server is there. The log does not say how many requests are running, so this metric
must stay out of the queries that count running requests: it would read as one request, always.

`workstation/tests/test_dashboards.py` holds one list of engines for both pages (`ENGINES`). It checks that no query
leaves one out, that each is seen wherever a page asks which engine is there, that none is counted as a request, and that
each has one name and one colour everywhere. In "How requests ended" Muse has bars of its own, "completed (Muse)" and so
on. It uses vLLM's words, so in one query the answers of both would add up in one bar.

## The AI Estate page

- Glimmer is in "Now serving", prompt reuse, answers finished, writing and reading speed, the full answer's response
  time, and in Feeds and Feed history (panels 8, 17, 19, 24, 26, 28 and 29).
- "Cache used" read -1 with every engine that does not report it: since the redesign, its display rule was written for the
  name "Cache memory". Panels 25 and 29 now have one rule for all their figures, and a test checks that a rule by name
  fits a name.
- The page has a size limit of 210,000 characters (`test_the_first_view_stays_light`) and was 397 under it. To stay under,
  the six colour and dash rules of "Response time" became three. It looks the same. 266 are left.
- Added to the help texts: "Muse" in the list of engines; "**–:** not reported by this engine."; "Muse does not report the
  first word, and leaves out the time a request waited for its turn."

## What Glimmer's figures leave out

- Not reported at all: the time to the first word, the time per word, running and waiting requests, cache use, and the
  engine's limits.
- The time of an answer leaves out the wait for its turn. Of two requests sent at once, the second client waited 3,870 ms
  and the line says 1,379 ms.
- A request that is refused at once (400) or that the client breaks off leaves no line, so "How requests ended" misses it.
- Tool calls count as completed. A failed request counts as failed, but such a line has only been seen by calling the
  server's own function, never from a live failure.
- "How requests ended" draws one bar per full hour, for every engine. An answer shows up there when its hour is over.
- The readings between 21 December 16:29 and 23 December 21:37 UTC stay empty.

## Checked

- Tests: adapter 13, `workstation` 451, `local-llm-console` 450, all passing. The new ones were seen failing first.
- The old and the new adapter gave the same output, byte for byte, for the 9,481 Qwengine answers in the box's log.
- The 11 changed chart queries give the same result as before from 20 August to 21 December.
- One real request (164 tokens in, 954 out) raised the figures on the hub by exactly that.
- The first four answers on the page, 21:37 and 21:41 UTC on 23 December, are test requests of this work. In Dubai time
  they count for 24 December, so "Done today" started that day at 4.
- Live page at 1920, 1440 and 390 wide, dark and light, with the Model filter: no errors, no overflow.
- AI Estate page: the same widths, in a preview and live, with both sections open: no errors, no overflow, nothing cut
  off. Only the eight panels above differ from version 47. 16 deliberate mistakes in the page were all caught by the tests.

## If the figures go missing again

- "Now serving" says `Muse · glimmer_1_5`, but there are no speeds although it answers: the launcher has lost its change.
  Several other worktrees of `local-llm-console` still hold the old one, and a release from one of them puts it back.
- "Now serving" says "Not reported": ask the model port which model it serves, then look at `up{job="llm"}`.

## Undo

- Both pages: `git checkout ca2820f -- hub/grafana/dashboards scripts/build_estate_dashboard.py
  workstation/tests/test_dashboards.py`, then the dashboards rsync in `AGENTS.md`. That commit holds the pages from right
  before Glimmer, with the Codex speed counter's names, which the AI Estate page needs.
- Adapter: put `/opt/aiobs/qwengine_metrics.py.before-glimmer-20261223T213639Z` back and restart the service.
- Launcher: put `backups/serve-glimmer15.before-answer-log-20261223T213318Z`, in the console's folder on the box, back.
  It takes effect the next time Glimmer is loaded.

`deploy-gpu-box.sh` does not copy the adapter. It is installed by hand.

## Open, for the owner

Older than this work, not fixed: "Prompt reuse" on the AI Estate page reads too high for periods in which llama.cpp ran,
last on 27 September. llama.cpp counts reused prompt tokens apart, and only the Inference page adds them to the total.
September reads 99.4% instead of 89.8%, the last 90 days 72.3% instead of 70.8%. None of the page's period buttons is
affected.

## Trap for the next check

The box's timer runs about 6% fast and gets corrected, so `ps` shows start times hours too early, and a day holds more
than 5,760 scrapes. Take switch times from the server log, and measure coverage as a share of scrapes. The adapter's log
needs admin rights to read; without them it looks empty.
