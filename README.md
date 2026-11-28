# AI Estate Observability

One Grafana dashboard showing live and historical power draw (watts, utilization, VRAM, temperature) of your GPU box, local token flow (tokens/sec, latency) across LLM server lanes, and cloud token flow (daily spend and token counts) across all coding agents — Claude Code, Codex CLI, Cursor, Factory Droid, Hermes Agent, and OpenRouter — in one unified view.

## Architecture

```
                 ┌──────────────────────────── always-on Docker host (hub) ──────────────────┐
                 │  Tailscale (new)                                                          │
                 │  /opt/observability: docker compose                                       │
                 │    victoriametrics :8428  ◄── remote_write / import (tailnet only)        │
                 │    grafana        :3000  ◄── browser over tailnet                         │
                 └───────────▲──────────────────────────────▲───────────────────────────────┘
                             │ tailnet                      │ tailnet
        ┌────────────────────┴─────────────┐   ┌────────────┴──────────────────────────┐
        │ Windows box / WSL2 (spoke, push) │   │ Mac workstation (spoke, push)         │
        │  nvidia_gpu_exporter :9835       │   │  collector.py (launchd, every 10 min) │
        │  vmagent scrapes:                │   │   lane: tokscale graph                │
        │   localhost:8002/metrics (LLM)   │   │    (claude/codex/cursor/droid/hermes) │
        │   localhost:9835/metrics (GPU)   │   │   lane: OpenRouter activity API       │
        │  → remote_write to VPS :8428     │   │  → POST /api/v1/import/prometheus     │
        └──────────────────────────────────┘   └───────────────────────────────────────┘
```

All three machines — hub, GPU box, workstation — join the **same tailnet**. Nothing in this stack listens on a public interface: the hub's services bind only to its tailnet IP, and both spokes only ever push outward.

## Prerequisites

