import hashlib
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "src" / "agent_guardrails" / "read_gate.py"
REQUIRED = "PRINCIPLES.md"


class HookTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        (self.root / REQUIRED).write_text("principles")
        self.state = self.root / "state"
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("READ_GATE_")}
        self.env["READ_GATE_FILE"] = str(self.root / REQUIRED)
        self.env["READ_GATE_EDIT_ROOTS"] = os.pathsep.join(str(self.root / name) for name in ("engine", "monitor", "models"))
        self.env["READ_GATE_SHELL_ROOTS"] = str(self.root)
        self.env["READ_GATE_STATE_DIR"] = str(self.state)
        self.session = "session-1"

    def event(self, tool, data=None, session=None, cwd=None):
        return {"session_id": session or self.session, "cwd": str(cwd or self.root), "tool_name": tool, "tool_input": data or {}}

    def call(self, mode, event=None, raw=None, args=None, env=None):
        return subprocess.run([sys.executable, str(SCRIPT), *(args if args is not None else [mode])], input=raw if raw is not None else json.dumps(event), text=True, capture_output=True, env=env if env is not None else self.env)

    def pre(self, tool, path=None, **kw):
        return self.call("pre", self.event(tool, {"file_path": str(path)} if path is not None else {}, **kw))

    def read(self, session=None, path=None):
        return self.call("post", self.event("Read", {"file_path": str(path or self.root / REQUIRED)}, session=session))

    def denied(self, proc):
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stderr, "")
        self.assertEqual(json.loads(proc.stdout)["hookSpecificOutput"]["permissionDecision"], "deny")

    def allowed(self, proc):
        self.assertEqual((proc.returncode, proc.stdout, proc.stderr), (0, "", ""))

    def witness(self, session=None):
        digest = hashlib.sha256(((session or self.session) + "\0" + str(self.root / REQUIRED)).encode()).hexdigest()
        return self.state / digest

    def test_bash_denied_and_reason_names_the_file(self):
        proc = self.call("pre", self.event("Bash"))
        self.denied(proc)
        self.assertIn(str(self.root / REQUIRED), json.loads(proc.stdout)["hookSpecificOutput"]["permissionDecisionReason"])

    def test_protected_edit_before_read(self):
        d = self.root / "engine"; d.mkdir()
        self.denied(self.pre("Edit", d / "x"))

    def test_unprotected_write(self):
        self.allowed(self.pre("Write", self.root / "ordinary.txt"))

    def test_bash_before_read(self):
        self.allowed(self.call("pre", self.event("Bash", {"command": "echo hi"}, cwd=self.root.parent)))
        self.denied(self.call("pre", self.event("Bash", {"command": "echo hi"})))

    def test_read_then_edit_and_bash_and_modes(self):
        self.allowed(self.read())
        d = self.root / "engine"; d.mkdir()
        self.allowed(self.pre("Edit", d / "x"))
        self.allowed(self.call("pre", self.event("Bash", {"command": "anything"})))
        witness = self.witness()
        self.assertEqual(stat.S_IMODE(witness.parent.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(witness.stat().st_mode), 0o600)
        self.allowed(self.read())
        self.assertTrue(witness.exists())

    def test_other_read_no_witness(self):
        other = self.root / "other"; other.write_text("x")
        self.allowed(self.read(path=other))
        d = self.root / "engine"; d.mkdir()
        self.denied(self.pre("Edit", d / "x"))

    def test_session_isolation(self):
        self.allowed(self.read())
        d = self.root / "engine"; d.mkdir()
        self.denied(self.pre("Edit", d / "x", session="session-2"))

    def start(self, source, session=None):
        return self.call("compact", {"session_id": session or self.session, "cwd": str(self.root), "hook_event_name": "SessionStart", "source": source})

    def test_compaction_requires_a_new_read(self):
        self.allowed(self.start("compact"))
        self.allowed(self.read())
        self.allowed(self.read(session="session-2"))
        self.allowed(self.start("compact"))
        self.denied(self.call("pre", self.event("Bash")))
        self.allowed(self.call("pre", self.event("Bash", session="session-2")))
        self.allowed(self.read())
        self.allowed(self.call("pre", self.event("Bash")))

    def test_other_session_starts_keep_the_witness(self):
        self.allowed(self.read())
        for source in ("startup", "resume", "clear"):
            self.allowed(self.start(source))
        self.allowed(self.call("pre", self.event("Bash")))

    def test_two_protected_checks_after_read(self):
        self.allowed(self.read())
        d = self.root / "engine"; d.mkdir()
        (self.root / "monitor").mkdir()
        self.allowed(self.pre("Edit", d / "a"))
        self.allowed(self.pre("Write", self.root / "monitor" / "b"))

    def test_relative_and_symlink_protected_paths(self):
        d = self.root / "models"; d.mkdir()
        self.denied(self.pre("Edit", Path("models/file")))
        link = self.root / "alias"; link.symlink_to(d, target_is_directory=True)
        self.denied(self.pre("Write", link / "file"))

    def test_missing_required_file(self):
        (self.root / REQUIRED).unlink()
        self.allowed(self.read())
        self.denied(self.pre("Bash"))

    def test_deleted_cwd_is_judged_by_its_path(self):
        gone = self.root / "work" / "tree"
        self.denied(self.call("pre", self.event("Bash", {"command": "cd .."}, cwd=gone)))
        self.allowed(self.call("pre", self.event("Bash", {"command": "cd /"}, cwd=self.root.parent / "elsewhere")))
        self.read()
        self.allowed(self.call("pre", self.event("Bash", {"command": "cd .."}, cwd=gone)))

    def test_invalid_inputs_modes_and_tools(self):
        cases = [
            ([], "{}"), (["bad"], "{}"), (["pre"], ""), (["pre"], "{"),
            (["pre"], "[]"), (["pre"], json.dumps({})),
            (["pre"], json.dumps({**self.event("Bash"), "session_id": ""})),
            (["pre"], json.dumps(self.event("Bash", {}, cwd="relative/path"))),
            (["pre"], json.dumps(self.event("Read"))),
            (["pre"], json.dumps(self.event("Edit"))),
            (["post"], json.dumps(self.event("Bash"))),
            (["post"], json.dumps(self.event("Read"))),
            (["pre"], json.dumps(self.event("Bash", cwd="\u0000"))),
            (["pre"], json.dumps(self.event("bad\nname"))),
        ]
        for args, raw in cases:
            with self.subTest(args=args, raw=raw):
                p = self.call("pre", raw=raw, args=args)
                self.assertEqual(p.returncode, 2)
                self.assertEqual(p.stdout, "")
                self.assertEqual(len(p.stderr.strip().splitlines()), 1)

    def test_inaccessible_storage(self):
        self.state.write_text("block")
        p = self.call("pre", self.event("Bash"))
        self.assertEqual(p.returncode, 2)
        self.assertEqual(p.stdout, "")
        self.assertEqual(len(p.stderr.strip().splitlines()), 1)

    def test_unconfigured_blocks_and_says_what_is_missing(self):
        bare = {k: v for k, v in self.env.items() if not k.startswith("READ_GATE_")}
        for mode in ("pre", "post", "compact"):
            with self.subTest(mode=mode):
                p = self.call(mode, self.event("Bash"), env=bare)
                self.assertEqual((p.returncode, p.stdout), (2, ""))
                self.assertEqual(len(p.stderr.strip().splitlines()), 1)
                for name in ("READ_GATE_FILE", "READ_GATE_EDIT_ROOTS", "READ_GATE_STATE_DIR"):
                    self.assertIn(name, p.stderr)

    def test_each_setting_is_required(self):
        for drop in (("READ_GATE_FILE",), ("READ_GATE_EDIT_ROOTS", "READ_GATE_SHELL_ROOTS"), ("READ_GATE_STATE_DIR",)):
            with self.subTest(drop=drop):
                env = {k: v for k, v in self.env.items() if k not in drop}
                p = self.call("pre", self.event("Bash"), env=env)
                self.assertEqual(p.returncode, 2)
                self.assertIn(drop[0], p.stderr)

    def test_relative_configuration_is_refused(self):
        p = self.call("pre", self.event("Bash"), env={**self.env, "READ_GATE_SHELL_ROOTS": "relative"})
        self.assertEqual(p.returncode, 2)

    def test_options_replace_the_environment_and_expand_home(self):
        bare = {k: v for k, v in self.env.items() if not k.startswith("READ_GATE_")}
        bare["HOME"] = str(self.root)
        args = ["pre", "--file", "~/" + REQUIRED, "--shell-root", "~", "--state-dir", "~/state"]
        self.denied(self.call("pre", self.event("Bash"), args=args, env=bare))


if __name__ == "__main__":
    unittest.main()
