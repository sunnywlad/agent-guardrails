#!/usr/bin/env python3
"""Run repository tests in a clean environment and retain their output."""
import argparse
import datetime
import os
import re
import shlex
import subprocess
import sys
import tempfile
from datetime import timedelta
from pathlib import Path


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, f"{self.prog}: error: {message}\n")


def parse_summary(kind, output):
    if kind == "unittest":
        ran_lines = re.findall(r"^Ran (\d+) tests? in [^\n]+$", output, re.M)
        summaries = re.findall(r"^(OK(?: \([^\n]*\))?|FAILED(?: \([^\n]*\))?)$", output, re.M)
        if not ran_lines or not summaries:
            return None
        counts = {key: int(value) for key, value in re.findall(r"(failures|errors|skipped)=(\d+)", summaries[-1])}
        names = []
        for line in output.splitlines():
            match = re.match(r"^(?:FAIL|ERROR):\s+(.+)$", line)
            if match:
                value = match.group(1)
                if "(" in value and value.endswith(")"):
                    value = value.rsplit("(", 1)[1][:-1]
                names.append(value.strip())
        return (int(ran_lines[-1]), counts.get("failures", 0), counts.get("errors", 0), counts.get("skipped", 0), names)

    summaries = []
    for line in output.splitlines():
        stripped = line.strip()
        # pytest -q may print the aggregate without delimiters, while verbose
        # modes frame it with '='. Accept either form and the framed no-tests
        # message, but ignore incidental prose mentioning test counts.
        framed = re.fullmatch(r"=+\s*(.+?)\s*=+", stripped)
        candidate = framed.group(1).strip() if framed else stripped
        if re.fullmatch(r"no tests ran(?: in .+)?", candidate, re.I):
            summaries.append(candidate)
        elif (framed or re.fullmatch(r"\d+\s+(?:passed|failed|errors?|skipped)\b.*", candidate)) and re.search(
                r"(?:^|, )\d+\s+(?:passed|failed|errors?|skipped)\b", candidate):
            summaries.append(candidate)
    if not summaries:
        return None
    summary = summaries[-1]
    if "no tests ran" in summary:
        return (0, 0, 0, 0, [])
    counts = {key: int(value) for value, key in re.findall(r"(\d+)\s+(passed|failed|errors?|skipped)\b", summary)}
    if not counts:
        return None
    errors = counts.get("error", counts.get("errors", 0))
    failed = counts.get("failed", 0)
    skipped = counts.get("skipped", 0)
    launched = counts.get("passed", 0) + failed + errors
    names = []
    for line in output.splitlines():
        match = re.match(r"^(?:FAILED|ERROR)\s+(.+?)(?:\s+-\s+.*)?$", line)
        if match:
            names.append(match.group(1))
    return (launched, failed, errors, skipped, names)


def main(argv=None):
    parser = Parser(
        prog="quiet-tests",
        description="Run a repository's tests and print a short summary; the full output goes to a log file.",
        epilog="Exit codes: 0 passed, 1 failed or could not run, 2 usage, 124 timed out.")
    parser.add_argument("--repo", default=".", help="repository directory (default: current directory)")
    parser.add_argument("--python", default="python3",
                        help="interpreter, looked up in /usr/bin:/bin (default: python3)")
    parser.add_argument("--timeout", type=int, default=1200, help="time limit in seconds (default: 1200)")
    parser.add_argument("--pytest", action="store_true", help="run pytest instead of unittest")
    parser.add_argument("targets", nargs="*", help="test targets (default: discover in tests/)")
    args = parser.parse_args(argv)
    if args.timeout <= 0:
        parser.error("--timeout must be a positive integer")
    repo = Path(args.repo).expanduser().resolve()
    if not repo.is_dir():
        parser.error("--repo must be an existing directory")
    interpreter = args.python
    if args.pytest:
        cmd = [interpreter, "-m", "pytest", "-q", "-rfE", "-p", "no:cacheprovider", *args.targets]
    elif args.targets:
        cmd = [interpreter, "-m", "unittest", *args.targets]
    else:
        cmd = [interpreter, "-m", "unittest", "discover", "-s", "tests"]

    env = {"PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1", "PYTHONPATH": str(repo)}
    if "HOME" in os.environ:
        env["HOME"] = os.environ["HOME"]
    now = datetime.datetime.now()
    journal = Path(tempfile.gettempdir()) / f"quiet-tests-{now:%Y%m%d-%H%M%S}-{os.getpid()}.log"
    while journal.exists():
        now += timedelta(seconds=1)
        journal = Path(tempfile.gettempdir()) / f"quiet-tests-{now:%Y%m%d-%H%M%S}-{os.getpid()}.log"
    started = datetime.datetime.now(datetime.timezone.utc).isoformat()
    status = "ERROR"
    code = 1
    output = ""
    parsed = None
    try:
        result = subprocess.run(cmd, cwd=repo, env=env, stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               timeout=args.timeout, text=False, check=False)
        output = (result.stdout or b"").decode("utf-8", errors="replace")
        parsed = parse_summary("pytest" if args.pytest else "unittest", output)
        if parsed is not None:
            status = "OK" if result.returncode == 0 else "FAILED"
            code = 0 if result.returncode == 0 else 1
    except subprocess.TimeoutExpired as exc:
        output = exc.stdout or b""
        if isinstance(output, bytes):
            output = output.decode("utf-8", errors="replace")
        status, code = "TIMEOUT", 124
    except OSError as exc:
        output = str(exc)
    with journal.open("x", encoding="utf-8") as stream:
        stream.write(f"Started (UTC): {started}\nCommand: {shlex.join(cmd)}\n{output}")
        if not output.endswith("\n"):
            stream.write("\n")
    launched, failures, errors, skipped, names = parsed or ("?", "?", "?", "?", [])
    print(status)
    print(f"run {launched}, failures {failures}, errors {errors}, skipped {skipped}")
    if names:
        shown = names[:10]
        suffix = f" (+{len(names) - 10})" if len(names) > 10 else ""
        print("failing: " + ", ".join(shown) + suffix)
    print(f"log: {journal.resolve()}")
    return code


def cli():
    sys.exit(main())


if __name__ == "__main__":
    cli()
