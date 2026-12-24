import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from agent_guardrails import wait_for_log

SCRIPT = Path(wait_for_log.__file__).resolve()


class WaitForLogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.log = Path(self.tmp.name) / "journal.log"

    def run_tool(self, *args, timeout=4):
        return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True,
                              text=True, timeout=timeout)

    def invoke(self, *extra, **kw):
        kw.setdefault("timeout", 3)
        if "--timeout" not in extra:
            extra = ("--timeout", "2", *extra)
        return self.run_tool("--pattern", "FIN", "--interval", "0.02", *extra,
                             str(self.log), **kw)

    def test_existing_finish(self):
        self.log.write_text("début\nFIN\n")
        p = self.invoke()
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, "début\nFIN\n", ""))

    def test_finish_written_while_waiting(self):
        started = time.monotonic()
        writer = threading.Thread(target=lambda: (time.sleep(.12), self.log.write_text("FIN\n")))
        writer.start()
        p = self.invoke()
        writer.join()
        self.assertEqual(p.returncode, 0)
        self.assertGreaterEqual(time.monotonic() - started, .10)

    def test_error_before_finish(self):
        self.log.write_text("échec\nFIN\n")
        p = self.invoke("--error", "échec")
        self.assertEqual((p.returncode, p.stdout), (1, "échec\n"))

    def test_both_patterns_error(self):
        self.log.write_text("FIN erreur\n")
        p = self.invoke("--error", "erreur")
        self.assertEqual(p.returncode, 1)

    def test_tail_ends_at_decisive_line(self):
        self.log.write_text("a\nb\nFIN\naprès\n")
        p = self.invoke("--lines", "2")
        self.assertEqual((p.returncode, p.stdout), (0, "b\nFIN\n"))

    def test_incomplete_line_times_out(self):
        self.log.write_bytes(b"FIN")
        p = self.invoke("--timeout", "0.5")
        self.assertEqual((p.returncode, p.stdout, p.stderr), (124, "", "timed out: pattern not found\n"))

    def test_missing_then_created(self):
        writer = threading.Thread(target=lambda: (time.sleep(.1), self.log.write_text("FIN\n")))
        writer.start()
        p = self.invoke()
        writer.join()
        self.assertEqual(p.returncode, 0)

    def test_truncated_file(self):
        self.log.write_text("ligne ancienne longue\n")
        def rewrite():
            time.sleep(.1)
            self.log.write_text("FIN\n")
        writer = threading.Thread(target=rewrite)
        writer.start()
        p = self.invoke("--timeout", "1")
        writer.join()
        self.assertEqual((p.returncode, p.stdout), (0, "FIN\n"))

    def test_watched_process_exits_without_finish(self):
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(.12)"])
        reaper = threading.Thread(target=child.wait)
        reaper.start()
        p = self.invoke("--pid", str(child.pid))
        reaper.join(timeout=2)
        self.assertFalse(reaper.is_alive())
        self.assertEqual(p.returncode, 3)
        self.assertEqual(p.stderr, f"process {child.pid} exited without a match\n")

    def test_watched_process_writes_before_exit(self):
        child = subprocess.Popen([sys.executable, "-c",
            "import pathlib, sys; pathlib.Path(sys.argv[1]).write_text('FIN\\n')", str(self.log)])
        reaper = threading.Thread(target=child.wait)
        reaper.start()
        p = self.invoke("--interval", "0.02", "--pid", str(child.pid))
        reaper.join(timeout=2)
        self.assertFalse(reaper.is_alive())
        self.assertEqual((p.returncode, p.stdout), (0, "FIN\n"))

    def test_last_read_after_pid_disappears(self):
        self.log.write_text("ordinaire\n")
        original = wait_for_log.lire if hasattr(guetter, "lire") else None
        real_kill = wait_for_log.os.kill
        calls = []
        def fake_kill(pid, sig):
            calls.append(pid)
            self.log.write_text("ordinaire\nFIN\n")
            raise ProcessLookupError()
        with mock.patch.object(wait_for_log.os, "kill", side_effect=fake_kill):
            result = wait_for_log.main(["--pattern", "FIN", "--pid", "123", "--timeout", "2",
                                   "--interval", "0.02", str(self.log)])
        self.assertEqual(result, 0)
        self.assertEqual(calls, [123])

    def test_timeout_shows_tail(self):
        self.log.write_text("a\nb\nc\n")
        p = self.invoke("--timeout", "0.5", "--lines", "2")
        self.assertEqual((p.returncode, p.stdout, p.stderr), (124, "b\nc\n", "timed out: pattern not found\n"))

    def test_noncanonical_positive_integers(self):
        self.log.write_text("FIN\n")
        p = self.invoke("--lines", "01", "--pid", "+1")
        self.assertEqual(p.returncode, 0)

    def test_huge_positive_line_count_is_valid(self):
        self.log.write_text("FIN\n")
        p = self.invoke("--lines", "999999999999999999999999999999999")
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, "FIN\n", ""))

    def test_usage_errors(self):
        nested = "(" * 2000 + "x" + ")" * 2000
        cases = [[], ["--pattern", "["], ["--pattern", "a{" + "9" * 10000 + "}"],
                 ["--pattern", nested], ["--pattern", "x", "--error", "["],
                 ["--pattern", "x", "--error", nested]]
        for option, invalid in (("--timeout", ["nan", "inf", "abc", "0", "-1"]),
                                ("--interval", ["nan", "inf", "abc", "0", "-1"]),
                                ("--lines", ["abc", "1.5", "0", "-1"]),
                                ("--pid", ["abc", "1.5", "0", "-1"])):
            cases += [["--pattern", "x", option, value] for value in invalid]
        cases += [["--pattern", "x", "--bad\noption"], ["--pattern", "x", "extra"]]
        p = self.run_tool("--pattern", "x")
        self.assertEqual((p.returncode, p.stdout, p.stderr.count("\n")), (2, "", 1), "no log")
        for args in cases:
            p = self.run_tool(*args, str(self.log))
            self.assertEqual((p.returncode, p.stdout, p.stderr.count("\n")), (2, "", 1), args)
        p = self.run_tool("--pattern", "x", str(self.log), str(self.log))
        self.assertEqual((p.returncode, p.stdout, p.stderr.count("\n")), (2, "", 1), "several logs")
        p = self.run_tool("--pattern", "x", self.tmp.name)
        self.assertEqual((p.returncode, p.stdout, p.stderr.count("\n")), (2, "", 1))
        self.log.write_text("FIN\n")
        if hasattr(os, "chmod"):
            self.log.chmod(0)
            p = self.invoke()
            self.assertEqual((p.returncode, p.stdout, p.stderr.count("\n")), (2, "", 1))


if __name__ == "__main__":
    unittest.main()
