"""Collector entrypoint: `python3 -m aiobs_collector --config PATH [--backfill] [--dry-run]`.

Loads config + state, builds the enabled lanes named in `AIOBS_LANES`, runs
them through the frozen `run_lanes` harness (Task 8), filters what to push
(`filter_for_push`; `--backfill` sends history too), then either prints the
exposition (`--dry-run`) or POSTs it to VictoriaMetrics via
`push.push_samples` (Task 11).

Between the lanes and the push filter, `monotonic.apply_monotonic` shapes the
two cumulative metrics so a series can never go down across runs even when
its source history shrinks (deleted transcripts); `--seed-offsets-from-vm`
is the one-off repair for series that had already shrunk (see monotonic.py).

State (`AIOBS_STATE_DIR`) is only written after a successful push: a failed
push leaves state untouched, so the next cycle simply retries with the same
baseline. Sending a point again changes nothing as long as its value has not
grown: VictoriaMetrics keeps the higher of two values at one timestamp.

Exit codes: 0 = every enabled lane pushed, OR some lane(s) failed to collect
but the push of whatever data did exist still succeeded (a lane failure is
DATA -- the `aiobs_lane_up{lane=}` sample carries it into the dashboard, it
is not this process's failure). 1 = the push itself failed (network/hub
problem). 2 = a configuration problem (bad --config path, unknown lane name
in AIOBS_LANES, a required cfg key missing) -- caught before any network
call is attempted.
"""

import argparse
import os
import sys
import time
from datetime import datetime

from aiobs_collector.core import (
    load_config,
    load_state,
    render_exposition,
    run_lanes,
    save_state,
)
from aiobs_collector.lane_openrouter import OpenRouterLane
from aiobs_collector.lane_client_speed import ClientSpeedLane, METRICS as CLIENT_SPEED_METRICS
from aiobs_collector.lane_codex_speed import CodexSpeedLane, TOKENS, ALLOWANCE, CREDITS, VALUE as SPEED_VALUE
from aiobs_collector.lane_codex_limits import CodexLimitsLane, LIMIT_METRICS
from aiobs_collector.lane_grok_plan import GrokPlanLane, PLAN_METRICS
from aiobs_collector.lane_tokscale import TokscaleLane, clear_tokscale_graph_cache
from aiobs_collector.lane_usage import USAGE_METRICS, UsageLane
from aiobs_collector.monotonic import (
    CUMULATIVE_METRICS, STATE_KEY as MONOTONIC, apply_monotonic, fetch_peaks, seed_offsets_from_peaks, series_key,
)
from aiobs_collector.push import push_samples
from aiobs_collector.receipt import (
    build_receipt,
    complete_lane_success,
    lane_outcomes,
    write_receipt,
)

# name (as it appears in AIOBS_LANES) -> zero-arg-constructible Lane class.
# Both TokscaleLane and OpenRouterLane take no constructor args -- cfg is
# passed later, to .collect(cfg, state), not to __init__.
_KNOWN_LANES = {"tokscale": TokscaleLane, "openrouter": OpenRouterLane,
                "codex-speed": CodexSpeedLane, "usage": UsageLane,
                "codex-limits": CodexLimitsLane, "client-speed": ClientSpeedLane,
                "grok-plan": GrokPlanLane}

# These two are the run_lanes harness's own self-health samples (Task 8):
# always timestamped `now_ms` on every run, never part of a lane's day-
# granular history, so they are always pushed and never subject to the
# past-day dedupe filter below.
_ALWAYS_PUSH_METRICS = {"aiobs_lane_up", "aiobs_lane_last_success_timestamp"}

# Lanes whose yesterday is recomputed every run until it freezes (see filter_for_push).
_GRACE_LANES = {"usage", "client-speed", "codex-speed-v2"}


class ConfigError(Exception):
    """A user-facing configuration problem. Caught by main(); exits 2."""


