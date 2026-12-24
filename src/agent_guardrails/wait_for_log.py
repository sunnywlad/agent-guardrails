#!/usr/bin/env python3
"""Wait for a matching line in a growing log file."""
import argparse
import math
import os
import re
import sys
import time
from collections import deque


def positive_int(value):
    try:
        result = int(value)
    except (TypeError, ValueError):
        raise argparse.ArgumentTypeError("must be a strictly positive integer")
    if result <= 0:
        raise argparse.ArgumentTypeError("must be a strictly positive integer")
    return result


def positive_finite(value):
    try:
        result = float(value)
    except (TypeError, ValueError):
        raise argparse.ArgumentTypeError("must be a finite, strictly positive number")
    if not math.isfinite(result) or result <= 0:
        raise argparse.ArgumentTypeError("must be a finite, strictly positive number")
    return result


def one_line(message):
    return " ".join(str(message).replace("\r", "\n").splitlines())


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, "error: " + one_line(message) + "\n")


def arguments(argv=None):
    parser = Parser(prog="wait-for-log", description=__doc__,
                    epilog="Exit codes: 0 pattern found, 1 error pattern found, 2 usage or read error, "
                           "3 watched process exited without a match, 124 timed out.")
    parser.add_argument("--pattern", required=True, help="regular expression that means success")
    parser.add_argument("--error", help="regular expression that means failure")
    parser.add_argument("--pid", type=positive_int, help="process to watch")
    parser.add_argument("--timeout", type=positive_finite, default=600, help="time limit in seconds (default: 600)")
    parser.add_argument("--interval", type=positive_finite, default=1, help="seconds between reads (default: 1)")
    parser.add_argument("--lines", type=positive_int, default=20, help="lines to print at most (default: 20)")
    parser.add_argument("log")
    args = parser.parse_args(argv)
    try:
        args.pattern_re = re.compile(args.pattern)
        args.error_re = re.compile(args.error) if args.error is not None else None
    except Exception as exc:
        parser.error("invalid regular expression: " + str(exc))
    return args


def pid_alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OverflowError:
        return False


def main(argv=None):
    args = arguments(argv)
    start = time.monotonic()
    deadline = start + args.timeout
    history = deque(maxlen=min(args.lines, sys.maxsize))
    position = 0
    fragment = b""

    def read_new():
        nonlocal position, fragment
        try:
            with open(args.log, "rb") as stream:
                size = os.fstat(stream.fileno()).st_size
                if size < position:
                    position = 0
                    fragment = b""
                    history.clear()
                stream.seek(position)
                block = stream.read()
                position = stream.tell()
        except FileNotFoundError:
            return []
        data = fragment + block
        pieces = data.split(b"\n")
        fragment = pieces.pop()
        return [piece.decode("utf-8", errors="replace") + "\n" for piece in pieces]

    first_read = True
    last_pid_read = False
    while True:
        now = time.monotonic()
        if not first_read and not last_pid_read and now >= deadline:
            code = 124
            break
        first_read = False
        try:
            new_lines = read_new()
        except OSError as exc:
            print("could not read log: " + one_line(exc), file=sys.stderr)
            return 2
        for line in new_lines:
            history.append(line)
            text = line[:-1]
            error = args.error_re is not None and args.error_re.search(text)
            match = args.pattern_re.search(text)
            if error or match:
                code = 1 if error else 0
                break
        else:
            code = None
        if code is not None:
            break
        if last_pid_read:
            code = 3
            break
        if args.pid is not None and not pid_alive(args.pid):
            # This read is immediately followed by the last one, even past the deadline.
            last_pid_read = True
            continue
        now = time.monotonic()
        if now >= deadline:
            code = 124
            break
        pause = min(args.interval, max(0, deadline - now), 60.0)
        time.sleep(pause)

    sys.stdout.write("".join(history))
    if code == 3:
        print(f"process {args.pid} exited without a match", file=sys.stderr)
    elif code == 124:
        print("timed out: pattern not found", file=sys.stderr)
    return code


def cli():
    sys.exit(main())


if __name__ == "__main__":
    cli()