- **A Docker host** you can `ssh` into with passwordless sudo (the "hub" — a small VPS is plenty; the stack budgets under ~600 MB RAM and ~1-2 GB/yr of disk for a personal-scale estate).
- **A [Tailscale](https://tailscale.com) account** (the free tier covers this). You'll install and authenticate Tailscale on all three machines below.
- **An NVIDIA GPU box** (Linux, or Windows with WSL2) running an inference server that exposes Prometheus metrics on loopback — SGLang (metrics on by default) or llama.cpp's `llama-server` started with `--metrics`. Reachable via `ssh` from wherever you run the deploy scripts.
- **A workstation** (macOS or Linux) running one or more supported coding agents (Claude Code, Codex CLI, Cursor, Factory Droid, Hermes Agent) with `python3` (3.9+) and Node.js/npm (`npx` used once to install the pinned [`tokscale`](https://github.com/junhoyeo/tokscale) CLI; no specific Node version is pinned, only the `tokscale` package version itself).
- `ssh` config aliases (in `~/.ssh/config`) for the hub and the GPU box, so `ssh $AIOBS_HUB_SSH_HOST` / `ssh $AIOBS_BOX_SSH_HOST` just work from your operator machine.
- **(Optional)** an [OpenRouter](https://openrouter.ai) account, if you want direct OpenRouter spend tracked as its own lane — see Step 4 below.

## Quickstart

Every site-specific value (hosts, IPs, key paths, which lanes to run) lives in one untracked file, `config/estate.env`, instantiated from the committed `config/estate.example.env`. Nothing site-specific is ever committed.

```bash
git clone <this-repo> && cd ai-estate-obs
cp config/estate.example.env config/estate.env
```

Open `config/estate.env` in an editor and work through the steps below in order — each step fills in the vars that step needs. The full var-by-var reference is in [Configuration reference](#configuration-reference).

### 1. Hub

1. Install Tailscale on the hub and bring it up (`tailscale up`, authenticate in the browser link it prints). Get its tailnet IPv4 with `tailscale ip -4` and put it in `AIOBS_HUB_TAILNET_IP`.
2. Fill in `AIOBS_HUB_SSH_HOST` (your `ssh` alias for the hub) and, if you want non-default ports/retention/versions, the rest of the hub block.
3. Create the Grafana admin secret **on the hub** — the deploy script asserts this file exists and is non-empty, then locks its permissions down; it does not generate the password for you:
   ```bash
   ssh "$AIOBS_HUB_SSH_HOST" 'sudo mkdir -p /opt/keys && \
     openssl rand -base64 24 | sudo tee /opt/keys/grafana-admin-password >/dev/null'
   ```
   (Adjust the path if you changed `AIOBS_GRAFANA_ADMIN_PASSWORD_FILE` from its default.)
4. Deploy:
   ```bash
   bash scripts/deploy-hub.sh
   ```
   This rsyncs `hub/` to `/opt/observability` on the hub, copies `config/estate.env` there as `.env`, verifies + tightens the admin-password file's permissions, and runs `docker compose up -d`.
5. Confirm: `http://<hub-tailnet-ip>:3000` over the tailnet should show a Grafana login page. Log in as `admin` / the password you generated in step 3.

### 2. GPU box

1. Install Tailscale on the GPU box (inside the WSL2 distro, if that's your setup) and join the same tailnet.
2. Fill in `AIOBS_BOX_SSH_HOST`, `AIOBS_BOX_HOST_LABEL` (the `host` label stamped on every metric from this box), `AIOBS_LLM_METRICS_TARGET` (your inference server's loopback `host:port`, e.g. `127.0.0.1:8002`), and `AIOBS_GPU_EXPORTER_PORT`. Set `AIOBS_BOX_WSL_DISTRO` to your WSL distro name, or leave it empty for a plain Linux box (no `wsl.exe` wrapper is used).
3. Make sure your inference server actually exposes `/metrics`: SGLang does by default; for llama.cpp, add `--metrics` to the `llama-server` invocation.
4. Deploy:
   ```bash
   bash gpu-box/deploy-gpu-box.sh
   ```
   This renders two systemd units (`nvidia_gpu_exporter`, `vmagent`) and a scrape config locally from the `.tmpl` files, then ships the *rendered, concrete* files to the box over `ssh` (base64-piped through `wsl.exe` when `AIOBS_BOX_WSL_DISTRO` is set, plain `ssh` otherwise) and installs them. `nvidia_gpu_exporter` binds loopback-only; `vmagent` scrapes both exporters every 15s and remote-writes to the hub, buffering to disk if the tailnet is briefly down.
5. Confirm: within a minute or two, `nvidia_smi_power_draw_watts` and your server's own metric names should be queryable at `http://<hub-tailnet-ip>:8428/api/v1/query?query=up` over the tailnet.

### 3. Workstation collector

1. Install Tailscale on the workstation too (or otherwise ensure it can reach the hub's tailnet IP).
2. Fill in `AIOBS_LANES` (comma list — `tokscale`, `openrouter`, and optionally `codex-speed`; an unknown lane name is a hard config error), `AIOBS_TOKSCALE_VERSION` (check `npm view tokscale version` for current), and `AIOBS_STATE_DIR`. Enable `codex-speed` on the Codex workstation to populate Astra speed/allowance panels; it reads local metadata under `AIOBS_CODEX_HOME` (default `~/.codex`).
3. **(Optional) OpenRouter lane:** create a *Management API Key* (not a regular completion key — OpenRouter treats these as separate credential classes) at [openrouter.ai/settings/management-keys](https://openrouter.ai/settings/management-keys). Put it in a plain `KEY=VALUE` file (same format as `estate.env` itself) at the path named by `AIOBS_OPENROUTER_ENV_FILE`, under the var name in `AIOBS_OPENROUTER_KEY_NAME` (default `OPENROUTER_MANAGEMENT_KEY`) — e.g. a line reading `OPENROUTER_MANAGEMENT_KEY=sk-or-...` in `~/.config/aiobs/openrouter.env` (any path/file works — that's just an example location; point `AIOBS_OPENROUTER_ENV_FILE` at wherever you keep it). This key is read at runtime and **never copied into this repo**. Skipping this is fine: the lane simply stays fail-closed (`aiobs_lane_up{lane="openrouter"}` reads `0`) until you add it — see [Troubleshooting](#troubleshooting). Once keyed, the lane keeps its own running per-model totals in `AIOBS_STATE_DIR` across runs, so historical totals stay correct even after a day's usage ages out of OpenRouter's own ~30-day activity window — it is not a from-scratch recompute of whatever that window currently shows.
4. Install the configured pin once with `npx -y tokscale@<version> --version` under the same user/cache that runs the collector, then install the collector as a scheduled job:
   - **macOS:**
     ```bash
     bash workstation/install-collector.sh
     ```
     Installs a launchd user agent (`com.aiobs.collector`) that runs once immediately, then every 600s, logging to `~/Library/Logs/aiobs/collector.log`.
   - **Linux:** no installer script ships for this yet — use cron or a systemd user timer calling the same entry point on the same ~600s cadence. Both examples below resolve `python3` the same way `workstation/install-collector.sh` does (`command -v python3`) rather than hardcoding a path like `/usr/bin/python3` — on many distros (and on macOS's own stock `/usr/bin/python3`) that path is a much older interpreter than whatever `python3` actually resolves to on `PATH`, and this project needs 3.9+. Cron (creates the log directory on every run, harmless once it already exists):
     ```cron
     */10 * * * * mkdir -p "$HOME/.local/state/aiobs" && cd /path/to/ai-estate-obs/workstation && $(command -v python3) -m aiobs_collector --config /path/to/ai-estate-obs/config/estate.env >> "$HOME/.local/state/aiobs/collector.log" 2>&1
     ```
     or a systemd user timer (`~/.config/systemd/user/aiobs-collector.{service,timer}`) — a unit file isn't a shell, so `ExecStart` can't use `$(command -v python3)` directly; run `command -v python3` once yourself and paste the absolute path it prints:
     ```ini
     [Service]
     Type=oneshot
     WorkingDirectory=/path/to/ai-estate-obs/workstation
     ExecStart=<output of `command -v python3`> -m aiobs_collector --config /path/to/ai-estate-obs/config/estate.env
     ```
     ```ini
     [Timer]
     OnBootSec=1min
     OnUnitActiveSec=600
     Persistent=true
     [Install]
     WantedBy=timers.target
     ```
     then `systemctl --user enable --now aiobs-collector.timer`.
5. Seed history once (tokscale re-walks its full local transcript history, so this can take a while on a large history — it's a one-time cost):
   ```bash
   cd workstation && python3 -m aiobs_collector --config ../config/estate.env --backfill
   ```
   Every subsequent run (the launchd/cron/timer cadence) only pushes what's new, via a small per-lane high-water-mark kept in `AIOBS_STATE_DIR`. Run the same `--backfill` command again (once) any time you bump `AIOBS_TOKSCALE_VERSION` in `config/estate.env` — a newer `tokscale` release can compute historical values slightly differently, so re-running `--backfill` re-derives the whole history under the one now-pinned version instead of leaving old dates frozen at an older version's numbers.

Each non-dry-run cycle also atomically writes `collector-receipt.json` beside
the push state in `AIOBS_STATE_DIR`. The receipt is the machine-readable
freshness hand-off: top-level `state` is one of `HEALTHY`, `STALE`, `BLOCKED`,
`PAUSED`, `RETIRED`, or `UNKNOWN`, with UTC `observed_at` and
`last_success_at` timestamps. `data.state` describes lane freshness while
`transport.state` describes the VictoriaMetrics push, so a healthy transport
does not hide a failed lane and a blocked push does not look like fresh hub
data. `data.last_success_at` advances only when every enabled lane completes;
it describes the collector's observation of its inputs, not freshness or
health of the underlying services or events. Missing or malformed receipts
read as `UNKNOWN`; a healthy receipt older than the consumer's allowed age is
assessed as `STALE`. Set the optional `AIOBS_COLLECTOR_STATE=PAUSED` or
`RETIRED` marker when an operator has intentionally stopped the collector. A
stop marker skips lane collection and network transport, writes a local
receipt with `transport.state=UNKNOWN`, and preserves the prior success time.
The receipt contains lane outcomes and bounded error evidence (reason and
exception class only); it never contains credentials or endpoint keys.

### 4. Look at it

`http://<hub-tailnet-ip>:3000/d/aiobs-estate` over the tailnet — the **AI Estate** dashboard. It opens on **this month**; the **This month**, **Last month** and **Last 30 days** buttons at the top (or the time picker) choose the period, and every total follows it. Top to bottom:

- **Header cards** — API value for the period (what the usage would cost at official API list prices, plus real OpenRouter spend), tokens for the period, today's API value, real OpenRouter spend for the period, your **Codex weekly limit** (OpenAI's own figure from your latest Codex request, with the time until it resets), your purchased **Codex credits** left, and a pipeline check (✓ All up / ✕ n down). Today, the Codex cards and the pipeline always show the present.
- **Where the value went** — API value per local day, totals by provider, and separate model/speed breakdowns for Codex, Claude Code and Droid. Each speed breakdown adds up to the corresponding Models totals. Missing speed history is labelled no tag. Fast/Ultrafast are API list-price values, not subscription charges or Factory credit multipliers.
- **Models** — every model used in the period, ranked by API value: tokens, output (reasoning included), share, blended $ per 1M tokens, and a Pricing column (*list price*, *estimate* for models with no official rate, *real spend* for OpenRouter). Below it, API value per day for the 10 biggest models, each a shade of its provider's colour.
- **Tokens** — tokens per day by provider and the period's split by kind (cache reads usually dominate).
- **Codex** — the Astra speed mix for the period (Standard / Fast / Ultrafast; speed is recorded from 26 Sep 2026) and the weekly limit and credit balance over time.
- **Local GPU & inference** (folded) — the serving engine and model, queue and cache state, GPU power, utilization, vitals, throughput and latency. Open the row, or use GPU Detail / Inference Detail.
- **Pipeline & Hermes** (folded) — the estate timeline, the collector lanes table and the Hermes client view.

Two dropdowns — **Provider** and **Model** — filter every cloud panel, the header value and token cards included (All = unfiltered). They list whatever was used in the last 400 days, via `query_result()` with a fixed lookback rather than `label_values()`, which Grafana scopes to the visible range. The per-model daily panel keeps the 10 largest series via MetricsQL `topk_max()` (VictoriaMetrics-specific): Prometheus `topk()` re-ranks at every step, which makes stacked daily bars flicker. `estate.json` is generated by `scripts/build_estate_dashboard.py` (`--check` reports a stale file); see "What the dollars mean" under Troubleshooting.

**GPU Detail** (`/d/aiobs-gpu`, linked from the estate header) covers one GPU in depth:
- power against its limit (average and peak per step), temperature against the thermal slowdown point, and daily energy
- SM and memory-bus utilization, VRAM split into used / reserved / free, and clocks against their maxima
- timelines of what limited the clocks and of the P-state, plus total time throttled
- device identity, a link-and-limits table (power, VRAM, clocks and the PCIe link against their maxima), and exporter health

The headline cards always cover the last few hours, whatever the dashboard's time range, and show `offline` when the box stops reporting. Throttle time comes from the 15-second throttle flags, because the driver's cumulative throttle counters can freeze. Memory bandwidth is memory-controller busy time scaled by the memory clock: raw `utilization.memory` climbs as an idle card downclocks. Energy sums 5-minute `integrate()` windows, so an outage isn't filled with the last reading.

Pick the box (by its `host` label) and the GPU at the top. It targets `nvidia_gpu_exporter`'s nvidia-smi build, the one `deploy-gpu-box.sh` installs. The NVML-only process / ECC / XID / MIG / PCIe-throughput metrics aren't produced by that build, so they aren't charted.

**Inference Detail** (`/d/aiobs-inference`) covers the local inference server, whichever engine is running (vLLM, SGLang or llama.cpp). Each signal is one query across all three engines' metric names, so switching engines doesn't blank the panels:
- headline cards for the engine and model now serving, generation speed, running and queued requests, KV-cache use, TTFT p95 over the last hour, and requests today
- throughput (generation and prefill), concurrency, and latency percentiles (time to first token, inter-token, end-to-end, queue)
- KV-cache and prefix-cache hit rate, plus request shape: prompt and completion tokens per request
- request outcomes (completed, hit max tokens, aborted, error), which engine was serving when, and the engine's limits (KV capacity, full-context slots, context window, preemptions, speculative-decoding acceptance)

Metrics an engine doesn't export show as `–`. llama.cpp has no latency histograms, request counters or model label.

## Configuration reference

Every variable lives in `config/estate.env` (copy of `config/estate.example.env` with real values). None of it is ever committed.

| Variable | Used by | Meaning |
|---|---|---|
| `AIOBS_HUB_SSH_HOST` | `deploy-hub.sh` | `ssh` alias/host for the hub |
| `AIOBS_HUB_TAILNET_IP` | hub, gpu-box, workstation | Hub's tailnet IPv4 (`tailscale ip -4` on the hub) — everything pushes/queries here |
| `AIOBS_VM_PORT` | hub, gpu-box, workstation | VictoriaMetrics port (default `8428`) |
| `AIOBS_GRAFANA_PORT` | hub | Grafana port (default `3000`) |
| `AIOBS_VM_RETENTION_MONTHS` | hub | VictoriaMetrics data retention |
| `AIOBS_VM_VERSION` | hub, gpu-box | Pinned VictoriaMetrics release (hub's Docker image tag; gpu-box's `vmagent` binary reuses the same tag) |
| `AIOBS_GRAFANA_VERSION` | hub | Pinned Grafana OSS Docker image tag |
| `AIOBS_GRAFANA_ADMIN_PASSWORD_FILE` | hub | Path **on the hub** to the admin-password secret. The operator creates this file's *content* (see Quickstart Step 1.3); `deploy-hub.sh` only asserts it's non-empty and tightens it to mode `640` (group-readable, since the non-root Grafana container reads it via `GF_SECURITY_ADMIN_PASSWORD__FILE`) |
| `AIOBS_BOX_SSH_HOST` | `deploy-gpu-box.sh` | `ssh` alias/host for the GPU box |
| `AIOBS_BOX_WSL_DISTRO` | `deploy-gpu-box.sh` | WSL2 distro name if the box is Windows; **empty** for a plain Linux box (skips the `wsl.exe` wrapper entirely) |
| `AIOBS_BOX_HOST_LABEL` | gpu-box | `host` label value stamped on every metric from this box |
| `AIOBS_LLM_METRICS_TARGET` | gpu-box | Loopback `host:port` of the inference server's `/metrics` on the box (e.g. `127.0.0.1:8002`) |
| `AIOBS_GPU_EXPORTER_PORT` | gpu-box | `nvidia_gpu_exporter`'s loopback listen port |
| `AIOBS_LANES` | workstation | Comma list of collector lanes: `tokscale`, `openrouter`, `codex-speed`, `usage`, `codex-limits`, `client-speed`, `grok-plan` (the Grok Bot plan's weekly usage figure from the Grok Bot desktop app; optional `AIOBS_GROK_APP_DIR` / `AIOBS_GROK_LIVE_FILE` override where it is read from). An unrecognized name is a hard config error (exit 2), before any network call. The estate dashboard's dollars come from `usage`; its Codex limit cards from `codex-limits` |
| `AIOBS_CODEX_HOME` | workstation | Codex metadata root for the `codex-speed`, `usage` and `codex-limits` lanes; defaults to `~/.codex`. Uses `logs_2.sqlite`, `sessions/` and `archived_sessions/` |
| `AIOBS_CLAUDE_PROJECTS` | workstation | Claude Code transcript roots for the `usage` lane (cache-write TTL split, fast mode); defaults to `~/.claude/projects`. Comma list: add `<dir>/projects` for every other `CLAUDE_CONFIG_DIR` you run Claude Code under (a second account), or its usage is never counted. Each listed root must exist. Only usage metadata is read |
| `AIOBS_COLLECTOR_STATE` | workstation | Optional operator marker, `PAUSED` or `RETIRED`; it is included in the runtime receipt and does not contain credentials |
| `AIOBS_TOKSCALE_VERSION` | workstation | Pinned installed native `tokscale` package version. Install once with `npx -y tokscale@<version> --version`; scheduled runs use the matching npm-cache binary offline |
| `AIOBS_OPENROUTER_ENV_FILE` | workstation | Path to a file containing the OpenRouter *Management* API key. Read at runtime, never copied into this repo |
| `AIOBS_OPENROUTER_KEY_NAME` | workstation | The var name inside that file holding the key (default `OPENROUTER_MANAGEMENT_KEY`) |
| `AIOBS_STATE_DIR` | workstation | Where the collector keeps its small JSON push-state file and atomic `collector-receipt.json` freshness/transport hand-off (mode `0700`) |

## Privacy

This system exports token counts, timestamps, model names, speed/auth classes, and cost/usage estimates — **never prompt or response content**. The original data metrics (`aiobs_tokens_total`, `aiobs_cost_usd_total`) retain their `provider`/`model`/`kind`/`origin` labels. The optional Codex speed lane adds `aiobs_codex_speed_tokens_total` (`kind`, `speed`, `billing`) and `aiobs_codex_allowance_estimate_total` / `aiobs_codex_purchased_credits_estimate_total` (`speed`, `billing`), with the usual provider/model/origin labels. It joins diagnostic feedback metadata to rollout turn timestamps, deduplicates cumulative token notifications and inherited fork history, and counts cached input/output reasoning once. Only metadata records are decoded. Recently unclassified events wait two minutes for diagnostics; emitted event classifications are then preserved locally so late metadata cannot move the same tokens between cumulative series. Previously unknown history remains unknown. Metadata caches retain 400 days, and state is published atomically in a private file so a failed serialization cannot discard offsets. Thread/turn IDs are kept locally in collector state to preserve known modes when diagnostics rotate; they are never metric labels or sent to the hub. Missing metadata remains unknown. The optional lane's metadata cache is saved only after a successful push, and its sparse counters use the existing monotonic and dashboard subtraction rules. The `usage` lane adds `aiobs_usage_tokens_total` (`kind`) and `aiobs_list_value_usd_total` / `aiobs_list_value_fallback_usd_total` with the same provider/model/origin labels; it reads Claude Code transcripts for usage blocks only (ids, timestamps, models, token counts), never message content. The `codex-limits` lane adds `aiobs_codex_limit_used_ratio` / `aiobs_codex_limit_resets_at_seconds` (`window`), `aiobs_codex_credits_balance` and `aiobs_codex_limit_observed_at_seconds`, read from the `rate_limits` block of Codex token-count events; its newest event is kept in local collector state.

## Troubleshooting

- **`AIOBS_HUB_TAILNET_IP unset` from `deploy-hub.sh`.** Run the Tailscale setup on the hub first (Quickstart Step 1.1) and copy its real tailnet IP into `config/estate.env` — the deploy script refuses to proceed with the placeholder.
- **Grafana falls back to `admin`/`admin`.** The admin-password secret file on the hub is missing, empty, or not group-readable by the Grafana container's user. Re-run the Step 1.3 recipe and re-deploy; `deploy-hub.sh` asserts the file is non-empty and chmods it to `640` on every run.
- **WSL2 box: `nvidia-smi` not found / exporter won't start.** WSL2 keeps `nvidia-smi` under `/usr/lib/wsl/lib`, which is on an interactive login `PATH` but **not** on systemd's or `sudo`'s default `PATH` — `deploy-gpu-box.sh`'s installer detects this and symlinks it onto `/usr/local/bin` automatically (a harmless no-op on a plain Linux box where `nvidia-smi` is already reachable). If the exporter still won't start, confirm `nvidia-smi` genuinely works inside the WSL distro first (`wsl -d <distro> -e nvidia-smi`).
- **WSL2 box: nothing seems to deploy / systemd unit calls fail oddly.** Some WSL2 configurations ship with systemd disabled by default (`systemd=true` needs to be set under `[boot]` in `/etc/wsl.conf`, followed by `wsl --shutdown` and a restart of the distro). `deploy-gpu-box.sh` installs and enables two systemd units — if `systemctl` isn't available inside the distro, this is almost always why.
- **`aiobs_lane_up{lane="openrouter"} == 0`.** Expected until you provision an OpenRouter *Management* API Key (Quickstart Step 3.3) — this is a fail-closed design, not a bug. Regular OpenRouter completion keys are a different credential class and will not work here; OpenRouter's own API rejects them for this endpoint with 401/403.
- **`aiobs_lane_up{lane="tokscale"} == 0`.** Check the collector's log (`~/Library/Logs/aiobs/collector.log` on macOS, or your cron/systemd redirect target on Linux) for the actual exception — common causes are a missing installed pin or disk contention. Install the configured pin once with `npx -y tokscale@<version> --version`. Collection resolves its matching native package under `~/.npm/_npx` (or the process environment's `npm_config_cache`) without npm, Node wrappers, or registry access. A graph timeout kills its entire process group after 300 seconds; cleanup waits at most another 5 seconds. Kernel I/O waits may delay actual process exit. If the cache is cleared, reinstall the pin; the collector fails explicitly rather than downloading it.
- **A lane's `aiobs_lane_last_success_timestamp` series is entirely absent, not zero.** By design — that metric is only ever emitted once a lane has *actually* succeeded at least once. "Absent" and "zero" are deliberately different signals here: absent means "never succeeded," a real zero would mean "succeeded exactly at the Unix epoch."
- **The pushed counters never go down, even though the sources do.** tokscale rebuilds its totals from whatever transcript/session files exist at run time, and that set shrinks: Claude Code's `cleanupPeriodDays` (default 30) purges old transcripts, Codex sessions disappear, a transient parse can over- then under-count. A shrink would push a cumulative value *below* what is already stored, and every `max_over_time(...) - max_over_time(... offset D)` panel would then hold the old peak on its baseline side and under-count new usage until the loss was regained (verified live 2026-09-19: one model's month read 36.6M tokens against 539.1M real). `workstation/aiobs_collector/monotonic.py` keeps, per series, the latest raw value and an `offset` that absorbs every drop, and pushes `raw + offset` — growth after a shrink counts one-to-one. State key `monotonic`. If you adopt this on a store that already holds shrunken series, run once `python3 -m aiobs_collector --config ../config/estate.env --seed-offsets-from-vm` (add `--dry-run` to only report): it banks each series' stored peak so the counter resumes from where the dashboard's baselines already are. It cannot rewrite the past — history that was already under-attributed stays as recorded.
- **What the dollars mean (the `usage` lane).** The estate dashboard values usage at the vendors' official API list prices: what the same tokens would cost on the API, including the speed tier (Codex Fast 2×, Ultrafast 6×, or 3× for GPT-6.2 Astra and Sol until 1 March 2027; Claude fast mode 2×) and the cache TTL (Claude 1-hour writes cost 2× input, 5-minute writes 1.25×). For subscription clients that is value used, not money charged; OpenRouter stays real spend from its own billing. Prices live in `workstation/aiobs_collector/prices.py`, copied from the vendor pages with the fetch date. A model missing from the table is valued at tokscale's own estimate and also counted in `aiobs_list_value_fallback_usd_total`, so the dashboard can mark it. Never edit an entry to correct the past: add a new entry with a later `since` for a future price change. Every day at least two days old is frozen in the lane's ledger (collector state `lane:usage:data`), so repricing, transcript clean-up, archived Codex sessions or diagnostic-log rotation cannot move it again. Because a frozen day never heals, a missing transcript or Codex log folder, or a day where the transcripts hold under half of the Claude Code tokens tokscale sees, fails the run (lane down, nothing frozen) instead of freezing that day. Until then yesterday is re-pushed on every run, so a late correction lands on yesterday's own bar. Correcting frozen history is a deliberate rebuild under a new metric version, never an in-place re-push (VictoriaMetrics keeps the higher of two values at one timestamp). The old `aiobs_cost_usd_total` from the `tokscale` lane keeps running, unchanged, for comparison; it reprices all history from third-party price lists on every run, which is why it stopped being the dashboard's source (2026-10-05: Opus 5.5 and Fable 5.1 recorded 20% high for Sep 19 – Oct 1; Codex Astra at half the standard rate with no speed premium).
- **Extending the dashboards: don't reach for `increase()` on `aiobs_tokens_total` / `aiobs_cost_usd_total`.** These are cumulative counters pushed at roughly one point per calendar day (plus a live point for "today"). That shape — long, roughly day-spaced gaps between samples as the norm rather than the exception — sits squarely in the case VictoriaMetrics' `increase()` counter-reset/staleness heuristic is not tuned for: verified live against this project's own real data, `increase(aiobs_tokens_total{...}[1d])` returned wildly different (both over- and under-counting, by as much as ~27x) results depending on window size and the exact instant it was evaluated at, with no window size found that was reliably correct. Every panel on this dashboard that reads these two metrics instead uses a direct two-point subtraction — `max_over_time(metric[W]) - (max_over_time(metric[W] offset D) or (max_over_time(metric[W])*0))` — verified byte-exact against a raw `/api/v1/export` ground-truth cross-check. Two details matter if you copy this pattern: (1) use `X or (X*0)` as the zero-fallback, **not** `X or vector(0)` — the latter has no labels, so on a grouped/multi-series query it silently *drops* (rather than zero-fills) any series that lacks an exact label match on the offset side; caught live on a per-model breakdown that came back missing 6 of 7 models before the fix. (2) **Where `@` sits matters.** In VictoriaMetrics `max_over_time(m[400d] @ t)` (the `@` inside the window) is exact, while `max_over_time(m[400d]) @ t` (outside the call) is rounded back to an earlier grid point — it dropped the 23:59:59.999 day-end sample and hid a gauge whose only samples were minutes old (verified 2026-10-05). The estate dashboard's period cards, breakdown table and live Codex cards are therefore instant queries with the `@` inside the window. (Older panels used range queries reduced to their last value, because an instant `max_over_time(...) offset <large duration>` mis-evaluated; `offset` is no longer used for estate totals.) (3) **Daily bars look forward, not back.** The collector stamps each finished day at 23:59:59 local, and Grafana's 1d grid puts points at local midnight. The backward form (`offset 1d`) therefore drew each day's usage on the *next* day's midnight, so every bar sat one day late and today never appeared (verified 2026-09-27 against a raw export). The daily panels use `max_over_time(m[400d] offset -1d) - (max_over_time(m[400d]) or (max_over_time(m[400d] offset -1d)*0))`, so the bar at midnight D is D's usage and the last bar is today so far. (4) **Period totals use millisecond-exact anchors.** Estate totals follow the picked range: the counter at its end minus at its start, as instant queries `max_over_time(m[400d] @ (${__to} / 1000)) - (max_over_time(m[400d] @ (${__from} / 1000)) or ...)`. Day-end samples sit at 23:59:59.999 local, so a whole-second anchor (`${__to:date:seconds}`) drops the month's last day (verified 2026-10-05: one model's September read $915.70 instead of $916.65). (Until 2026-10-05 the estate cards were pinned to the current month with `@ ${__from:date:seconds}` and a two-step look-ahead, `offset -2i`, because Grafana floors the last point to its step grid and VictoriaMetrics re-aligns 50+-point queries to UTC step multiples.) (5) **GPU Detail and Inference Detail header panels are zoom-proof** (the estate period cards follow the range on purpose). Grafana applies a panel's `timeFrom` only while the dashboard range is relative; after a drag-zoom it's ignored, and a "this month" card would sum the zoomed window. Each header card therefore runs as a pair:
  - the range query (with its sparkline), gated by `and on()` to the case where the panel range is the one its `timeFrom` asks for;
  - an instant twin, gated by `unless on()`, that pins everything with `@` to `now()`, local midnight or the local month start.

  Local midnight and month start are computed in MetricsQL from `now()` and the browser's UTC offset. The offset is derived from `${__to:date:H}`, `${__to:date:m}` and `${__to:date:s}`, unpadded, because MetricsQL reads a leading zero as octal, so `+0400` parses as 256. Summary tables and status panels are instant queries pinned to `now()` outright. `@` does **not** pin a subquery in VictoriaMetrics, so sparklines can't be decoupled from the panel range; that's why the twins are value-only. Separately, the two `aiobs_lane_*` health metrics are plain gauges with no counter arithmetic at all, but a **bare** instant selector on them can still intermittently return no data at all: Prometheus/VictoriaMetrics apply a short (~5 minute) default staleness lookback to an un-windowed instant query, which is shorter than this collector's 600s push cadence. Wrap them in `last_over_time(metric[20m])` (as the Pipeline card, Estate Timeline and Collector Lanes table do) rather than querying the bare metric name. `workstation/tests/test_dashboards.py` lints the dashboard JSON for these rules: no `increase()` wrapping the counters, forward-looking daily bars, estate period totals anchored with millisecond-exact `@ (${__from} / 1000)` / `@ (${__to} / 1000)` inside the window, live estate cards pinned to `now()` inside the window, zoom-proof header cards on the GPU and inference dashboards, `estate.json` equal to its generator's output, every `$var` a query references is defined, no `kind` filter on value series, one colour per provider, header card names short enough for a laptop screen, and no grid overlap. It runs with the rest of the suite.
- **Which inference engine?** The local panels are engine-agnostic. Each query unions vLLM (`vllm:*`), SGLang (`sglang:*`) and llama.cpp metrics in one `{__name__=~"..."}` selector with `keep_metric_names` (so series from different engines can never collide), and the Serving card and Estate Timeline show which engine is resident. The reference box has run all three: SGLang, llama.cpp's colon-namespaced names (`llamacpp:tokens_predicted_total`, `llamacpp:prompt_tokens_total` from `llama-server --metrics`, confirmed live 2026-09-27) and vLLM. llama.cpp's underscore spelling (`llamacpp_tokens_predicted_total`, `llamacpp_prompt_tokens_total`) is still queried as an unverified fallback for older builds. llama.cpp exposes no latency histogram and no model label, so with it resident the Latency panel is empty and the Serving card reads just `llama.cpp`. If the local rows come up empty, check your server's actual `/metrics` output first; a different naming scheme on your build is the most likely cause.

## License

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

### Client speed coverage (2026-11-08)

The `client-speed` lane reads Claude response speed tags from every configured Claude projects directory and Droid model IDs from the pinned tokscale graph. It freezes closed days separately from the usage ledger. It exports only token/value totals labelled by provider, model and speed. The dashboard weights each model’s existing usage total by this speed split; it does not add the breakdown to estate totals a second time. Droid `-ultrafast` IDs resolve to their base model and verified multiplier. A speed tier without a verified rate retains tokscale’s estimate instead of inheriting Standard pricing. Existing frozen usage days are not repriced.
