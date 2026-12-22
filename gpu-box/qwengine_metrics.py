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


def engine():
    for path in Path("/proc").glob("[0-9]*/comm"):
        try:
            if path.read_text().strip() != "qwengine-serve":
                continue
            args = (path.parent / "cmdline").read_bytes().split(b"\0")
            if args[args.index(b"--port") + 1] != b"8002":
                continue
            name = args[args.index(b"--model-id") + 1].decode("ascii")
            if not re.fullmatch(r"[a-zA-Z0-9._/-]{1,140}", name):
                raise OSError("unexpected model id")
            return (
                name,
                path.parent.name,
                (path.parent / "stat").read_text().split()[21],
            )
        except (FileNotFoundError, PermissionError, ValueError, IndexError):
            continue
    return None


class Stats:
    def __init__(self):
        self.open = set()
        self.s = collections.Counter()
        self.offset = 0
        self.inode = None
        self.decode = None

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
            self.s["generation_tokens_total"] += gen
            self.s["prefix_cache_queries_total"] += prompt
            self.s["prefix_cache_hits_total"] += reused
            self.s["spec_accepted_tokens_total"] += int(v[6])
            self.s["spec_drafted_tokens_total"] += int(v[7])
            self.decode = float(v[5])
            for n, x in zip(HIST, (float(v[4]), float(v[8]), gen, prompt)):
                self.s[n + "_count"] += 1
                self.s[n + "_sum"] += x
                for b in HIST[n]:
                    self.s[(n, b)] += int(x <= b)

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
                "qwengine:"
                + key
                + '{model_name="'
                + model
                + '"'
                + labels
                + "} "
                + str(value)
            )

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
        hits = self.s["prefix_cache_hits_total"]
        sample("prompt_tokens_by_source_total", hits, ',source="local_cache_hit"')
        sample(
            "prompt_tokens_by_source_total",
            self.s["prefix_cache_queries_total"] - hits,
            ',source="local_compute"',
        )
        for n, bounds in HIST.items():
            for b in bounds:
                sample(n + "_bucket", self.s[(n, b)], ',le="' + str(b) + '"')
            sample(n + "_bucket", self.s[n + "_count"], ',le="+Inf"')
            for suf in ("_count", "_sum"):
                sample(n + suf, self.s[n + suf])
        return ("\n".join(out) + "\n").encode()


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
        if current != self.last:
            self.stats = Stats()
            self.last = current
        if json.loads(get("/health")).get("status") not in ("ok", "healthy", "ready"):
            raise OSError("model unavailable")
        if current[0] not in {m["id"] for m in json.loads(get("/v1/models"))["data"]}:
            raise OSError("identity mismatch")
        self.stats.update()
        return self.stats.render(current[0])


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
