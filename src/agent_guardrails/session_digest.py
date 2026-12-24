#!/usr/bin/env python3
"""Reduce a Claude Code session to what is needed to resume it in a fresh one.

Keeps the messages, the text replies, the choices made in a question, and the list of
edited files. Tool calls and their results are dropped.
"""
import argparse
import json
from pathlib import Path
import re
import sys

PROJECTS = Path.home() / '.claude' / 'projects'
REMINDER = re.compile(r'<system-reminder.*?</system-reminder[^>]*>', re.S)
NOISE = ('<command-', '<local-command', '<task-notification', '[Request interrupted')
CHOICE_TOOLS = ('AskUserQuestion', 'mcp__worksheet__show')


def find(session_id, projects=PROJECTS):
    """The session file; an ambiguous or unknown prefix is refused."""
    found = sorted(projects.glob(f'*/{session_id}*.jsonl')) if re.fullmatch(r'[0-9a-f-]{6,36}', session_id) else []
    if len(found) != 1:
        raise SystemExit(f'{len(found)} sessions match "{session_id}"' + ''.join(f'\n  {p}' for p in found))
    return found[0]


def _text(content):
    if isinstance(content, str):
        return content
    return '\n'.join(b.get('text', '') for b in content or [] if isinstance(b, dict))


def read(path, since=''):
    """(exchanges, edited files); an exchange is (time, author, text)."""
    exchanges, files, questions, last_choice = [], {}, set(), None
    with open(path, encoding='utf-8', errors='replace') as stream:
        for line in stream:
            try:
                entry = json.loads(line)
            except ValueError:  # last line cut by an interruption
                continue
            if not isinstance(entry, dict) or entry.get('type') not in ('user', 'assistant') or entry.get('isSidechain'):
                continue
            when = entry.get('timestamp') or ''
            kept = when >= since  # a question asked before the bound may be answered after it
            content = (entry.get('message') or {}).get('content')
            for block in [{'type': 'text', 'text': content}] if isinstance(content, str) else content or []:
                kind = block.get('type')
                if kind == 'text' and kept and not entry.get('isMeta'):
                    text = REMINDER.sub('', block.get('text') or '').strip()
                    if text and not text.startswith(NOISE):
                        exchanges.append((when[:16], 'USER' if entry['type'] == 'user' else 'CLAUDE', text))
                elif kind == 'tool_use':
                    if block.get('name') in CHOICE_TOOLS:
                        questions.add(block.get('id'))
                    elif kept and block.get('name') in ('Edit', 'Write'):
                        name = (block.get('input') or {}).get('file_path')
                        files[name] = files.get(name, 0) + 1
                elif kind == 'tool_result' and kept and block.get('tool_use_id') in questions:
                    choice = _text(block.get('content')).strip()
                    if choice and choice != last_choice and not choice.startswith('Pane shows'):
                        exchanges.append((when[:16], 'CHOICE', choice))
                        last_choice = choice
    return exchanges, files


def main(argv=None):
    parser = argparse.ArgumentParser(prog='session-digest', description=__doc__.split('\n\n')[0])
    parser.add_argument('session', help='session id, or its first characters (at least 6)')
    parser.add_argument('--since', default='', help='UTC time, for example 2026-01-31T15:00')
    args = parser.parse_args(argv)
    exchanges, files = read(find(args.session), args.since)
    for when, author, text in exchanges:
        print(f'[{when}] {author}: {text}\n')
    print('FILES CHANGED BY EDIT OR WRITE')
    for name, count in files.items():
        print(f'{count} × {name}')
    print(f'{sum(len(t) for _, _, t in exchanges)} characters, {len(exchanges)} exchanges', file=sys.stderr)


def cli():
    main()


if __name__ == '__main__':
    cli()