def _build_lanes(cfg: dict) -> list:
    """`AIOBS_LANES` (comma list) -> instantiated Lane objects, in order.

    Blank entries (leading/trailing/doubled commas) are ignored. An unknown
    name raises `ConfigError` naming the bad entry and the known set -- per
    contract, this is a hard error, not a skip-and-continue.
    """
    raw = cfg.get("AIOBS_LANES", "") or ""
    names = [part.strip() for part in raw.split(",") if part.strip()]
    lanes = []
    for name in names:
        cls = _KNOWN_LANES.get(name)
        if cls is None:
            known = ", ".join(sorted(_KNOWN_LANES))
            raise ConfigError(f"unknown lane '{name}' in AIOBS_LANES (known lanes: {known})")
        lanes.append(cls())
    return lanes


def _local_midnight_ms(now_ms: int) -> int:
    """Local midnight (00:00:00.000) of the calendar day `now_ms` falls on,
    as epoch ms. Same naive-datetime-is-local-time trick the lanes'
    `_end_of_day_local_ms` helpers use, at the other end of the day.
    """
    dt = datetime.fromtimestamp(now_ms / 1000)
    midnight = datetime(dt.year, dt.month, dt.day)
    return int(midnight.timestamp() * 1000)


def _lane_for_sample(sample) -> "str | None":
    """Attribute a data Sample back to the lane that produced it, for
    per-lane push-dedupe state.

    Codex speed metrics belong to their own lane, independently of tokscale's
    existing Codex series, as do the usage lane's token/value metrics and the
    codex-limits gauges (matched by metric name, before any provider label).
    `openrouter` always labels its own samples
    `provider="openrouter"` -- a lane-specific constant never emitted by
    tokscale's client-name mapping/sanitizer (see lane_tokscale.py's
    `_map_provider`/`_sanitize_provider`: no real coding-assistant client is
    named "openrouter"). Everything else carrying a `provider` label is
    therefore tokscale's. Returns None for samples with no `provider` label
    at all (the harness self-health metrics, or any future metric shape
    this mapping doesn't anticipate) -- callers must treat None as "cannot
    attribute, do not silently drop."
    """
    if sample.metric in {TOKENS, ALLOWANCE, CREDITS, SPEED_VALUE}:
        # Not "codex-speed": the push mark stored under that name belongs to the counters
        # these replaced, and would hold back their whole rebuilt history as already sent.
        return "codex-speed-v2"
    if sample.metric in CLIENT_SPEED_METRICS:
        return "client-speed"
    if sample.metric in USAGE_METRICS:
        return "usage"
    if sample.metric in LIMIT_METRICS:
        return "codex-limits"
    if sample.metric in PLAN_METRICS:
        return "grok-plan"
    provider = sample.labels.get("provider")
    if provider is None:
        return None
    return "openrouter" if provider == "openrouter" else "tokscale"


def _past_day_tallies(samples, today_start_ms):
    """This run's past-day (ts_ms < today_start_ms) lane-data samples,
    tallied per (lane, ts_ms) -> count and per lane -> max ts_ms seen.

    Shared by `filter_for_push` (compares against the *prior* run's stored
    high-water mark) and `compute_push_state` (produces the *next* stored
    high-water mark) so the two can never disagree about what "this run's
    past-day data" means.
    """
    counts: dict[tuple[str, int], int] = {}
    max_ts: dict[str, int] = {}
    for sample in samples:
        if sample.metric in _ALWAYS_PUSH_METRICS or sample.ts_ms >= today_start_ms:
            continue
        lane = _lane_for_sample(sample)
        if lane is None:
            continue
        key = (lane, sample.ts_ms)
        counts[key] = counts.get(key, 0) + 1
        if sample.ts_ms > max_ts.get(lane, -1):
            max_ts[lane] = sample.ts_ms
    return counts, max_ts


