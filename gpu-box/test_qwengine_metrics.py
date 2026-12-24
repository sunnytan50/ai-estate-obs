import tempfile, unittest, os
from pathlib import Path
from unittest.mock import patch
from qwengine_metrics import Bridge, MuseStats, Stats, engine

pre = b"2026-12-14 21:35:17.685 info [qwengine-serve] request 86 "
start = (
    pre + b"start chat stream=false messages=1 tools=0 prompt_tokens=31 max_tokens=32\n"
)
end = (
    pre
    + b"done prompt=31 reused=5 completion=3 reasoning=0 tool_calls=0 ttft=0.200s prefill=0.198s decode=35.6 tok/s spec=3/7 total=0.277s\n"
)

# Real lines of Meta's server for Glimmer, 2026-12-24: read from new, reused, cut off, a tool call.
answer = (
    b"2026-12-24 01:33:53,902 llm_turn_stats session_id=<scratch> reason=new prompt_tokens=4165 reused_prompt_tokens=149"
    b" prefilled_prompt_tokens=4016 completion_tokens=28 prefill_ms=592.2 prefill_tok_s=6781.7 decode_ms=134.7"
    b" decode_tok_s=207.9 total_ms=729.5 finish=stop\n"
)
again = (
    b"2026-12-24 01:33:54,474 llm_turn_stats session_id=<scratch> reason=new prompt_tokens=4165 reused_prompt_tokens=4164"
    b" prefilled_prompt_tokens=1 completion_tokens=28 prefill_ms=38.9 prefill_tok_s=25.7 decode_ms=101.7"
    b" decode_tok_s=275.3 total_ms=143.7 finish=stop\n"
)
cut_off = (
    b"2026-12-24 01:33:54,966 llm_turn_stats session_id=<scratch> reason=new prompt_tokens=164 reused_prompt_tokens=149"
    b" prefilled_prompt_tokens=15 completion_tokens=24 prefill_ms=29.5 prefill_tok_s=507.9 decode_ms=33.9"
    b" decode_tok_s=707.2 total_ms=65.3 finish=length\n"
)
tool_call = (
    b"2026-12-24 01:33:55,615 llm_turn_stats session_id=<scratch> reason=new prompt_tokens=674 reused_prompt_tokens=0"
    b" prefilled_prompt_tokens=674 completion_tokens=84 prefill_ms=84.8 prefill_tok_s=7947.1 decode_ms=136.8"
    b" decode_tok_s=613.8 total_ms=222.8 finish=tool_calls\n"
)
error = b"2026-12-24 01:32:44,283 llm_turn_error session_id=<scratch> error=server_error\n"


def scrapes(*batches):
    """What the reader reports, scrape by scrape, as each batch of lines reaches the log."""
    with tempfile.TemporaryDirectory() as d:
        log = Path(d) / "log"
        log.write_bytes(answer)  # from before the reader came: never counted
        s = MuseStats()
        for lines in batches:
            s.update(log)
            with log.open("ab") as out:
                out.write(lines)
        for _ in range(2):
            s.update(log)
            yield s.render("glimmer").decode().splitlines()


def process(proc, pid, comm, *args):
    (proc / pid).mkdir()
    (proc / pid / "comm").write_text(comm + "\n")
    (proc / pid / "cmdline").write_bytes("\0".join(args).encode() + b"\0")
    (proc / pid / "stat").write_text(f"{pid} ({comm}) S " + " ".join(map(str, range(4, 53))))


