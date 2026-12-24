import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "src" / "agent_guardrails" / "wait_stable.py"


class WaitStableTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def run_tool(self, *args):
        return subprocess.run([sys.executable, str(SCRIPT), *map(str, args)],
                              capture_output=True, text=True)

    def assert_timeout(self, result, paths):
        self.assertEqual(result.returncode, 124)
        self.assertEqual(result.stdout, "")
        self.assertEqual(len(result.stderr.splitlines()), 1)
        self.assertTrue(result.stderr.startswith("timed out:"))
        self.assertEqual(result.stderr.rstrip("\n"), "timed out: " + ", ".join(map(str, paths)))

    def test_already_stable_files(self):
        files = [self.root / "a", self.root / "b"]
        for path, content in zip(files, (b"alpha", b"beta")):
            path.write_bytes(content)
        result = self.run_tool("--stable", ".3", "--interval", ".02", *files)
        expected = "".join(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p}\n" for p in files)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, expected, ""))

    def test_created_while_waiting(self):
        path = self.root / "new"
        events = {}
        def writer():
            time.sleep(.15)
            events["created"] = time.monotonic()
            path.write_text("x")
        thread = threading.Thread(target=writer)
        start = time.monotonic(); thread.start()
        result = self.run_tool("--stable", ".3", "--interval", ".02", "--timeout", "2", path)
        thread.join()
        self.assertEqual(result.returncode, 0)
        self.assertGreaterEqual(time.monotonic() - start, events["created"] - start + .3)

    def test_rewritten_then_left_alone(self):
        path = self.root / "f"; events = []
        def writer():
            for content in ("a", "b", "c"):
                path.write_text(content); time.sleep(.12)
            path.write_text("final"); events.append(time.monotonic())
        thread = threading.Thread(target=writer); start = time.monotonic(); thread.start()
        result = self.run_tool("--stable", ".3", "--interval", ".02", "--timeout", "2", path)
        thread.join()
        self.assertEqual(result.returncode, 0)
        self.assertGreaterEqual(time.monotonic() - start, events[0] - start + .3)

    def test_identical_rewrite_does_not_reset(self):
        path = self.root / "f"; path.write_text("same")
        process = subprocess.Popen([sys.executable, str(SCRIPT), "--stable", "1", "--timeout", "1.5", "--interval", ".02", str(path)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        def writer():
            time.sleep(.8); path.write_text("same")
        thread = threading.Thread(target=writer); start = time.monotonic(); thread.start()
        stdout, stderr = process.communicate(); thread.join()
        self.assertEqual((process.returncode, stderr), (0, ""))
        self.assertGreaterEqual(time.monotonic() - start, 1)
        self.assertIn(hashlib.sha256(b"same").hexdigest(), stdout)

    def test_timeout_shorter_than_stability(self):
        path = self.root / "f"; path.write_text("x")
        self.assert_timeout(self.run_tool("--stable", ".5", "--timeout", ".15", "--interval", ".02", path), [path])

    def test_never_created(self):
        path = self.root / "missing"
        self.assert_timeout(self.run_tool("--stable", ".1", "--timeout", ".1", "--interval", ".02", path), [path])

    def test_modified_until_timeout(self):
        path = self.root / "f"; path.write_text("x"); stop = threading.Event()
        def writer():
            index = 0
            while not stop.is_set():
                path.write_text(str(index)); index += 1; time.sleep(.04)
        thread = threading.Thread(target=writer); thread.start()
        try:
            result = self.run_tool("--stable", ".15", "--timeout", ".4", "--interval", ".02", path)
        finally:
            stop.set(); thread.join()
        self.assert_timeout(result, [path])

    def test_usage_errors(self):
        cases = [(), ("--stable", "nan", "x"), ("--stable", "inf", "x"), ("--stable", "-inf", "x"),
                 ("--stable", "0", "x"), ("--stable", "-1", "x"), ("--stable", "oops", "x"),
                 ("--timeout", "nan", "x"), ("--timeout", "inf", "x"), ("--timeout", "-inf", "x"),
                 ("--timeout", "0", "x"), ("--timeout", "-1", "x"), ("--timeout", "oops", "x"),
                 ("--interval", "nan", "x"), ("--interval", "inf", "x"), ("--interval", "-inf", "x"),
                 ("--interval", "0", "x"), ("--interval", "-1", "x"), ("--interval", "oops", "x"),
                 ("broken\nline",)]
        for args in cases:
            with self.subTest(args=args):
                result = self.run_tool(*args)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, "")
                self.assertEqual(len(result.stderr.splitlines()), 1)

    def test_directory(self):
        result = self.run_tool("--stable", ".1", self.root)
        self.assertEqual(result.returncode, 2); self.assertEqual(result.stdout, "")
        self.assertEqual(len(result.stderr.splitlines()), 1)

    def test_stability_wins_over_timeout(self):
        path = self.root / "f"; path.write_text("stable")
        result = self.run_tool("--stable", ".1", "--timeout", ".1", "--interval", ".02", path)
        expected = f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path}\n"
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, expected)
        self.assertEqual(result.stderr, "")

    def test_timeout_lists_only_unstable_files(self):
        stable = self.root / "stable"; stable.write_text("unchanged")
        missing = self.root / "missing"
        changing = self.root / "changing"; changing.write_text("initial")
        stop = threading.Event()
        def writer():
            index = 0
            while not stop.is_set():
                changing.write_text(f"change-{index}"); index += 1
                time.sleep(.05)
        thread = threading.Thread(target=writer); thread.start()
        try:
            result = self.run_tool("--stable", ".3", "--timeout", ".7", "--interval", ".05", stable, missing, changing)
        finally:
            stop.set(); thread.join()
        self.assert_timeout(result, [missing, changing])

    def test_no_extrapolation_before_deadline(self):
        path = self.root / "f"; path.write_text("old")
        process = subprocess.Popen([sys.executable, str(SCRIPT), "--stable", ".2", "--timeout", ".3", "--interval", ".3", str(path)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        def writer():
            time.sleep(.15); path.write_text("new")
        thread = threading.Thread(target=writer); thread.start()
        stdout, stderr = process.communicate(); thread.join()
        result = subprocess.CompletedProcess(process.args, process.returncode, stdout, stderr)
        self.assert_timeout(result, [path])

    def test_unreadable_file(self):
        if os.name == "nt" or os.geteuid() == 0:
            self.skipTest("file permissions do not apply to root or Windows")
        path = self.root / "private"; path.write_text("x"); path.chmod(0)
        result = self.run_tool("--stable", ".1", "--timeout", ".5", path)
        self.assertEqual(result.returncode, 2); self.assertEqual(result.stdout, "")
        self.assertEqual(len(result.stderr.splitlines()), 1)


if __name__ == "__main__":
    unittest.main()
