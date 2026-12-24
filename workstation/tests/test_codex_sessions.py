import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from aiobs_collector.codex_sessions import session_files


class SessionFilesTests(unittest.TestCase):
    def test_keeps_sessions_written_at_or_after_the_cutoff_in_both_folders_and_forms(self):
        cutoff = datetime(2026, 10, 1).timestamp()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name, written in {"sessions/2026/10/01/new.jsonl": cutoff, "sessions/2026/09/30/old.jsonl": cutoff - 60,
                                  "sessions/2026/10/01/notes.txt": cutoff, "sessions/2026/10/02/packed.jsonl.zst": cutoff,
                                  "sessions/2026/10/02/half-packed.jsonl.zst.tmp": cutoff,
                                  "archived_sessions/kept.jsonl": cutoff + 60,
                                  "archived_sessions/older.jsonl.zst": cutoff - 60}.items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("{}\n")
                os.utime(path, (written, written))
            self.assertEqual(sorted(p.name for p in session_files(root, cutoff)),
                             ["kept.jsonl", "new.jsonl", "packed.jsonl.zst"])
            self.assertEqual(len(session_files(root)), 5)
            self.assertEqual(session_files(root / "missing", cutoff), [])

    def test_a_session_that_moves_while_it_is_listed_is_not_passed_over(self):
        # Codex moves a session it archives. Passed over for one run, its tokens would count twice for good.
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "sessions").mkdir()
            (Path(tmp) / "sessions" / "a.jsonl").symlink_to("no-longer-here.jsonl")
            with self.assertRaises(FileNotFoundError):
                session_files(Path(tmp), 0)


if __name__ == "__main__":
    unittest.main()
