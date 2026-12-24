#!/usr/bin/env python3
"""Record a command result together with the Git commit it ran on, then verify it."""
import argparse
import datetime as dt
from decimal import Decimal, InvalidOperation
import json
import math
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time

KEYS = {'commit', 'command', 'started', 'finished', 'timed_out', 'exit_code', 'output'}

class Usage(Exception):
    pass

class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Usage(message)

def fail(code, message):
    message = ' '.join(str(message).splitlines())
    print(message, file=sys.stderr)
    return code

def git(root, *args):
    return subprocess.run(['git', '-C', str(root), *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

def commit_at(root):
    p = git(root, 'rev-parse', 'HEAD')
    if p.returncode:
        raise Usage('not a Git repository, or no commit yet')
    return p.stdout.rstrip('\n')

def clean(root, tracked_only=False):
    args = ['status', '--porcelain']
    if tracked_only:
        args.append('--untracked-files=no')
    p = git(root, *args)
    if p.returncode:
        raise Usage('cannot check the repository status')
    return not p.stdout

def utcnow():
    return dt.datetime.now(dt.timezone.utc).isoformat()

def help_text():
    ap = argparse.ArgumentParser(
        prog='commit-proof', description=__doc__,
        usage='commit-proof --proof FILE [--repo DIR] [--timeout SECONDS] -- COMMAND [ARG...]\n'
              '       commit-proof --verify --proof FILE [--repo DIR]',
        epilog='Exit codes: 0 success, 1 command failed, 2 usage or invalid proof, '
               '3 repository dirty or commit differs, 124 timed out.')
    ap.add_argument('--proof', metavar='FILE', help='proof file, outside the repository')
    ap.add_argument('--repo', metavar='DIR', help='repository root (default: current directory)')
    ap.add_argument('--timeout', metavar='SECONDS', help='time limit for the command (default: 1800)')
    ap.add_argument('--verify', action='store_true', help='check an existing proof without running anything')
    return ap.format_help()

def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        sep = argv.index('--') if '--' in argv else None
        options = argv if sep is None else argv[:sep]
        command = [] if sep is None else argv[sep+1:]
        if '-h' in options or '--help' in options:
            print(help_text(), end='')
            return 0
        verify = '--verify' in options
        if verify:
            if sep is not None or '--timeout' in options:
                raise Usage('--verify cannot be combined with a command or --timeout')
            ap = Parser(add_help=False)
            ap.add_argument('--verify', action='store_true')
            ap.add_argument('--proof', required=True)
            ap.add_argument('--repo', default='.')
            ns = ap.parse_args(options)
            command = None
            delay = 1800.0
        else:
            if sep is None:
                raise Usage('missing command after --')
            if not command:
                raise Usage('missing command after --')
            ap = Parser(add_help=False)
            ap.add_argument('--proof', required=True)
            ap.add_argument('--repo', default='.')
            ap.add_argument('--timeout', default='1800')
            ns = ap.parse_args(options)
            try:
                exact_delay = Decimal(ns.timeout)
                if not exact_delay.is_finite() or exact_delay <= 0: raise ValueError()
                delay = float(exact_delay)
                if delay == 0: delay = math.ulp(0.0)
            except (ValueError, InvalidOperation):
                raise Usage('invalid timeout')
        root = Path(ns.repo).resolve()
        proof = Path(ns.proof).resolve()
        if not proof.parent.is_dir(): raise Usage('the parent directory of the proof does not exist')
        try: proof.relative_to(root)
        except ValueError: pass
        else: raise Usage('the proof must be outside the repository')
        top = git(root, 'rev-parse', '--show-toplevel')
        if top.returncode or Path(top.stdout.strip()).resolve() != root:
            raise Usage('--repo must be the root of a repository')
        commit = commit_at(root)
        if verify:
            try:
                data = json.loads(proof.read_text(encoding='utf-8'))
                valid = (isinstance(data, dict) and set(data) == KEYS and
                    isinstance(data['commit'], str) and isinstance(data['command'], list) and all(isinstance(x, str) for x in data['command']) and
                    isinstance(data['started'], str) and isinstance(data['finished'], str) and isinstance(data['timed_out'], bool) and
                    (data['exit_code'] is None or type(data['exit_code']) is int) and isinstance(data['output'], str) and
                    ((data['timed_out'] and data['exit_code'] is None) or (not data['timed_out'] and type(data['exit_code']) is int)))
            except (OSError, UnicodeError, ValueError, TypeError, RecursionError):
                valid = False
            if not valid: return fail(2, 'invalid or unreadable proof')
            if not clean(root) or data['commit'] != commit: return fail(3, 'repository is dirty or commit differs')
            if data['timed_out'] or data['exit_code'] != 0:
                print(f"commit {commit} code {'timeout' if data['timed_out'] else data['exit_code']}")
                return 1
            print(f'commit {commit} code 0')
            return 0
        if not clean(root): return fail(3, 'repository is not clean')
        path = command[0]
        if '/' in path:
            executable = Path(path) if os.path.isabs(path) else root / path
            if not executable.is_file() or not os.access(executable, os.X_OK): raise Usage('command not found or not executable')
            executable_command = [str(executable), *command[1:]]
        else:
            search_path = os.environ.get('PATH', os.defpath)
            rooted_path = os.pathsep.join(str((root / (entry or '.')).resolve()) if not os.path.isabs(entry or '.') else entry for entry in search_path.split(os.pathsep))
            if shutil.which(path, path=rooted_path) is None: raise Usage('command not found or not executable')
            executable_command = command
        start = utcnow()
        expired = False
        tempdir = Path(tempfile.gettempdir()).resolve()
        try: tempdir.relative_to(root)
        except ValueError: pass
        else:
            candidates = [Path('/tmp').resolve(), Path('/dev/shm').resolve()]
            tempdir = next((candidate for candidate in candidates if candidate.is_dir() and not candidate.is_relative_to(root)), None)
            if tempdir is None: raise Usage('no temporary directory available outside the repository')
        if not tempdir.is_dir(): raise Usage('no temporary directory available outside the repository')
        with tempfile.TemporaryFile(mode='w+b', dir=tempdir) as capture:
            try:
                proc = subprocess.Popen(executable_command, cwd=root, stdin=subprocess.DEVNULL, stdout=capture, stderr=subprocess.STDOUT, start_new_session=True)
            except (OSError, ValueError): raise Usage('command not found or not executable')
            try:
                remaining = delay
                while remaining > 0:
                    interval = min(remaining, threading.TIMEOUT_MAX)
                    began = time.monotonic()
                    try:
                        proc.wait(timeout=interval)
                        break
                    except subprocess.TimeoutExpired:
                        remaining -= max(time.monotonic() - began, interval)
                else:
                    raise subprocess.TimeoutExpired(executable_command, delay)
            except subprocess.TimeoutExpired:
                expired = True
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                proc.wait()
            # Descendants may retain the file descriptor, but must not delay
            # completion or extend the recorded output after the leader exits.
            capture.flush()
            size = os.fstat(capture.fileno()).st_size
            capture.seek(0)
            output = capture.read(size).decode('utf-8', errors='replace')
        end = utcnow()
        try:
            current = commit_at(root)
        except Usage:
            current = None
        if current != commit or not clean(root, tracked_only=True): return fail(3, 'the repository changed while the command ran')
        data = {'commit': commit, 'command': command, 'started': start, 'finished': end, 'timed_out': expired, 'exit_code': None if expired else proc.returncode, 'output': output}
        fd, tmp = tempfile.mkstemp(prefix='.proof-', dir=proof.parent)
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as f: json.dump(data, f, ensure_ascii=False, separators=(',', ':'))
            os.replace(tmp, proof)
        finally:
            try: os.unlink(tmp)
            except FileNotFoundError: pass
        result = 124 if expired else (0 if proc.returncode == 0 else 1)
        print(f"commit {commit} code {'timeout' if expired else proc.returncode}")
        return result
    except Usage as e:
        return fail(2, str(e))
    except (OSError, ValueError) as e:
        return fail(2, str(e) or 'usage error')

def cli():
    sys.exit(main())

if __name__ == '__main__':
    cli()