class Test(unittest.TestCase):
    def test_events(self):
        s = Stats()
        s.ingest(start)
        self.assertEqual(len(s.open), 1)
        s.ingest(end)
        out = s.render("example")
        self.assertEqual(len(s.open), 0)
        for line in [
            'generation_tokens_total{model_name="example"} 3',
            'prompt_tokens_by_source_total{model_name="example",source="local_compute"} 26',
            'time_to_first_token_seconds_bucket{model_name="example",le="0.15"} 0',
            'time_to_first_token_seconds_bucket{model_name="example",le="0.25"} 1',
            'e2e_request_latency_seconds_count{model_name="example"} 1',
        ]:
            self.assertIn(line.encode() + b"\n", out)

    def test_privacy_and_failures(self):
        s = Stats()
        s.ingest(start)
        s.ingest(pre + b"failed: text never exported\n")
        s.ingest(b"text never exported\n")
        self.assertNotIn(b"text never exported", s.render("example"))
        self.assertFalse(s.open)
        self.assertEqual(s.s["request_failures_total"], 1)
        s.ingest(pre + b"done invalid\n")
        self.assertEqual(s.s["parse_errors_total"], 1)

    def test_position(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "data"
            f.write_bytes(end)
            s = Stats()
            s.update(f)
            self.assertEqual(s.s["generation_tokens_total"], 0)
            with f.open("ab") as out:
                out.write(start + end[:69])
            s.update(f)
            self.assertEqual(len(s.open), 1)
            with f.open("ab") as out:
                out.write(end[69:])
            s.update(f)
            s.update(f)
            self.assertEqual(s.s["generation_tokens_total"], 3)
            f.write_bytes(end)
            s.update(f)
            self.assertEqual(s.s["generation_tokens_total"], 6)
            f.rename(f.parent / "old")
            f.write_bytes(end)
            s.update(f)
            self.assertEqual(s.s["generation_tokens_total"], 9)
            f.rename(f.parent / "rotated")
            os.symlink(f.parent / "old", f)
            with self.assertRaises(OSError):
                s.update(f)

    @patch("qwengine_metrics.engine", return_value=None)
    @patch("qwengine_metrics.get")
    def test_native(self, get, eng):
        get.return_value = b"vllm:metric 1\n"
        self.assertEqual(Bridge().scrape(), get.return_value)
        get.return_value = b"not metrics"
        with self.assertRaises(OSError):
            Bridge().scrape()

    @patch("qwengine_metrics.engine", return_value=(Stats, "foo", "123", "0"))
    @patch("qwengine_metrics.get")
    def test_down(self, get, eng):
        get.return_value = b'{"status":"down"}'
        with self.assertRaises(OSError):
            Bridge().scrape()
        get.side_effect = [b'{"status":"ok"}', b'{"data":[{"id":"other"}]}']
        with self.assertRaises(OSError):
            Bridge().scrape()

    def test_muse_figures(self):
        *_, out = scrapes(answer + again)
        for line in [
            'muse:engine_info{model_name="glimmer"} 1',
            'muse:generation_tokens_total{model_name="glimmer"} 56',
            'muse:prompt_tokens_by_source_total{model_name="glimmer",source="local_compute"} 4017',
            'muse:prompt_tokens_by_source_total{model_name="glimmer",source="local_cache_hit"} 4313',
            'muse:prefix_cache_queries_total{model_name="glimmer"} 8330',
            'muse:prefix_cache_hits_total{model_name="glimmer"} 4313',
            'muse:e2e_request_latency_seconds_bucket{model_name="glimmer",le="0.1"} 0',
            'muse:e2e_request_latency_seconds_bucket{model_name="glimmer",le="0.15"} 1',
            'muse:e2e_request_latency_seconds_bucket{model_name="glimmer",le="1"} 2',
            'muse:e2e_request_latency_seconds_count{model_name="glimmer"} 2',
            'muse:request_prompt_tokens_bucket{model_name="glimmer",le="4096"} 0',
            'muse:request_prompt_tokens_bucket{model_name="glimmer",le="8192"} 2',
            'muse:request_generation_tokens_bucket{model_name="glimmer",le="16"} 0',
            'muse:request_generation_tokens_bucket{model_name="glimmer",le="32"} 2',
        ]:
            self.assertIn(line, out)

    def test_muse_reports_only_what_its_log_says(self):
        # It logs nothing when a request starts, and not when the first word came.
        *_, out = scrapes(answer)
        names = {line.split("{")[0] for line in out}
        self.assertFalse([n for n in names if "running" in n or "first_token" in n or "spec_" in n], names)

    def test_muse_endings(self):
        pictures = answer.replace(b"finish=stop", b"finish=stop vision_encoder_ms=41.7")
        *_, out = scrapes(answer + tool_call + pictures + cut_off + error)
        ended = 'muse:request_success_total{model_name="glimmer",finished_reason="%s"} %d'
        for line in [ended % ("stop", 3), ended % ("length", 1), ended % ("error", 1)]:
            self.assertIn(line, out)
        self.assertIn('muse:e2e_request_latency_seconds_count{model_name="glimmer"} 4', out)

    def test_muse_starts_at_zero_with_its_first_line(self):
        # Before a line there is nothing to say, and a zero would read as "no requests". A counter that first shows
        # up above zero loses its first requests, so they come one scrape after the zeros.
        def count(out):
            return [line.split()[1] for line in out if "latency_seconds_count" in line]

        quiet, still = scrapes(b"")
        self.assertEqual(quiet, still)
        self.assertIn('muse:engine_info{model_name="glimmer"} 1', quiet)
        self.assertEqual(count(quiet), [])
        self.assertFalse([line for line in quiet if "tokens" in line or "request" in line])
        first, second = scrapes(answer)
        self.assertEqual((count(first), count(second)), (["0"], ["1"]))

    def test_muse_unreadable_lines(self):
        odd = answer.replace(b"total_ms=729.5", b"total_ms=nan")
        impossible = answer.replace(b"reused_prompt_tokens=149", b"reused_prompt_tokens=4166")
        *_, out = scrapes(odd + impossible + answer[:120] + b"\n")
        self.assertIn('muse:parse_errors_total{model_name="glimmer"} 3', out)
        self.assertFalse([line for line in out if "latency" in line], "a line it cannot read is no answer")

    def test_muse_privacy(self):
        # The caller picks the session id. It has no spaces, but may look like figures.
        named = answer.replace(b"<scratch>", b"prompt_tokens=9,total_ms=1.0")
        reasoned = answer.replace(b"reason=new", b"reason=diverged at prompt_tokens=7 of it")
        *_, out = scrapes(named + reasoned + error.replace(b"<scratch>", b"private-name"))
        self.assertIn('muse:prefix_cache_queries_total{model_name="glimmer"} 8330', out)
        self.assertNotRegex("\n".join(out), "private-name|diverged|total_ms|server_error")

    def test_engine(self):
        glimmer = ["/opt/runtime/bin/python", "/opt/llm/console/serve-glimmer15.py", "serve", "--port", "8002"]
        with tempfile.TemporaryDirectory() as d:
            proc = Path(d)
            process(proc, "11", "vim", "vim", "/opt/llm/console/serve-glimmer15.py")
            process(proc, "12", "python", *glimmer[:-1], "8003")
            process(proc, "13", "muse_glimmer_ba", "/opt/runtime/muse_glimmer_batching_worker", "--port", "8002")
            self.assertIsNone(engine(proc))
            process(proc, "14", "python", *glimmer)
            self.assertEqual(engine(proc), (MuseStats, "glimmer_1_5", "14", "22"))
        with tempfile.TemporaryDirectory() as d:
            proc = Path(d)
            process(proc, "15", "qwengine-serve", "/opt/qwengine-serve", "--model-id", "qwen", "--port", "8002")
            self.assertEqual(engine(proc), (Stats, "qwen", "15", "22"))

    @patch("qwengine_metrics.engine", return_value=(MuseStats, "glimmer_1_5", "14", "22"))
    @patch("qwengine_metrics.get")
    def test_muse_scrape(self, get, eng):
        get.side_effect = [b'{"status":"ok"}', b'{"data":[{"id":"glimmer_1_5"}]}']
        with patch.object(MuseStats, "update"):
            self.assertIn(b'muse:engine_info{model_name="glimmer_1_5"} 1\n', Bridge().scrape())


if __name__ == "__main__":
    unittest.main()
