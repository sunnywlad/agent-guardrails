import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from agent_guardrails import session_digest


def entry(kind, content, when='2026-12-24T10:00:00Z', **extra):
    return json.dumps({'type': kind, 'timestamp': when, 'message': {'content': content}, **extra})


class SessionDigestTests(unittest.TestCase):
    def read(self, *lines, **options):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 's.jsonl'
            path.write_text('\n'.join(lines))
            return session_digest.read(path, **options)

    def test_keeps_messages_and_drops_noise(self):
        exchanges, _ = self.read(
            entry('user', 'yes <system-reminder>reminder</system-reminder>'),
            entry('user', '<command-name>/clear</command-name>'),
            entry('user', 'injected instruction', isMeta=True),
            entry('assistant', [{'type': 'text', 'text': 'Done.'}, {'type': 'tool_use', 'name': 'Bash', 'id': 'a', 'input': {}}]),
            entry('user', [{'type': 'tool_result', 'tool_use_id': 'a', 'content': 'long output'}]),
            entry('assistant', [{'type': 'text', 'text': 'Subagent.'}], isSidechain=True),
            '{"type": "assistant", "mess')
        self.assertEqual([(a, t) for _, a, t in exchanges], [('USER', 'yes'), ('CLAUDE', 'Done.')])

    def test_keeps_panel_choices_only_once(self):
        def question(i):
            return entry('assistant', [{'type': 'tool_use', 'name': 'mcp__worksheet__show', 'id': i, 'input': {}}])
        def answer(i, text):
            return entry('user', [{'type': 'tool_result', 'tool_use_id': i, 'content': [{'type': 'text', 'text': text}]}])
        exchanges, _ = self.read(question('1'), answer('1', 'Pane shows 4 items.'), question('2'), answer('2', '{"a1":"yes"}'),
                                 question('3'), answer('3', '{"a1":"yes"}'))
        self.assertEqual([(a, t) for _, a, t in exchanges], [('CHOICE', '{"a1":"yes"}')])

    def test_keeps_answer_to_a_question_asked_before_the_bound(self):
        exchanges, _ = self.read(
            entry('assistant', [{'type': 'tool_use', 'name': 'AskUserQuestion', 'id': 'q', 'input': {}}]),
            entry('user', [{'type': 'tool_result', 'tool_use_id': 'q', 'content': 'yes'}], '2026-12-24T11:01:00Z'),
            since='2026-12-24T11:00')
        self.assertEqual([(a, t) for _, a, t in exchanges], [('CHOICE', 'yes')])

    def test_counts_files_and_applies_the_time_bound(self):
        edit = [{'type': 'tool_use', 'name': 'Edit', 'id': 'e', 'input': {'file_path': '/f'}}]
        exchanges, files = self.read(entry('user', 'before'), entry('assistant', edit, '2026-12-24T12:00:00Z'),
                                     entry('assistant', edit, '2026-12-24T12:01:00Z'), since='2026-12-24T11:00')
        self.assertEqual((exchanges, files), ([], {'/f': 2}))

    def test_refuses_unknown_or_ambiguous_session(self):
        with tempfile.TemporaryDirectory() as folder:
            for name in ('abcdef01', 'abcdef02'):
                (Path(folder) / 'p').mkdir(exist_ok=True)
                (Path(folder) / 'p' / f'{name}.jsonl').write_text('')
            self.assertEqual(session_digest.find('abcdef01', Path(folder)).stem, 'abcdef01')
            for bad in ('abcdef', 'ffffff', '../abc'):
                with self.assertRaises(SystemExit):
                    session_digest.find(bad, Path(folder))


if __name__ == '__main__':
    unittest.main()
