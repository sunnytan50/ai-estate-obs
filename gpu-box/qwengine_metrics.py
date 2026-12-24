"""Loopback-only bridge for the existing vmagent scrape. No prompts or responses."""

import collections
import http.client
import json
import os
from pathlib import Path
import re
import stat
from http.server import BaseHTTPRequestHandler, HTTPServer

LOG = Path("/opt/llm/console/vector-model.log")
PREFIX = re.compile(
    rb"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d+ (?:info|warn|warning|error) \[qwengine-serve\] request (\d{1,15}) "
)
DONE = re.compile(
    rb"done prompt=(\d+) reused=(\d+) completion=(\d+) reasoning=\d+ tool_calls=\d+ ttft=([0-9.]+)s prefill=[0-9.]+s decode=([0-9.]+) tok/s spec=(\d+)/(\d+) total=([0-9.]+)s$"
)
# Glimmer runs on Meta's muse-inference, which has no page of figures. This launcher, kept in local-llm-console, lets
# the server's one line per answer into the same log. It serves one model, always under this name.
MUSE = b"/opt/llm/console/serve-glimmer15.py"
MUSE_MODEL = "glimmer_1_5"
TURN = re.compile(
    rb"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d{3} llm_turn_(stats|error) session_id=\S+ "
)
FIGURES = re.compile(
    rb"reason=.* prompt_tokens=(\d+) reused_prompt_tokens=(\d+) prefilled_prompt_tokens=\d+ completion_tokens=(\d+)"
    rb" prefill_ms=\d+\.\d prefill_tok_s=\d+\.\d decode_ms=\d+\.\d decode_tok_s=\d+\.\d total_ms=(\d+\.\d)"
    rb" finish=(\w+)(?: vision_encoder_ms=\d+\.\d)?"
)
TIMES = (0.01, 0.025, 0.05, 0.1, 0.15, 0.25, 0.5, 1, 2.5, 5, 10, 20, 30, 60, 120, 300)
SIZES = (
    1,
    4,
    8,
    16,
    32,
    64,
    128,
    256,
    512,
    1024,
    2048,
    4096,
    8192,
    16384,
    32768,
    65536,
    131072,
    262144,
)
HIST = {
    "time_to_first_token_seconds": TIMES,
    "e2e_request_latency_seconds": TIMES,
    "request_generation_tokens": SIZES,
    "request_prompt_tokens": SIZES,
}


def get(path, limit=65536):
    c = http.client.HTTPConnection("127.0.0.1", 8002, timeout=2)
    try:
        c.request("GET", path)
        resp = c.getresponse()
        data = resp.read(limit + 1)
        if resp.status != 200 or len(data) > limit:
            raise OSError("model endpoint unavailable")
        return data
    finally:
        c.close()


def engine(proc=Path("/proc")):
    """The server on the model port: who reads its log, its model, its process and when that started."""
    for path in proc.glob("[0-9]*/comm"):
        try:
            args = (path.parent / "cmdline").read_bytes().split(b"\0")
            qwengine = path.read_text().strip() == "qwengine-serve"
            if not qwengine and args[1:2] != [MUSE]:
                continue
            if args[args.index(b"--port") + 1] != b"8002":
                continue
            name = MUSE_MODEL
            if qwengine:
                name = args[args.index(b"--model-id") + 1].decode("ascii")
            if not re.fullmatch(r"[a-zA-Z0-9._/-]{1,140}", name):
                raise OSError("unexpected model id")
            return (
                Stats if qwengine else MuseStats,
                name,
                path.parent.name,
                (path.parent / "stat").read_text().split()[21],
            )
        except (FileNotFoundError, PermissionError, ValueError, IndexError):
            continue
    return None


class Stats:
    """What Qwengine's log says about its requests, as counters."""

    prefix = "qwengine:"

    def __init__(self):
        self.open = set()
        self.s = collections.Counter()
        self.offset = 0
        self.inode = None
        self.decode = None

    def add(self, prompt, reused, gen, **observed):
        """Count one answer: its tokens, and one observation for each histogram."""
        self.s["generation_tokens_total"] += gen
        self.s["prefix_cache_queries_total"] += prompt
        self.s["prefix_cache_hits_total"] += reused
        observed |= {"request_generation_tokens": gen, "request_prompt_tokens": prompt}
        for n, x in observed.items():
            self.s[n + "_count"] += 1
            self.s[n + "_sum"] += x
            for b in HIST[n]:
                self.s[(n, b)] += int(x <= b)

    def ingest(self, line):
        m = PREFIX.match(line)
        if not m:
            return
        rid = m[1]
        event = line[m.end() :].rstrip()
        if event.startswith(b"start "):
            self.open.add(rid)
        elif event.startswith((b"failed:", b"rejected:")):
            self.open.discard(rid)
            self.s["request_failures_total"] += 1
        elif event.startswith(b"done "):
            self.open.discard(rid)
            v = DONE.fullmatch(event)
            if not v:
                self.s["parse_errors_total"] += 1
                return
            prompt, reused, gen = map(int, v.groups()[:3])
            if reused > prompt:
                self.s["parse_errors_total"] += 1
                return
            self.add(
                prompt,
                reused,
                gen,
                time_to_first_token_seconds=float(v[4]),
                e2e_request_latency_seconds=float(v[8]),
            )
            self.s["spec_accepted_tokens_total"] += int(v[6])
            self.s["spec_drafted_tokens_total"] += int(v[7])
            self.decode = float(v[5])

    def update(self, path=LOG):
        fd = os.open(path, os.O_NOFOLLOW | os.O_NONBLOCK | os.O_RDONLY)
        with os.fdopen(fd, "rb") as f:
            st = os.fstat(f.fileno())
            if not stat.S_ISREG(st.st_mode):
                raise OSError("invalid log")
            inode = (st.st_dev, st.st_ino)
            if self.inode is None:
                # Start counters at attach time. Never replay older models or prior runs.
                self.offset = st.st_size
            elif self.inode != inode or self.offset > st.st_size:
                self.offset = 0
                self.open.clear()
            self.inode = inode
            f.seek(self.offset)
            for _ in range(12000):
                line = f.readline(65537)
                if not line or (len(line) < 65537 and not line.endswith(b"\n")):
                    break
                self.offset = f.tell()
                if len(line) <= 2048:
                    self.ingest(line)
            if self.offset < st.st_size - 65536:
                raise OSError("reader behind")

    def render(self, model):
        out = []

        def sample(key, value, labels=""):
            out.append(
                self.prefix
                + key
                + '{model_name="'
                + model
                + '"'
                + labels
                + "} "
                + str(value)
            )

        self.samples(sample)
        return ("\n".join(out) + "\n").encode()

    def samples(self, sample):
        sample("num_requests_running", len(self.open))
        for k in (
            "generation_tokens_total",
            "prefix_cache_queries_total",
            "prefix_cache_hits_total",
            "spec_accepted_tokens_total",
            "spec_drafted_tokens_total",
            "request_failures_total",
            "parse_errors_total",
        ):
            sample(k, self.s[k])
        if self.decode is not None:
            sample("last_decode_tokens_per_second", self.decode)
        prompts_and_histograms(sample, self.s, HIST)


