import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "src" / "agent_guardrails" / "wait_stable.py"


class AttendreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def lancer(self, *args):
        return subprocess.run([sys.executable, str(SCRIPT), *map(str, args)],
                              capture_output=True, text=True)

    def assert_expiration(self, result, paths):
        self.assertEqual(result.returncode, 124)
        self.assertEqual(result.stdout, "")
        self.assertEqual(len(result.stderr.splitlines()), 1)
        self.assertTrue(result.stderr.startswith("timed out:"))
        self.assertEqual(result.stderr.rstrip("\n"), "timed out: " + ", ".join(map(str, paths)))

    def test_fichiers_deja_stables(self):
        files = [self.root / "a", self.root / "b"]
        for path, content in zip(files, (b"alpha", b"beta")):
            path.write_bytes(content)
        result = self.lancer("--stable", ".3", "--interval", ".02", *files)
        expected = "".join(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p}\n" for p in files)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, expected, ""))

    def test_creation_pendant_attente(self):
        path = self.root / "new"
        events = {}
        def writer():
            time.sleep(.15)
            events["created"] = time.monotonic()
            path.write_text("x")
        thread = threading.Thread(target=writer)
        start = time.monotonic(); thread.start()
        result = self.lancer("--stable", ".3", "--interval", ".02", "--timeout", "2", path)
        thread.join()
        self.assertEqual(result.returncode, 0)
        self.assertGreaterEqual(time.monotonic() - start, events["created"] - start + .3)

    def test_reecrit_puis_laisse(self):
        path = self.root / "f"; events = []
        def writer():
            for content in ("a", "b", "c"):
                path.write_text(content); time.sleep(.12)
            path.write_text("final"); events.append(time.monotonic())
        thread = threading.Thread(target=writer); start = time.monotonic(); thread.start()
        result = self.lancer("--stable", ".3", "--interval", ".02", "--timeout", "2", path)
        thread.join()
        self.assertEqual(result.returncode, 0)
        self.assertGreaterEqual(time.monotonic() - start, events[0] - start + .3)

    def test_reecriture_identique_ne_reinitialise_pas(self):
        path = self.root / "f"; path.write_text("same")
        process = subprocess.Popen([sys.executable, str(SCRIPT), "--stable", "1", "--timeout", "1.5", "--interval", ".02", str(path)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        def writer():
            time.sleep(.8); path.write_text("same")
        thread = threading.Thread(target=writer); start = time.monotonic(); thread.start()
        stdout, stderr = process.communicate(); thread.join()
        self.assertEqual((process.returncode, stderr), (0, ""))
        self.assertGreaterEqual(time.monotonic() - start, 1)
        self.assertIn(hashlib.sha256(b"same").hexdigest(), stdout)

    def test_delai_inferieur_stabilite(self):
        path = self.root / "f"; path.write_text("x")
        self.assert_expiration(self.lancer("--stable", ".5", "--timeout", ".15", "--interval", ".02", path), [path])

    def test_jamais_cree(self):
        path = self.root / "missing"
        self.assert_expiration(self.lancer("--stable", ".1", "--timeout", ".1", "--interval", ".02", path), [path])

    def test_modifie_jusqua_delai(self):
        path = self.root / "f"; path.write_text("x"); stop = threading.Event()
        def writer():
            index = 0
            while not stop.is_set():
                path.write_text(str(index)); index += 1; time.sleep(.04)
        thread = threading.Thread(target=writer); thread.start()
        try:
            result = self.lancer("--stable", ".15", "--timeout", ".4", "--interval", ".02", path)
        finally:
            stop.set(); thread.join()
        self.assert_expiration(result, [path])

    def test_erreurs_usage(self):
        cases = [(), ("--stable", "nan", "x"), ("--stable", "inf", "x"), ("--stable", "-inf", "x"),
                 ("--stable", "0", "x"), ("--stable", "-1", "x"), ("--stable", "oops", "x"),
                 ("--timeout", "nan", "x"), ("--timeout", "inf", "x"), ("--timeout", "-inf", "x"),
                 ("--timeout", "0", "x"), ("--timeout", "-1", "x"), ("--timeout", "oops", "x"),
                 ("--interval", "nan", "x"), ("--interval", "inf", "x"), ("--interval", "-inf", "x"),
                 ("--interval", "0", "x"), ("--interval", "-1", "x"), ("--interval", "oops", "x"),
                 ("ligne\nbrisée",)]
        for args in cases:
            with self.subTest(args=args):
                result = self.lancer(*args)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, "")
                self.assertEqual(len(result.stderr.splitlines()), 1)

    def test_repertoire(self):
        result = self.lancer("--stable", ".1", self.root)
        self.assertEqual(result.returncode, 2); self.assertEqual(result.stdout, "")
        self.assertEqual(len(result.stderr.splitlines()), 1)

    def test_priorite_stabilite_sur_expiration(self):
        path = self.root / "f"; path.write_text("stable")
        result = self.lancer("--stable", ".1", "--timeout", ".1", "--interval", ".02", path)
        expected = f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path}\n"
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, expected)
        self.assertEqual(result.stderr, "")

    def test_expiration_ne_liste_que_non_stables(self):
        stable = self.root / "stable"; stable.write_text("unchanged")
        missing = self.root / "missing"
        changing = self.root / "changing"; changing.write_text("initial")
        stop = threading.Event()
        def writer():
            index = 0
            while not stop.is_set():
                changing.write_text(f"change-{index}"); index += 1
                time.sleep(.05)
        thread = threading.Thread(target=writer); thread.start()
        try:
            result = self.lancer("--stable", ".3", "--timeout", ".7", "--interval", ".05", stable, missing, changing)
        finally:
            stop.set(); thread.join()
        self.assert_expiration(result, [missing, changing])

    def test_pas_extrapolation_avant_echeance(self):
        path = self.root / "f"; path.write_text("old")
        process = subprocess.Popen([sys.executable, str(SCRIPT), "--stable", ".2", "--timeout", ".3", "--interval", ".3", str(path)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        def writer():
            time.sleep(.15); path.write_text("new")
        thread = threading.Thread(target=writer); thread.start()
        stdout, stderr = process.communicate(); thread.join()
        result = subprocess.CompletedProcess(process.args, process.returncode, stdout, stderr)
        self.assert_expiration(result, [path])

    def test_fichier_illisible(self):
        if os.name == "nt" or os.geteuid() == 0:
            self.skipTest("permissions de fichier non applicables sous root ou Windows")
        path = self.root / "private"; path.write_text("x"); path.chmod(0)
        result = self.lancer("--stable", ".1", "--timeout", ".5", path)
        self.assertEqual(result.returncode, 2); self.assertEqual(result.stdout, "")
        self.assertEqual(len(result.stderr.splitlines()), 1)


if __name__ == "__main__":
    unittest.main()
