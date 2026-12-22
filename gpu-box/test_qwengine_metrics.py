import tempfile, unittest, os
from pathlib import Path
from unittest.mock import patch
from qwengine_metrics import Stats, Bridge

pre = b"2026-12-14 21:35:17.685 info [qwengine-serve] request 86 "
start = (
    pre + b"start chat stream=false messages=1 tools=0 prompt_tokens=31 max_tokens=32\n"
)
end = (
    pre
    + b"done prompt=31 reused=5 completion=3 reasoning=0 tool_calls=0 ttft=0.200s prefill=0.198s decode=35.6 tok/s spec=3/7 total=0.277s\n"
)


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

    @patch("qwengine_metrics.engine", return_value=("foo", "123", "0"))
    @patch("qwengine_metrics.get")
    def test_down(self, get, eng):
        get.return_value = b'{"status":"down"}'
        with self.assertRaises(OSError):
            Bridge().scrape()
        get.side_effect = [b'{"status":"ok"}', b'{"data":[{"id":"other"}]}']
        with self.assertRaises(OSError):
            Bridge().scrape()


if __name__ == "__main__":
    unittest.main()
