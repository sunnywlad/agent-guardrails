# agent-guardrails

Six small command-line tools for developers who let a coding agent, such as Claude Code or Codex, work in their repositories. [Français](README.fr.md)

Agents skip the rules file, claim that tests pass without saying on which commit, and fill their context with logs. Each tool here fixes one of these problems and works on its own. `read-gate` and `session-digest` are made for Claude Code; the other four work with any agent, or without one. Python 3.11+, standard library only.

| Command | What it does |
|---|---|
| [`read-gate`](docs/tools.md#read-gate) | Claude Code hook: no edit or shell command until a given file has been read |
| [`commit-proof`](docs/tools.md#commit-proof) | Ties a command result to the commit it ran on |
| [`quiet-tests`](docs/tools.md#quiet-tests) | Runs tests and prints a few lines instead of the whole output |
| [`wait-stable`](docs/tools.md#wait-stable) | Waits until files exist and stop changing |
| [`wait-for-log`](docs/tools.md#wait-for-log) | Waits for a line in a growing log |
| [`session-digest`](docs/tools.md#session-digest) | Reduces a long Claude Code session to what you need to resume it |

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

## Example

"The tests pass", but on which version of the code? `commit-proof` ties the result to a commit:

```sh
commit-proof --proof ../proof.json -- python3 -m unittest
commit-proof --verify --proof ../proof.json
```

`--verify` fails as soon as the repository has changed since the run.

Setup, options, exit codes and limits of each tool are in [docs/tools.md](docs/tools.md). Two limits to know before you start:

- `read-gate` is a reminder, not a security boundary: the agent runs as you and can work around it.
- `session-digest` and `commit-proof` can write secrets found in a session or in a command's output. Read them before sharing.

## Development

```sh
python3 -m unittest discover -s tests
python3 scripts/check_public.py   # before publishing; needs uv, uses gitleaks if present
```

## License

[MIT](LICENSE)
