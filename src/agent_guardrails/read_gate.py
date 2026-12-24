#!/usr/bin/env python3
"""Claude Code hook: a given file must have been read in the session before protected actions."""
import argparse
import hashlib
import json
import os
import stat
import sys
import tempfile
from pathlib import Path


class HookError(Exception):
    pass


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise HookError("usage: read-gate pre|post|compact: " + message)


def error(message):
    message = str(message).replace("\r", " ").replace("\n", " ")
    print("read-gate: " + message, file=sys.stderr)
    return 2


def absolute(value, name):
    path = Path(value).expanduser()
    if not path.is_absolute():
        raise HookError(name + " must be an absolute path: " + value)
    return path


def configure(argv):
    """Return (mode, file to read, edit roots, shell roots, state directory)."""
    parser = Parser(
        prog="read-gate", description=__doc__,
        epilog="Each option can come from the environment instead. A hook event is read from stdin. "
               "Exit code 2 (which blocks the tool call) on bad input or missing configuration.")
    parser.add_argument("mode", choices=("pre", "post", "compact"),
                        help="pre: PreToolUse, post: PostToolUse on Read, compact: SessionStart")
    parser.add_argument("--file", default=os.environ.get("READ_GATE_FILE"),
                        help="file that must be read (READ_GATE_FILE)")
    parser.add_argument("--edit-root", action="append", metavar="DIR",
                        help="Edit and Write under DIR require the read; repeatable "
                             "(READ_GATE_EDIT_ROOTS, separated by '%s')" % os.pathsep)
    parser.add_argument("--shell-root", action="append", metavar="DIR",
                        help="Bash from a working directory under DIR requires the read; repeatable "
                             "(READ_GATE_SHELL_ROOTS)")
    parser.add_argument("--state-dir", default=os.environ.get("READ_GATE_STATE_DIR"),
                        help="private directory for session witnesses (READ_GATE_STATE_DIR)")
    args = parser.parse_args(argv)

    def roots(option, variable):
        values = option or os.environ.get(variable, "").split(os.pathsep)
        return [absolute(value, variable) for value in values if value]

    edit_roots = roots(args.edit_root, "READ_GATE_EDIT_ROOTS")
    shell_roots = roots(args.shell_root, "READ_GATE_SHELL_ROOTS")
    missing = [name for name, value in (
        ("READ_GATE_FILE", args.file),
        ("READ_GATE_EDIT_ROOTS or READ_GATE_SHELL_ROOTS", edit_roots or shell_roots),
        ("READ_GATE_STATE_DIR", args.state_dir)) if not value]
    if missing:
        raise HookError("not configured, blocking. Set " + ", ".join(missing)
                        + ", or remove the read-gate hooks from your settings.")
    return (args.mode, absolute(args.file, "READ_GATE_FILE"), edit_roots, shell_roots,
            absolute(args.state_dir, "READ_GATE_STATE_DIR"))


def witness_path(root, session_id, target):
    try:
        try:
            root.mkdir(mode=0o700, parents=True)
        except FileExistsError:
            pass
        info = root.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise OSError("state directory is not a private directory (mode 0700, owned by you): " + str(root))
        digest = hashlib.sha256((session_id + "\0" + str(target)).encode("utf-8")).hexdigest()
        return root / digest
    except OSError as exc:
        raise HookError("state directory unavailable: " + str(exc)) from exc


def has_witness(path):
    try:
        return path.exists()
    except OSError as exc:
        raise HookError("cannot read witness: " + str(exc)) from exc


def create_witness(path):
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return
    except OSError as exc:
        raise HookError("cannot create witness: " + str(exc)) from exc
    try:
        os.close(fd)
    except OSError as exc:
        raise HookError("cannot close witness: " + str(exc)) from exc


def under(path, roots):
    return any(path == root or root in path.parents for root in (r.resolve() for r in roots))


def run(argv=None):
    mode, required, edit_roots, shell_roots, state_dir = configure(argv)
    try:
        event = json.load(sys.stdin)
    except (ValueError, UnicodeError) as exc:
        raise HookError("invalid JSON: " + str(exc)) from exc
    if not isinstance(event, dict):
        raise HookError("the event must be a JSON object")
    if mode == "compact":
        # The session keeps its id through a compaction, but the file may have left its context.
        session = event.get("session_id")
        if not isinstance(session, str) or not session:
            raise HookError("invalid field: session_id")
        if event.get("source") == "compact":
            witness_path(state_dir, session, required.resolve()).unlink(missing_ok=True)
        return 0
    for key in ("session_id", "cwd", "tool_name", "tool_input"):
        if key not in event:
            raise HookError("missing field: " + key)
    for key in ("session_id", "cwd", "tool_name"):
        if not isinstance(event[key], str) or not event[key]:
            raise HookError("invalid field: " + key)
    if not isinstance(event["tool_input"], dict):
        raise HookError("invalid field: tool_input")
    # A removed worktree may leave a session in a deleted folder: the path alone still says
    # whether it is protected, and refusing every call would forbid the cd that leaves it.
    if not Path(event["cwd"]).is_absolute():
        raise HookError("invalid cwd: relative path")
    try:
        cwd = Path(event["cwd"]).resolve(strict=False)
    except (OSError, RuntimeError, ValueError) as exc:
        raise HookError("invalid cwd: " + str(exc)) from exc
    if cwd.exists() and not cwd.is_dir():
        raise HookError("cwd is not a directory")
    session, tool, data = event["session_id"], event["tool_name"], event["tool_input"]
    required = required.resolve()
    if mode == "post":
        if tool != "Read":
            raise HookError("tool not supported by post: " + tool)
        fp = data.get("file_path")
        if not isinstance(fp, str) or not fp:
            raise HookError("missing or invalid file_path for Read")
        target = Path(fp)
        if not target.is_absolute():
            target = cwd / target
        try:
            resolved = target.resolve(strict=True)
        except OSError:
            return 0
        if resolved == required and resolved.is_file():
            create_witness(witness_path(state_dir, session, required))
        return 0
    if tool == "Bash":
        needed = under(cwd, shell_roots)
    elif tool in ("Edit", "Write"):
        fp = data.get("file_path")
        if not isinstance(fp, str) or not fp:
            raise HookError("missing or invalid file_path for " + tool)
        target = Path(fp)
        if not target.is_absolute():
            target = cwd / target
        needed = under(target.resolve(), edit_roots)
    else:
        raise HookError("tool not supported by pre: " + tool)
    if needed and not has_witness(witness_path(state_dir, session, required)):
        reason = f"Read {required} before continuing."
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": reason}}, ensure_ascii=False))
    return 0


def main(argv=None):
    try:
        return run(argv)
    except (HookError, OSError, RuntimeError) as exc:
        return error(exc)


def cli():
    sys.exit(main())


if __name__ == "__main__":
    cli()
