# agent-guardrails

Six small command-line tools for developers who let a coding agent, such as Claude Code or Codex, work in their repositories. [Français](README.fr.md)

Agents skip the rules file, claim that tests pass without saying on which commit, and fill their context with logs. Each tool here fixes one of these problems and works on its own. `read-gate` and `session-digest` are made for Claude Code; the other four work with any agent, or without one. Python 3.11+, standard library only.

| Command | What it does |
|---|---|
| [`read-gate`](#read-gate) | Claude Code hook: no edit or shell command until a given file has been read |
| [`commit-proof`](#commit-proof) | Ties a command result to the commit it ran on |
| [`quiet-tests`](#quiet-tests) | Runs tests and prints a few lines instead of the whole output |
| [`wait-stable`](#wait-stable) | Waits until files exist and stop changing |
| [`wait-for-log`](#wait-for-log) | Waits for a line in a growing log |
| [`session-digest`](#session-digest) | Reduces a long Claude Code session to what you need to resume it |

## Install

Try one command without installing anything (needs [uv](https://docs.astral.sh/uv/)):

```sh
uvx --from git+https://github.com/sunnywlad/agent-guardrails quiet-tests --help
```

Install the six commands:

```sh
uv tool install git+https://github.com/sunnywlad/agent-guardrails
```

Developed and tested on Linux. macOS is untested. `read-gate` and `commit-proof` rely on POSIX calls and will not run on Windows.

## read-gate

**Problem.** You wrote the rules in a file, you told the agent to read it, and it started editing without doing so. Or it read it, the context was compacted, and the rules are gone.

`read-gate` denies `Edit`, `Write` and `Bash` under the directories you choose until the file has been read in the current session.

Add this to `~/.claude/settings.json` (merge it with what is already there) and change the three paths:

```json
{
  "env": {
    "READ_GATE_FILE": "~/project/RULES.md",
    "READ_GATE_EDIT_ROOTS": "~/project",
    "READ_GATE_SHELL_ROOTS": "~/project",
    "READ_GATE_STATE_DIR": "~/.cache/read-gate"
  },
  "hooks": {
    "PreToolUse": [
      {
        "matcher": "Edit|Write|Bash",
        "hooks": [{ "type": "command", "command": "~/.local/bin/read-gate pre", "timeout": 10 }]
      }
    ],
    "PostToolUse": [
      {
        "matcher": "Read",
        "hooks": [{ "type": "command", "command": "~/.local/bin/read-gate post", "timeout": 10 }]
      }
    ],
    "SessionStart": [
      {
        "matcher": "compact",
        "hooks": [{ "type": "command", "command": "~/.local/bin/read-gate compact", "timeout": 10 }]
      }
    ]
  }
}
```

Keep the full path to the executable (`uv tool dir --bin` prints the directory). If the hook command is not found, Claude Code reports an error but lets the tool call through.

| Setting | Option | Meaning |
|---|---|---|
| `READ_GATE_FILE` | `--file` | the file that must be read |
| `READ_GATE_EDIT_ROOTS` | `--edit-root` | `Edit` and `Write` on a file under these directories are gated |
| `READ_GATE_SHELL_ROOTS` | `--shell-root` | `Bash` is gated when the working directory is under these directories |
| `READ_GATE_STATE_DIR` | `--state-dir` | where the per-session witnesses go; created with mode 0700 |

Several directories are separated by `:` in the variables, or given by repeating the option. You need at least one of the two root settings. There are no default paths.

Before the file is read, the hook answers:

```json
{"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": "Read /path/to/RULES.md before continuing."}}
```

After the agent reads the file, the same call produces no output and goes through.

**Without configuration it blocks** (exit code 2):

```
read-gate: not configured, blocking. Set READ_GATE_FILE, READ_GATE_EDIT_ROOTS or READ_GATE_SHELL_ROOTS, READ_GATE_STATE_DIR, or remove the read-gate hooks from your settings.
```

A gate that opens when misconfigured looks exactly like a gate that works, so it fails closed. The same applies to malformed input or an unusable state directory. You may have to fix `settings.json` by hand.

**Limits. This is a reminder, not a security boundary.**

- It proves that a read happened, not that anything was understood. A partial read counts.
- A shell command run from outside the shell roots can still write inside them.
- Other tools (notebook edits, MCP tools) are not covered.
- The agent runs as you: it can create a witness file or edit your settings.

## commit-proof

**Problem.** "The tests pass" (on which version of the code?).

```sh
commit-proof --proof ../proof.json -- python3 -c 'print(1)'
commit-proof --verify --proof ../proof.json
```

```
commit a780990d80072b96cbb580ca246a3ef20ec266ac code 0
commit a780990d80072b96cbb580ca246a3ef20ec266ac code 0
```

The repository must be clean, and the proof must live outside it. `--verify` runs nothing: it succeeds only if the repository is still clean, on the same commit, and the recorded command exited with 0. After adding an untracked file:

```
repository is dirty or commit differs
```

Exit codes: 0 success, 1 command failed, 2 usage or invalid proof, 3 repository dirty or commit differs, 124 timed out (`--timeout`, 1800 s by default).

**Limits.** The proof is an unsigned JSON file that anyone can write. Files ignored by Git are not checked. Untracked files created by the command do not prevent recording. The full command output is stored in the proof, secrets included.

## quiet-tests

**Problem.** A test run fills the agent's context with output when all it needs is what failed.

```sh
quiet-tests --repo p
```

```
FAILED
run 2, failures 1, errors 0, skipped 0
failing: test_math.Math.test_div
log: /tmp/quiet-tests-20261224-195232-3194041.log
```

By default it runs `python3 -m unittest discover -s tests`; `--pytest` runs pytest instead. Exit codes: 0 passed, 1 failed or could not run, 2 usage, 124 timed out (`--timeout`, 1200 s by default).

**Limits.** The tests get a minimal environment: `PATH` is `/usr/bin:/bin`, `PYTHONPATH` is the repository, `HOME` is kept, everything else is dropped. In a virtual environment, pass `--python .venv/bin/python`. Logs are not deleted.

## wait-stable

**Problem.** Another process is writing a file, and reading it too early gives you half of it.

```sh
wait-stable --stable 2 --timeout 20 report.txt
```

```
d117fa006ba9208500b2930ce69cbde436c647afa917cb7396a9bc9111a46dd2  report.txt
```

It prints the SHA-256 of each file once its content has not changed for the requested time. Exit codes: 0 stable, 2 usage or unreadable file, 124 timed out.

**Limits.** It polls: a change undone between two checks goes unseen. A writer that pauses longer than `--stable` looks finished.

## wait-for-log

**Problem.** `sleep 30` after starting a server is either too long or too short.

```sh
wait-for-log --pattern ready --error Traceback --timeout 20 server.log
```

```
booting
ready on port 8000
```

It prints the last lines up to the deciding one. `--pid` also stops when a process exits. Exit codes: 0 pattern found, 1 error pattern found, 2 usage or read error, 3 process exited without a match, 124 timed out:

```
timed out: pattern not found
```

**Limits.** The log is read from the start, so an old match counts. Only complete lines are matched. A rotated log is noticed only if the new file is shorter than what was already read.

## session-digest

**Problem.** A session has grown long. Starting fresh loses what was said and decided, and reopening it carries all the tool output along.

```sh
session-digest 0f3a9c
```

The argument is the session id, or its first characters. On an example session:

```
[2026-01-31T15:00] USER: Add a --dry-run flag to the deploy script.

[2026-01-31T15:01] CHOICE: Print the commands, run nothing.

[2026-01-31T15:02] CLAUDE: Done: --dry-run prints each command without running it.

FILES CHANGED BY EDIT OR WRITE
1 × deploy.sh
```

It reads `~/.claude/projects/*/<id>*.jsonl` and changes nothing. It keeps messages, text replies, answers to questions the agent asked you, and the files changed by `Edit` or `Write`. Tool calls, their results and subagent turns are dropped. A character count goes to stderr. `--since` keeps only what came after a UTC time.

**Limits.**

- **The output can contain anything the session contained, secrets included.** Read it before pasting it anywhere.
- The session file format is not documented and can change with any Claude Code release, possibly dropping content without an error.
- Files changed by shell commands are not listed.

## Development

```sh
python3 -m unittest discover -s tests
python3 scripts/check_public.py   # before publishing; needs uv, uses gitleaks if present
```

## License

[MIT](LICENSE)
