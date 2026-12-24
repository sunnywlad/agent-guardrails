"""Nine integration scenarios for quiet_tests.py."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOL = Path(__file__).resolve().parents[1] / "src" / "agent_guardrails" / "quiet_tests.py"


class QuietTestsCLITests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="quiet-tests-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.repo = self.root / "repo"
        (self.repo / "tests").mkdir(parents=True)
        (self.repo / "tests" / "__init__.py").write_text("", encoding="utf-8")
        self.journals = []
        self.addCleanup(self.clean_journals)

    def clean_journals(self):
        for path in self.journals:
            path.unlink(missing_ok=True)

    def run_tool(self, *args, interpreter=sys.executable, env=None):
        child_env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "PYTHONDONTWRITEBYTECODE": "1"}
        if env:
            child_env.update(env)
        return subprocess.run([sys.executable, str(TOOL), "--repo", str(self.repo), "--python", interpreter, *args], cwd=self.repo, env=child_env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def write(self, name, source):
        (self.repo / "tests" / name).write_text(source, encoding="utf-8")

    def journal(self, result):
        lines = result.stdout.splitlines()
        match = next((line[len("log: "):] for line in lines if line.startswith("log: ")), None)
        self.assertIsNotNone(match, result.stdout)
        path = Path(match)
        self.assertRegex(path.name, r"^quiet-tests-\d{8}-\d{6}-\d+\.log$")
        self.journals.append(path)
        return path

    def fake_interpreter(self, body, argsfile=None, envfile=None):
        path = self.root / "fake-python"
        code = f"#!{sys.executable}\nimport os, sys\n"
        if argsfile:
            code += f"open({str(argsfile)!r}, 'w').write('\\n'.join(sys.argv[1:]))\n"
        if envfile:
            code += f"open({str(envfile)!r}, 'w').write(repr((dict(os.environ), sys.stdin.read())))\n"
        code += body
        path.write_text(code, encoding="utf-8")
        path.chmod(0o755)
        return str(path)

    def assert_summary(self, result, first, second, third=None):
        lines = result.stdout.splitlines()
        self.assertLessEqual(len(lines), 5, result.stdout)
        self.assertEqual(lines[0], first)
        self.assertEqual(lines[1], second)
        if third is not None:
            self.assertEqual(lines[2], third)

    def test_unittest_pass_with_skipped_test(self):
        self.write("test_ok.py", "import unittest\nclass T(unittest.TestCase):\n def test_ok(self): pass\n @unittest.skip('later')\n def test_skip(self): pass\n")
        result = self.run_tool()
        self.assertEqual(result.returncode, 0)
        self.assert_summary(result, "OK", "run 2, failures 0, errors 0, skipped 1")
        self.journal(result)

    def test_unittest_failure_and_error(self):
        self.write("test_bad.py", "import unittest\nclass T(unittest.TestCase):\n def test_fail(self): self.fail()\n def test_error(self): raise RuntimeError()\n")
        result = self.run_tool()
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout.splitlines()[0], "FAILED")
        self.assertIn("test_bad.T.test_fail", result.stdout.splitlines()[2])
        self.assertIn("test_bad.T.test_error", result.stdout.splitlines()[2])
        self.journal(result)

    def test_named_unittest_target(self):
        (self.repo / "tests").mkdir(exist_ok=True)
        (self.repo / "test_a.py").write_text("import unittest\nclass T(unittest.TestCase):\n def test_ok(self): pass\n def test_bad(self): self.fail()\n", encoding="utf-8")
        result = self.run_tool("test_a.T.test_ok")
        self.assertEqual(result.returncode, 0)
        self.assert_summary(result, "OK", "run 1, failures 0, errors 0, skipped 0")
        self.journal(result)

    def test_timeout_returns_124_and_keeps_nonempty_log(self):
        self.write("test_hang.py", "import time\ntime.sleep(3)\n")
        result = self.run_tool("--timeout", "1")
        self.assertEqual(result.returncode, 124)
        self.assertEqual(result.stdout.splitlines()[0], "TIMEOUT")
        self.assertTrue(self.journal(result).stat().st_size)

    def test_pytest_frozen_summary_command_and_environment(self):
        argsfile, envfile = self.root / "args", self.root / "env"
        expected = ["-m", "pytest", "-q", "-rfE", "-p", "no:cacheprovider", "tests"]
        body = (f"expected = {expected!r}\n"
                "if sys.argv[1:] != expected or os.environ.get('PYTHONDONTWRITEBYTECODE') != '1': sys.exit(7)\n"
                "print('FAILED tests/test_x.py::test_un - assert 0')\n"
                "print('== 1 failed, 3 passed, 1 skipped in 0.10s ==')\n"
                "sys.exit(1)\n")
        fake = self.fake_interpreter(body, argsfile, envfile)
        result = self.run_tool("--pytest", "tests", interpreter=fake, env={"HOME": "/tmp/home-test", "PYTHONPATH": "evil"})
        self.assertEqual(result.returncode, 1)
        self.assert_summary(result, "FAILED", "run 4, failures 1, errors 0, skipped 1", "failing: tests/test_x.py::test_un")
        self.assertEqual(argsfile.read_text().splitlines(), ["-m", "pytest", "-q", "-rfE", "-p", "no:cacheprovider", "tests"])
        child_env, stdin = eval(envfile.read_text(), {"__builtins__": {}})
        self.assertEqual(child_env["PATH"], "/usr/bin:/bin")
        self.assertEqual(child_env["HOME"], "/tmp/home-test")
        self.assertEqual(child_env["PYTHONDONTWRITEBYTECODE"], "1")
        self.assertEqual(child_env["PYTHONPATH"], str(self.repo.resolve()))
        self.assertEqual(stdin, "")
        self.journal(result)

    def test_missing_interpreter_is_journaled_error(self):
        result = self.run_tool(interpreter=str(self.root / "missing"))
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout.splitlines()[0], "ERROR")
        self.journal(result)

    def test_eleven_failure_names_are_limited(self):
        self.write("test_many.py", "import unittest\nclass T(unittest.TestCase):\n" + "".join(f" def test_{i:02d}(self): self.fail()\n" for i in range(11)))
        result = self.run_tool()
        self.assertEqual(result.returncode, 1)
        names = result.stdout.splitlines()[2]
        self.assertTrue(names.endswith(" (+1)"), names)
        self.assertEqual(names.split(": ", 1)[1].split(" (+", 1)[0].count(",") + 1, 10)
        self.journal(result)

    def test_usage_errors_are_single_stderr_line_and_no_journal(self):
        existing_file = self.root / "file"
        existing_file.write_text("not a directory", encoding="utf-8")
        cases = [("--timeout", "abc"), ("--timeout", "0"), ("--timeout", "-1"), ("--repo", str(self.root / "missing")), ("--repo", str(existing_file)), ("--unknown",)]
        for args in cases:
            with self.subTest(args=args):
                result = self.run_tool(*args)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, "")
                self.assertEqual(len(result.stderr.splitlines()), 1)
                self.assertNotIn("log:", result.stdout)

    def test_no_tool_files_added_to_repo_and_missing_summary_is_error(self):
        before = {p.relative_to(self.repo) for p in self.repo.rglob("*")}
        fake = self.fake_interpreter("print('interpreter crashed')\nsys.exit(2)\n")
        result = self.run_tool("--pytest", "tests", interpreter=fake)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout.splitlines()[0], "ERROR")
        self.journal(result)
        self.assertEqual({p.relative_to(self.repo) for p in self.repo.rglob("*")}, before)

        self.write("test_real.py", "import unittest\nclass T(unittest.TestCase):\n def test_ok(self): pass\n")
        for pytest_mode in (False, True):
            if pytest_mode:
                probe = subprocess.run([sys.executable, "-c", "import pytest"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                if probe.returncode:
                    continue
            with self.subTest(pytest=pytest_mode):
                args = ("--pytest", "tests") if pytest_mode else ()
                real = self.run_tool(*args)
                self.assertEqual(real.returncode, 0, real.stdout + real.stderr)
                self.journal(real)
                paths = list(self.repo.rglob("__pycache__")) + list(self.repo.rglob("*.pyc"))
                if pytest_mode:
                    paths += list(self.repo.rglob(".pytest_cache"))
                self.assertEqual(paths, [])
    def test_pytest_count_in_prose_is_not_a_summary(self):
        fake = self.fake_interpreter("print('expected 1 passed before crash')\n")
        result = self.run_tool("--pytest", "tests", interpreter=fake)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout.splitlines()[0], "ERROR")
        self.journal(result)

    def test_pytest_quiet_summary_without_delimiters(self):
        fake = self.fake_interpreter("print('1 passed in 0.01s')\n")
        result = self.run_tool("--pytest", "tests", interpreter=fake)
        self.assertEqual(result.returncode, 0)
        self.assert_summary(result, "OK", "run 1, failures 0, errors 0, skipped 0")
        self.journal(result)

    def test_pytest_delimited_no_tests_summary(self):
        fake = self.fake_interpreter("print('= no tests ran in 0.01s =')\n")
        result = self.run_tool("--pytest", "tests", interpreter=fake)
        self.assertEqual(result.returncode, 0)
        self.assert_summary(result, "OK", "run 0, failures 0, errors 0, skipped 0")
        self.journal(result)

    def test_pytest_no_tests_summary_at_line_start(self):
        fake = self.fake_interpreter("print('no tests ran in 0.01s')\n")
        result = self.run_tool("--pytest", interpreter=fake)
        self.assertEqual(result.returncode, 0)
        self.assert_summary(result, "OK", "run 0, failures 0, errors 0, skipped 0")
        self.journal(result)

    def test_non_utf8_test_output_is_logged_and_summarized(self):
        self.write("test_bytes.py", "import os, unittest\nos.write(1, b'\\xff\\xfe')\nclass T(unittest.TestCase):\n def test_ok(self): pass\n")
        result = self.run_tool()
        self.assertEqual(result.returncode, 0)
        self.assert_summary(result, "OK", "run 1, failures 0, errors 0, skipped 0")
        journal = self.journal(result)
        self.assertIn("��", journal.read_text(encoding="utf-8"))