def filter_for_push(samples: list, state: dict, now_ms: int, backfill: bool) -> list:
    """Select which of this run's samples to actually push. `state` is the run's
    own, after `apply_monotonic`: the push marks plus each series' offset.

    `--backfill` ignores the marks and sends all history, with one exception: the
    days already sent of a series that carries an offset. The offset is added to
    every sample, so sending them again would lift the past by all that the source
    has forgotten since, and VM keeps the higher value for good.

    Otherwise: today's samples (`ts_ms >= local midnight`) and the harness's
    own lane-health samples always go, matching the contract's "always
    re-push today." A past-day, per-lane data sample is skipped only when
    it is strictly older than that lane's previously-recorded high-water
    mark, or exactly *at* that mark with no more same-timestamp samples this
    run than were seen when the mark was recorded (the "+a count" half of
    the design: catches a boundary day that grew a new row since it was
    last considered fully pushed). A sample this module cannot attribute to
    a lane (no `provider` label, and not one of the always-push metrics) is
    included defensively rather than silently dropped -- keeping the state
    small is a volume optimization, never an excuse to lose data.

    Lanes in `_GRACE_LANES` recompute yesterday until it freezes (the usage
    lane's ledger), so their yesterday is always re-pushed too: a late
    correction then lands on yesterday's own point instead of today's bar.
    VictoriaMetrics keeps the higher of two values at one timestamp, so the
    re-push can only raise yesterday's point.
    """
    if backfill:
        shaped = state.get(MONOTONIC) or {}

        def sent_with_another_offset(sample):
            return (sample.metric in CUMULATIVE_METRICS
                    and sample.ts_ms <= state.get(f"push:{_lane_for_sample(sample)}:max_ts_ms", -1)
                    and (shaped.get(series_key(sample.metric, sample.labels)) or {}).get("offset"))

        return [sample for sample in samples if not sent_with_another_offset(sample)]

    today_start_ms = _local_midnight_ms(now_ms)
    yesterday_start_ms = _local_midnight_ms(today_start_ms - 1)
    counts, _max_ts = _past_day_tallies(samples, today_start_ms)

    selected = []
    for sample in samples:
        if sample.metric in _ALWAYS_PUSH_METRICS or sample.ts_ms >= today_start_ms:
            selected.append(sample)
            continue
        lane = _lane_for_sample(sample)
        if lane is None or (lane in _GRACE_LANES and sample.ts_ms >= yesterday_start_ms):
            selected.append(sample)
            continue
        high_water_ts = state.get(f"push:{lane}:max_ts_ms")
        if high_water_ts is None or sample.ts_ms > high_water_ts:
            selected.append(sample)
        elif sample.ts_ms == high_water_ts:
            high_water_count = state.get(f"push:{lane}:max_ts_count", 0)
            if counts.get((lane, sample.ts_ms), 0) > high_water_count:
                selected.append(sample)
        # else sample.ts_ms < high_water_ts: strictly older than the
        # recorded mark -- already fully pushed in a prior run, skip.
    return selected


def compute_push_state(samples: list, prior_state: dict, now_ms: int) -> dict:
    """The state to persist after a successful push: `prior_state` (which
    already carries run_lanes' own `lane:<name>:last_success_ms` bookkeeping)
    layered with each lane's new high-water mark, computed from THIS run's
    full (unfiltered) sample set -- so a `--backfill` run's success still
    establishes a correct baseline for the next normal-cadence run.

    A lane that contributed zero past-day samples this run (collection
    failed, or it simply has no history yet) gets no key written here --
    its previous high-water mark, if any, is left exactly as `prior_state`
    already has it, in the copy this function returns.
    """
    today_start_ms = _local_midnight_ms(now_ms)
    counts, max_ts = _past_day_tallies(samples, today_start_ms)

    new_state = dict(prior_state)
    for lane, ts in max_ts.items():
        new_state[f"push:{lane}:max_ts_ms"] = ts
        new_state[f"push:{lane}:max_ts_count"] = counts[(lane, ts)]
    return new_state