class MuseStats(Stats):
    """The same for Glimmer. Its log has one line per answer, written when the answer ends.

    Nothing in it says how many requests are running or when the first word came, so those are left out. Requests
    that were refused before they began, or that the client broke off, leave no line at all. The time of an answer
    does not include the time it waited for another one to finish.
    """

    prefix = "muse:"
    read = shown = False

    def ingest(self, line):
        m = TURN.match(line)
        if not m:
            return
        if m[1] == b"error":
            end = "error"
        else:
            v = FIGURES.fullmatch(line[m.end() :].rstrip())
            if not v or int(v[2]) > int(v[1]):
                self.s["parse_errors_total"] += 1
                return
            prompt, reused, gen = map(int, v.groups()[:3])
            self.add(
                prompt, reused, gen, e2e_request_latency_seconds=float(v[4]) / 1000
            )
            end = "length" if v[5] == b"length" else "stop"
        self.s["request_success_total", end] += 1
        self.read = True

    def update(self, path=LOG):
        self.shown = self.read
        super().update(path)

    def samples(self, sample):
        sample("engine_info", 1)
        sample("parse_errors_total", self.s["parse_errors_total"])
        if not self.read:
            return  # an older launcher writes no lines, and zeros would claim that nobody asked anything
        # A counter that first shows up above zero loses what it already holds, so the first scrape says zero.
        s = self.s if self.shown else collections.Counter()
        for k in (
            "generation_tokens_total",
            "prefix_cache_queries_total",
            "prefix_cache_hits_total",
        ):
            sample(k, s[k])
        for end in ("stop", "length", "error"):  # the name and the words are vLLM's
            sample(
                "request_success_total",
                s["request_success_total", end],
                ',finished_reason="' + end + '"',
            )
        prompts_and_histograms(
            sample, s, [n for n in HIST if n != "time_to_first_token_seconds"]
        )


def prompts_and_histograms(sample, s, names):
    hits = s["prefix_cache_hits_total"]
    sample("prompt_tokens_by_source_total", hits, ',source="local_cache_hit"')
    sample(
        "prompt_tokens_by_source_total",
        s["prefix_cache_queries_total"] - hits,
        ',source="local_compute"',
    )
    for n in names:
        for b in HIST[n]:
            sample(n + "_bucket", s[(n, b)], ',le="' + str(b) + '"')
        sample(n + "_bucket", s[n + "_count"], ',le="+Inf"')
        for suf in ("_count", "_sum"):
            sample(n + suf, s[n + suf])


class Bridge:
    last = None

    def scrape(self):
        current = engine()
        if current is None:
            self.last = None
            # Preserve native metrics if the workstation changes engines.
            raw = get("/metrics", 8388608)
            if not re.search(rb"(?m)^(vllm:|llamacpp[:_]|sglang:)", raw):
                raise OSError("unknown engine")
            return raw
        reader, model = current[:2]
        if current != self.last:
            self.stats = reader()
            self.last = current
        if json.loads(get("/health")).get("status") not in ("ok", "healthy", "ready"):
            raise OSError("model unavailable")
        if model not in {m["id"] for m in json.loads(get("/v1/models"))["data"]}:
            raise OSError("identity mismatch")
        self.stats.update()
        return self.stats.render(model)


class Handler(BaseHTTPRequestHandler):
    bridge = Bridge()

    def log_message(self, *a):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(4)

    def do_GET(self):
        if self.path != "/metrics":
            self.send_error(404)
            return
        try:
            data = self.bridge.scrape()
        except Exception as exc:
            print("scrape failed", type(exc).__name__, flush=True)
            self.send_error(503)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


if __name__ == "__main__":
    HTTPServer(("127.0.0.1", 9847), Handler).serve_forever()
