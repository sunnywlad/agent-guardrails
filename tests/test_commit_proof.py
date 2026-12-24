import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'src' / 'agent_guardrails' / 'commit_proof.py'

class ProofTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name)
        self.repo = base / 'repo'; self.repo.mkdir()
        self.proofs = base / 'proofs'; self.proofs.mkdir()
        self.proof = self.proofs / 'proof.json'
        self.signal_file = base / 'release'
        self.done_file = base / 'done'
        self.pid_file = base / 'child.pid'
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'config', 'user.name', 'test'], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'config', 'user.email', 'test@example.invalid'], check=True)
        (self.repo / 'tracked').write_text('base')
        subprocess.run(['git', '-C', str(self.repo), 'add', 'tracked'], check=True)
        subprocess.run(['git', '-C', str(self.repo), '-c', 'user.name=test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'init'], check=True)
        self.commit = subprocess.check_output(['git', '-C', str(self.repo), 'rev-parse', 'HEAD'], text=True).strip()
    def run_tool(self, *args):
        return subprocess.run([sys.executable, str(SCRIPT), *map(str,args)], cwd=self.repo, capture_output=True, text=True)
    def produce(self, code):
        return self.run_tool('--proof', self.proof, '--repo', self.repo, '--', sys.executable, '-c', code)
    def test_success_stdout_stderr_and_shape(self):
        p=self.produce("import sys; print('out'); print('err', file=sys.stderr)")
        d=json.loads(self.proof.read_text()); self.assertEqual(p.returncode,0); self.assertEqual(p.stdout,f'commit {self.commit} code 0\n'); self.assertEqual(set(d),{'commit','command','started','finished','timed_out','exit_code','output'}); self.assertEqual(d['commit'],self.commit); self.assertEqual(d['exit_code'],0); self.assertIn('out',d['output']); self.assertIn('err',d['output'])
    def test_empty_path_uses_depot_root(self):
        executable = self.repo / 'runner'
        executable.write_text('#!/bin/sh\nprintf rooted\n')
        executable.chmod(0o755)
        subprocess.run(['git', '-C', str(self.repo), 'add', 'runner'], check=True)
        subprocess.run(['git', '-C', str(self.repo), '-c', 'user.name=test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'add runner'], check=True)
        run = subprocess.run([sys.executable, str(SCRIPT), '--proof', str(self.proof), '--repo', str(self.repo), '--', 'runner'], cwd=self.proofs, env={**os.environ, 'PATH': os.pathsep + '/usr/bin:/bin'}, capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn('rooted', json.loads(self.proof.read_text())['output'])
    def test_command_failure(self):
        self.assertEqual(self.produce('raise SystemExit(7)').returncode,1); self.assertEqual(json.loads(self.proof.read_text())['exit_code'],7)
    def test_timeout(self):
        p=self.run_tool('--proof',self.proof,'--repo',self.repo,'--timeout','0.5','--',sys.executable,'-c','import time; time.sleep(30)'); d=json.loads(self.proof.read_text()); self.assertEqual(p.returncode,124); self.assertTrue(d['timed_out']); self.assertIsNone(d['exit_code'])
    def test_invalid_utf8(self):
        self.assertEqual(self.produce("import os; os.write(1,b'\\xff')").returncode,0); self.assertIn('\ufffd',json.loads(self.proof.read_text())['output'])
    def test_dirty_untracked_rejects_without_run(self):
        self.proof.write_text('old'); (self.repo/'untracked').write_text('x'); p=self.run_tool('--proof',self.proof,'--repo',self.repo,'--',sys.executable,'-c',f"open({str(self.done_file)!r},'w').write('x')"); self.assertEqual(p.returncode,3); self.assertFalse(self.done_file.exists()); self.assertEqual(self.proof.read_text(),'old')
    def test_tracked_change_rejected(self):
        p=self.produce("open('tracked','w').write('changed')"); self.assertEqual(p.returncode,3); self.assertFalse(self.proof.exists())
    def test_commit_change_rejected(self):
        p=self.produce("import subprocess; open('tracked','w').write('changed'); subprocess.run(['git','add','tracked']); subprocess.run(['git','-c','user.name=x','-c','user.email=x@y','commit','-m','x'],check=True)"); self.assertEqual(p.returncode,3); self.assertFalse(self.proof.exists())
    def test_untracked_created_is_allowed(self):
        self.assertEqual(self.produce("open('new-file','w').write('x')").returncode,0); self.assertTrue(self.proof.exists())
    def test_verify_success(self):
        self.produce('pass'); p=self.run_tool('--verify','--proof',self.proof,'--repo',self.repo); self.assertEqual(p.returncode,0); self.assertEqual(p.stdout,f'commit {self.commit} code 0\n')
    def test_verify_failed_and_expired(self):
        self.produce('raise SystemExit(1)'); self.assertEqual(self.run_tool('--verify','--proof',self.proof,'--repo',self.repo).returncode,1)
        self.run_tool('--proof',self.proof,'--repo',self.repo,'--timeout','0.5','--',sys.executable,'-c','import time; time.sleep(30)'); self.assertEqual(self.run_tool('--verify','--proof',self.proof,'--repo',self.repo).returncode,1)
    def test_verify_changed_commit_and_dirty(self):
        self.produce('pass'); subprocess.run(['git','-C',str(self.repo),'commit','--allow-empty','-qm','next']); self.assertEqual(self.run_tool('--verify','--proof',self.proof,'--repo',self.repo).returncode,3)
        self.proof.write_text(json.dumps({'commit':subprocess.check_output(['git','-C',str(self.repo),'rev-parse','HEAD'],text=True).strip(),'command':[],'started':'x','finished':'x','timed_out':False,'exit_code':0,'output':''})); (self.repo/'dirty').write_text('x'); self.assertEqual(self.run_tool('--verify','--proof',self.proof,'--repo',self.repo).returncode,3)
    def test_verify_expire_false_null_code_is_invalid(self):
        self.proof.write_text(json.dumps({'commit': self.commit, 'command': [], 'started': 'x', 'finished': 'x', 'timed_out': False, 'exit_code': None, 'output': ''}))
        p = self.run_tool('--verify', '--proof', self.proof, '--repo', self.repo)
        self.assertEqual(p.returncode, 2)
        self.assertEqual(p.stdout, '')

    def test_verify_missing_invalid_and_missing_key(self):
        self.assertEqual(self.run_tool('--verify','--proof',self.proof,'--repo',self.repo).returncode,2)
        for contents in ('{bad', '{"commit":"x"}'):
            self.proof.write_text(contents); self.assertEqual(self.run_tool('--verify','--proof',self.proof,'--repo',self.repo).returncode,2)
    def test_usage_errors(self):
        witness_code = "open(%r, 'w').write('ran')"
        invalid = [
            ['--repo', self.repo, '--'],
            ['--', '--proof', self.proof, '--repo', self.repo, '--'],
            ['--timeout', 'x', '--proof', self.proof, '--repo', self.repo, '--'],
            ['--timeout', 'NaN', '--proof', self.proof, '--repo', self.repo, '--'],
            ['--timeout', '0', '--proof', self.proof, '--repo', self.repo, '--'],
            ['--timeout', '-1', '--proof', self.proof, '--repo', self.repo, '--'],
            ['--verify', '--proof', self.proof, '--repo', self.repo, '--timeout', '1'],
            ['--verify', '--proof', self.proof, '--repo', self.repo, '--'],
            ['--proof', self.proof, '--repo', self.repo, '--', 'missing-command-xyz'],
            ['--proof', self.proof, '--repo', self.repo, '--', '/etc/passwd'],
            ['--proof', self.repo / 'inside', '--repo', self.repo, '--'],
            ['--proof', self.proofs / 'absent' / 'x', '--repo', self.repo, '--'],
            ['--proof', self.proof, '--repo', self.temp.name, '--'],
            ['--verify', '--proof', self.proof, '--repo', self.temp.name],
        ]
        for index, args in enumerate(invalid):
            with self.subTest(args=args):
                self.proof.write_text('previous proof')
                witness = self.temp.name + f'/witness-{index}'
                command = [sys.executable, '-c', witness_code % witness]
                if args[-1] == '--':
                    args = [*args, *command]
                p = self.run_tool(*args)
                self.assertEqual(p.returncode, 2)
                self.assertEqual(p.stdout, '')
                self.assertEqual(len(p.stderr.strip().splitlines()), 1)
                self.assertEqual(self.proof.read_text(), 'previous proof')
                self.assertFalse(Path(witness).exists())
        self.proof.write_text('previous proof')
        missing_command = self.run_tool('--proof', self.proof, '--repo', self.repo, '--')
        self.assertEqual(missing_command.returncode, 2)
        self.assertEqual(missing_command.stdout, '')
        self.assertEqual(len(missing_command.stderr.strip().splitlines()), 1)
        self.assertEqual(self.proof.read_text(), 'previous proof')
        witness = self.temp.name + '/bad-option-witness'
        bad_option = self.run_tool('--bad\nline', '--proof', self.proof, '--repo', self.repo,
                                   '--', sys.executable, '-c', witness_code % witness)
        self.assertEqual(bad_option.returncode, 2)
        self.assertEqual(bad_option.stdout, '')
        self.assertEqual(len(bad_option.stderr.strip().splitlines()), 1)
        self.assertFalse(Path(witness).exists())
        no_commit = self.repo.parent / 'no-commit'
        no_commit.mkdir()
        subprocess.run(['git', 'init', '-q', str(no_commit)], check=True)
        witness = self.temp.name + '/no-commit-witness'
        self.proof.write_text('previous proof')
        p = self.run_tool('--proof', self.proof, '--repo', no_commit, '--',
                          sys.executable, '-c', witness_code % witness)
        self.assertEqual(p.returncode, 2)
        self.assertEqual(p.stdout, '')
        self.assertEqual(len(p.stderr.strip().splitlines()), 1)
        self.assertEqual(self.proof.read_text(), 'previous proof')
        self.assertFalse(Path(witness).exists())
    def test_descendant_late_write_excluded(self):
        child = ("import pathlib,time,os; p=pathlib.Path(%r); d=pathlib.Path(%r); p.write_text(str(os.getpid())); "
                 "exec('while not d.exists():\\n time.sleep(.02)'); print('late',flush=True); pathlib.Path(%r).write_text('written')") % (str(self.pid_file), str(self.signal_file), str(self.done_file))
        code = ("import subprocess,sys; print('first',flush=True); subprocess.Popen([sys.executable,'-c',%r])") % child
        child_pid = None
        try:
            run = subprocess.Popen([sys.executable, str(SCRIPT), '--proof', str(self.proof), '--repo', str(self.repo), '--', sys.executable, '-c', code], cwd=self.repo, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
            try:
                out, err = run.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                os.killpg(run.pid, signal.SIGKILL)
                run.communicate()
                self.fail('commit-proof hung while a descendant retained the capture file')
            self.assertEqual(run.returncode, 0, err)
            self.assertIn('first', json.loads(self.proof.read_text())['output'])
            deadline = time.monotonic() + 5
            while not self.pid_file.exists() and time.monotonic() < deadline: time.sleep(.02)
            self.assertTrue(self.pid_file.exists())
            child_pid = int(self.pid_file.read_text())
            before = self.proof.read_bytes()
            self.signal_file.write_text('go')
            deadline = time.monotonic() + 5
            while not self.done_file.exists() and time.monotonic() < deadline: time.sleep(.02)
            self.assertTrue(self.done_file.exists(), 'descendant did not confirm its late write')
            self.assertEqual(self.proof.read_bytes(), before)
            self.assertNotIn('late', json.loads(before)['output'])
        finally:
            # Keep the temporary directory alive until the descendant has either
            # published its PID or the bounded startup wait expires. The release
            # file then lets it exit even when an earlier assertion failed.
            self.signal_file.write_text('cleanup')
            deadline = time.monotonic() + 5
            while child_pid is None and not self.pid_file.exists() and time.monotonic() < deadline:
                time.sleep(.02)
            if child_pid is None and self.pid_file.exists():
                try: child_pid = int(self.pid_file.read_text())
                except ValueError: pass
            if child_pid is not None:
                try: os.kill(child_pid, signal.SIGKILL)
                except ProcessLookupError: pass

if __name__ == '__main__': unittest.main()