def compute_openrouter_state(samples: list, prior_state: dict, now_ms: int) -> dict:
    """The state to persist for the OpenRouter lane's own cumulative-window fix.

    `OpenRouterLane.collect(cfg, state)` reads its starting per-(model,kind)
    baseline and its `openrouter:last_date` watermark out of the `state` it is
    handed -- but it cannot make writes to that same dict stick: `run_lanes`
    snapshots `new_state = dict(state)` *before* calling any lane, and every
    lane is handed that same pre-snapshot original `state` object (never the
    evolving `new_state`) -- see `core.run_lanes`'s own docstring and its
    `test_each_lane_receives_the_original_state_not_an_evolving_one` test. A
    lane mutating `state` in place is therefore a dead end: `new_state` (and
    everything `main()` ultimately saves) was already copied before the
    mutation happened. Frozen signatures rule out changing that copy-timing.

    So -- exactly like `compute_push_state` above, the "existing mechanism"
    for exactly this kind of problem -- the new state is derived here, purely
    from the samples a lane actually returned (the one channel that *does*
    escape the Lane/run_lanes boundary), never from anything a lane wrote
    into `state` itself.

    Only a PAST-DAY (`ts_ms` strictly before local midnight of `now_ms`)
    `provider="openrouter"` sample updates `openrouter:cum:<model>:<kind>`
    (token samples; `<kind>` is `input`/`output`) or `openrouter:cum:<model>:cost`
    (cost samples -- cost has no real `kind` label, so `cost` is used as a
    literal, fixed pseudo-kind for this state key's namespace only, never
    written onto a Sample's own labels) and advances `openrouter:last_date`.
    Today's sample (`ts_ms >= today's local midnight`, i.e. the lane's own
    `now_ms` snapshot) is deliberately EXCLUDED every run: it is still
    accruing, so persisting it would mean next run has to somehow "un-count"
    part of a day it already folded in. Leaving today out of the persisted
    baseline sidesteps that entirely -- `normalize_openrouter` re-derives
    "baseline through yesterday (frozen, from state) + today's freshly
    refetched full-day total" on every single run, which is correct with no
    extra bookkeeping (today's date is always `> last_date` by construction,
    since `last_date` can never advance to include a day that has not closed
    yet). Once a day stops being "today", its now-final delta is folded
    permanently into the baseline exactly once, on the first run after it
    closes -- see `lane_openrouter.normalize_openrouter`'s own docstring for
    that half of the mechanism.

    A day with a zero delta for a given (model, kind) never produced a
    Sample in the first place (`normalize_openrouter`'s sparse-emission
    rule) -- harmless here too: it simply never advances that one counter,
    same as if nothing had happened.
    """
    today_start_ms = _local_midnight_ms(now_ms)
    new_state = dict(prior_state)
    last_date = new_state.get("openrouter:last_date")

    for sample in samples:
        if sample.labels.get("provider") != "openrouter" or sample.ts_ms >= today_start_ms:
            continue
        model = sample.labels.get("model")
        if not model:
            continue

        if sample.metric == "aiobs_tokens_total":
            kind = sample.labels.get("kind")
            if not kind:
                continue
            new_state[f"openrouter:cum:{model}:{kind}"] = sample.value
        elif sample.metric == "aiobs_cost_usd_total":
            new_state[f"openrouter:cum:{model}:cost"] = sample.value
        else:
            continue

        date_str = datetime.fromtimestamp(sample.ts_ms / 1000).date().isoformat()
        if last_date is None or date_str > last_date:
            last_date = date_str

    if last_date is not None:
        new_state["openrouter:last_date"] = last_date
    return new_state


def _vm_base_url(cfg: dict) -> str:
    hub_ip = cfg.get("AIOBS_HUB_TAILNET_IP") or ""
    vm_port = cfg.get("AIOBS_VM_PORT") or ""
    if not hub_ip or not vm_port:
        raise ConfigError("AIOBS_HUB_TAILNET_IP and AIOBS_VM_PORT must both be set in config")
    return f"http://{hub_ip}:{vm_port}"


def _requested_collector_state(cfg: dict) -> str | None:
    """Read an optional operator pause/retirement marker from instance config."""
    raw = (cfg.get("AIOBS_COLLECTOR_STATE") or "").strip().upper()
    if not raw:
        return None
    if raw not in {"PAUSED", "RETIRED"}:
        raise ConfigError("AIOBS_COLLECTOR_STATE must be PAUSED or RETIRED when set")
    return raw


