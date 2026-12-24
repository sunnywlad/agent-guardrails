#!/usr/bin/env python3
"""Wait until files exist and their content stops changing."""

import argparse
import hashlib
import math
import os
import sys
import time


def positive(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise argparse.ArgumentTypeError("must be a finite positive number")
    if not math.isfinite(number) or number <= 0:
        raise argparse.ArgumentTypeError("must be a finite positive number")
    return number


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, "error: " + " ".join(message.splitlines()) + "\n")


def cli_parser():
    parser = Parser(prog="wait-stable", description=__doc__,
                    epilog="Exit codes: 0 stable, 2 usage or unreadable file, 124 timed out.")
    parser.add_argument("--stable", type=positive, default=5.0,
                        help="seconds without a content change (default: 5)")
    parser.add_argument("--timeout", type=positive, default=600.0, help="time limit in seconds (default: 600)")
    parser.add_argument("--interval", type=positive, default=1.0, help="seconds between checks (default: 1)")
    parser.add_argument("files", nargs="*")
    return parser


def read_digest(path):
    try:
        if os.path.isdir(path):
            raise ValueError(f"unreadable file or directory: {path}")
        digest = hashlib.sha256()
        with open(path, "rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
        return digest.hexdigest()
    except FileNotFoundError:
        return "missing"
    except (OSError, ValueError) as exc:
        raise ValueError(f"unreadable file or directory: {path}") from exc


def bounded_sleep(duration):
    while duration > 0:
        chunk = min(duration, 86400.0)
        time.sleep(chunk)
        duration -= chunk


def execute(args):
    if not args.files:
        raise ValueError("at least one file is required")
    if any("\n" in path or "\r" in path for path in args.files):
        raise ValueError("a path contains a line break")

    start = time.monotonic()
    deadline = start + args.timeout
    digests = {}
    since = {}
    first = True
    final_check = False
    while True:
        # The first check is dated at launch. Later ones are dated after all
        # paths have actually been read.
        for path in args.files:
            digest = read_digest(path)
            if digest == "missing":
                digests[path] = digest
                since[path] = None
            elif first or digests.get(path) != digest:
                digests[path] = digest
                since[path] = start if first else None
            # On later checks, since[path] is set after checked_at.
        if first:
            checked_at = start
            first = False
        else:
            checked_at = time.monotonic()
            for path in args.files:
                if digests[path] != "missing" and since[path] is None:
                    since[path] = checked_at

        unstable = [path for path in args.files
                    if digests[path] == "missing" or since[path] is None
                    or checked_at - since[path] < args.stable]
        if not unstable:
            for path in args.files:
                print(f"{digests[path]}  {path}")
            return 0
        if final_check or deadline - time.monotonic() <= 0:
            print("timed out: " + ", ".join(unstable), file=sys.stderr)
            return 124

        remaining = deadline - time.monotonic()
        if remaining <= 0:
            # The current check already happened at the deadline; add no other.
            print("timed out: " + ", ".join(unstable), file=sys.stderr)
            return 124
        final_check = remaining <= args.interval
        bounded_sleep(min(args.interval, remaining))


def main():
    args = cli_parser().parse_args()
    try:
        return execute(args)
    except ValueError as exc:
        print(" ".join(str(exc).splitlines()), file=sys.stderr)
        return 2


def cli():
    sys.exit(main())


if __name__ == "__main__":
    cli()
