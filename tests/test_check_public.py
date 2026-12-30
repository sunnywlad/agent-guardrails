import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check_public.py"
# Built at run time so that this file does not trip the check itself.
PERSONAL_PATH = "/".join(["", "home", "somebody", "notes"])
ADDRESS = "somebody" + "@" + "domain.tld"
HOLDER = "Copyright (c) 2026 Some Body"


class CheckPublicTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name)
        self.repo = base / "repo"
        self.repo.mkdir()
        self.env = {"PATH": os.environ.get("PATH", os.defpath), "HOME": str(base), "USER": "zzaccount",
                    "LOGNAME": "zzaccount", "GIT_CONFIG_NOSYSTEM": "1"}
        self.git("init", "-q")
        self.git("config", "user.name", "Some Body")
        self.git("config", "user.email", "noreply@example.invalid")
        (self.repo / "LICENSE").write_text(f"MIT License\n\n{HOLDER}\n")
        self.commit("start")

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.repo), *args], env=self.env, check=True, capture_output=True)

    def commit(self, message):
        self.git("add", ".")
        self.git("commit", "-qm", message)

    def check(self):
        return subprocess.run([sys.executable, str(SCRIPT), "--root", str(self.repo), "--skip-install"],
                              env=self.env, capture_output=True, text=True)

    def assert_refused(self, expected):
        result = self.check()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(expected, result.stdout)

    def test_clean_repository_passes(self):
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_personal_path_email_and_account_name_are_refused(self):
        for text, kind in ((PERSONAL_PATH, "personal path"), (ADDRESS, "email address"),
                           ("by zzaccount", "user or account name")):
            with self.subTest(kind=kind):
                (self.repo / "note").write_text(text + "\n")
                self.assert_refused(f"note:1: {kind}")

    def test_noreply_address_and_declared_repository_may_name_the_account(self):
        repository = "https://github.com/zzaccount/tool"
        (self.repo / "pyproject.toml").write_text(f'[project]\nname = "tool"\nurls.Repository = "{repository}"\n')
        (self.repo / "note").write_text(f"git clone {repository}\n1+zzaccount@users.noreply.github.com\n")
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        (self.repo / "note").write_text(f"{repository}-private\n")
        self.assert_refused("note:1: user or account name")

    def test_local_pattern_file(self):
        (self.repo / ".gitignore").write_text(".check_public.local\n")
        (self.repo / ".check_public.local").write_text("secretproject\n")
        (self.repo / "note").write_text("about SecretProject\n")
        self.assert_refused("note:1: user or account name")

    def test_leak_removed_from_the_tree_stays_in_history(self):
        (self.repo / "note").write_text(PERSONAL_PATH + "\n")
        self.commit("add")
        (self.repo / "note").unlink()
        self.commit("remove")
        self.assert_refused("git history:")

    def test_missing_license(self):
        (self.repo / "LICENSE").unlink()
        self.assert_refused("LICENSE: missing")


if __name__ == "__main__":
    unittest.main()