def _write_receipt(
    *,
    state_dir: str,
    state: dict,
    cfg: dict,
    lanes: list,
    raw_samples: list,
    collected_count: int,
    pushed_count: int,
    now_ms: int,
    transport_state: str,
    transport_error: BaseException | str | None = None,
    backfill: bool = False,
) -> None:
    enabled = [lane.name for lane in lanes]
    successful, failed = lane_outcomes(raw_samples, enabled)
    receipt = build_receipt(
        observed_ms=now_ms,
        enabled_lanes=enabled,
        successful_lanes=successful,
        failed_lanes=failed,
        collected_count=collected_count,
        pushed_count=pushed_count,
        transport_state=transport_state,
        prior_state=state,
        requested_state=_requested_collector_state(cfg),
        transport_error=transport_error,
        backfill=backfill,
    )
    write_receipt(state_dir, receipt)


def _seed_offsets(args, cfg: dict, state_dir: str, raw_samples: list, new_state: dict) -> int:
    """`--seed-offsets-from-vm`: one-off repair for series that shrank before
    the monotonic shaping existed (see monotonic.py). Reads the peak each
    cumulative series ever reached in VictoriaMetrics and raises that series'
    offset so the next normal run resumes from the peak. Pushes nothing and
    never advances the push high-water marks; `--dry-run` only reports.
    """
    try:
        vm_base_url = _vm_base_url(cfg)
    except ConfigError as exc:
        print(f"aiobs_collector: {exc}", file=sys.stderr)
        return 2
    try:
        peaks = fetch_peaks(vm_base_url)
    except Exception as exc:
        print(f"aiobs_collector: seed failed: {exc}", file=sys.stderr)
        return 1

    seeded_state, seeded = seed_offsets_from_peaks(raw_samples, new_state, peaks)
    tokens = sum(v for k, v in seeded.items() if k.startswith("aiobs_tokens_total{"))
    cost = sum(v for k, v in seeded.items() if k.startswith("aiobs_cost_usd_total{"))
    print(
        f"aiobs_collector: seeded offsets for {len(seeded)} series from {len(peaks)} VM peaks "
        f"(banked {tokens:,.0f} tokens and ${cost:,.2f})"
    )
    for key, offset in sorted(seeded.items(), key=lambda item: -item[1]):
        print(f"  {key} +{offset:,.2f}")
    if args.dry_run:
        return 0
    try:
        save_state(state_dir, seeded_state)
    except Exception as exc:
        print(f"aiobs_collector: failed to save state: {exc}", file=sys.stderr)
        return 1
    return 0


def _parse_args(argv):
    parser = argparse.ArgumentParser(
        prog="aiobs_collector", description="Push AI-estate token/cost samples to VictoriaMetrics."
    )
    parser.add_argument("--config", required=True, help="path to estate.env")
    parser.add_argument(
        "--backfill", action="store_true",
        help="for the first run: push all history, except days already sent of a series that carries an offset"
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="print the exposition instead of pushing; no state write"
    )
    parser.add_argument(
        "--seed-offsets-from-vm",
        action="store_true",
        help="one-off: bank each cumulative series' stored VictoriaMetrics peak into its monotonic "
        "offset (no push); combine with --dry-run to only report",
    )
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = _parse_args(argv)

    try:
        cfg = load_config(args.config)
    except OSError as exc:
        print(f"aiobs_collector: cannot read config {args.config}: {exc}", file=sys.stderr)
        return 2

    try:
        lanes = _build_lanes(cfg)
    except ConfigError as exc:
        print(f"aiobs_collector: {exc}", file=sys.stderr)
        return 2

    state_dir = cfg.get("AIOBS_STATE_DIR") or ""
    if not state_dir:
        print("aiobs_collector: AIOBS_STATE_DIR is not set in config", file=sys.stderr)
        return 2
    try:
        requested_state = _requested_collector_state(cfg)
    except ConfigError as exc:
        print(f"aiobs_collector: {exc}", file=sys.stderr)
        return 2

    state = load_state(state_dir)
    now_ms = int(time.time() * 1000)
    if requested_state in {"PAUSED", "RETIRED"}:
        # An operator stop marker is a control boundary: do not invoke lanes,
        # seed offsets, or contact VictoriaMetrics while it is active.  The
        # Outside dry-run, the local receipt makes the intentional state
        # observable and records that transport was not attempted.
        if args.dry_run:
            return 0
        try:
            _write_receipt(
                state_dir=state_dir,
                state=state,
                cfg=cfg,
                lanes=lanes,
                raw_samples=[],
                collected_count=0,
                pushed_count=0,
                now_ms=now_ms,
                transport_state="UNKNOWN",
                backfill=args.backfill,
            )
        except Exception as exc:
            print(f"aiobs_collector: failed to write {requested_state.lower()} receipt: {exc}", file=sys.stderr)
            return 1
        print(f"aiobs_collector: collector state {requested_state}; collection skipped")
        return 0
    clear_tokscale_graph_cache()  # the tokscale and usage lanes share one fresh run per cycle
    raw_samples, new_state = run_lanes(lanes, cfg, state, now_ms)
    if args.seed_offsets_from_vm:
        return _seed_offsets(args, cfg, state_dir, raw_samples, new_state)

    # Shape the cumulative counters so they never go down across runs
    # (monotonic.py). Everything pushed is shaped; everything PERSISTED about
    # the lanes' own baselines (compute_openrouter_state) must keep reading
    # the raw values, or the offset would be folded into next run's raw and
    # applied twice.
    samples, new_state = apply_monotonic(raw_samples, new_state)
    to_push = filter_for_push(samples, new_state, now_ms, backfill=args.backfill)

    if args.dry_run:
        exposition = render_exposition(to_push)
        if exposition:
            print(exposition)
        return 0

    try:
        vm_base_url = _vm_base_url(cfg)
    except ConfigError as exc:
        print(f"aiobs_collector: {exc}", file=sys.stderr)
        return 2

    try:
        push_samples(vm_base_url, to_push)
    except Exception as exc:
        print(f"aiobs_collector: push failed: {exc}", file=sys.stderr)
        try:
            _write_receipt(
                state_dir=state_dir,
                state=state,
                cfg=cfg,
                lanes=lanes,
                raw_samples=raw_samples,
                collected_count=len(samples),
                pushed_count=0,
                now_ms=now_ms,
                transport_state="BLOCKED",
                transport_error=exc,
                backfill=args.backfill,
            )
        except Exception as receipt_exc:
            print(f"aiobs_collector: failed to write blocked receipt: {receipt_exc}", file=sys.stderr)
        return 1

    lane_names = ", ".join(sorted(lane.name for lane in lanes)) or "none"
    print(f"aiobs_collector: pushed {len(to_push)} samples to {vm_base_url} (lanes: {lane_names})")

    final_state = compute_push_state(raw_samples, new_state, now_ms)
    final_state = compute_openrouter_state(raw_samples, final_state, now_ms)
    successful_lanes, _failed_lanes = lane_outcomes(raw_samples, [lane.name for lane in lanes])
    if complete_lane_success([lane.name for lane in lanes], successful_lanes):
        final_state["collector:last_success_ms"] = now_ms
    final_state["transport:last_success_ms"] = now_ms
    try:
        save_state(state_dir, final_state)
    except Exception as exc:
        print(f"aiobs_collector: failed to save state: {exc}", file=sys.stderr)
        return 1
    try:
        _write_receipt(
            state_dir=state_dir,
            state=final_state,
            cfg=cfg,
            lanes=lanes,
            raw_samples=raw_samples,
            collected_count=len(samples),
            pushed_count=len(to_push),
            now_ms=now_ms,
            transport_state="HEALTHY",
            backfill=args.backfill,
        )
    except Exception as exc:
        print(f"aiobs_collector: failed to write receipt: {exc}", file=sys.stderr)
        return 1
    return 0


# One reporting day for the standalone collector, its child processes and
# the estate dashboard. Keep this aligned with Tokscale scanner.bucketTimezone.
REPORTING_ZONE = "Asia/Dubai"


def _set_reporting_timezone():
    # The collector uses local datetime conversions for all day boundaries.
    # Set TZ before reading state or computing any day, including on travel.
    os.environ["TZ"] = REPORTING_ZONE
    time.tzset()


if __name__ == "__main__":
    _set_reporting_timezone()
    sys.exit(main())
