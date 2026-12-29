"""The Mac launcher: npm's own edits never block an update, and a refused update is said out loud. Local git only."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

LAUNCHER = Path(__file__).resolve().parents[2] / "Buka LP Terminal.command"
LOCK = "old/executor/package-lock.json"


class Launcher(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.src, self.mac, self.bin = (self.root / n for n in ("src", "mac", "bin"))
        self.bin.mkdir()
        for name, body in {"scutil": "echo mac", "lsof": "exit 1", "open": "exit 0", "sleep": "exit 0", "npm": "exit 0",
                           "node": "exit 0", "caffeinate": 'printf "NOTE=%s\\n" "$LP_UPDATE_NOTE"; echo "RUN $*"'}.items():
            f = self.bin / name
            f.write_text(f"#!/bin/bash\n{body}\n")
            f.chmod(0o755)
        self.src.mkdir()
        self.git(self.src, "init", "-q", "-b", "main")
        self.put(self.src, {LAUNCHER.name: LAUNCHER.read_text(), LOCK: "{1}\n", "app.py": "old\n"})
        (self.src / LAUNCHER.name).chmod(0o755)
        self.commit("one")
        subprocess.run(["git", "clone", "-q", str(self.src), str(self.mac)], check=True, capture_output=True)
        (self.mac / ".env").write_text("X=1\n")
        # the version that moves the lock file, as the Solana engine did
        (self.src / "new").mkdir()
        self.git(self.src, "mv", LOCK, "new/package-lock.json")
        self.put(self.src, {"app.py": "new\n"})
        self.commit("two")

    def git(self, at, *args):
        return subprocess.run(["git", "-C", str(at), "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                              check=True, capture_output=True, text=True).stdout.strip()

    def put(self, at, files):
        for name, text in files.items():
            (at / name).parent.mkdir(parents=True, exist_ok=True)
            (at / name).write_text(text)

    def commit(self, msg):
        self.git(self.src, "add", "-A")
        self.git(self.src, "commit", "-qm", msg)

    def launch(self):
        res = subprocess.run(["bash", str(self.mac / LAUNCHER.name)], capture_output=True, text=True, timeout=30,
                             env={**os.environ, "PATH": f"{self.bin}:{os.environ['PATH']}"})
        self.assertIn("RUN -i python3 -m lp_terminal web", res.stdout, res.stderr)     # the app always starts
        return res.stdout, (self.mac / "app.py").read_text().strip()

    def test_a_clean_copy_updates(self):
        out, app = self.launch()
        self.assertEqual(app, "new")
        self.assertIn("NOTE=\n", out)

    def test_a_lock_file_npm_rewrote_does_not_block_the_update(self):
        self.put(self.mac, {LOCK: "{npm}\n"})
        out, app = self.launch()
        self.assertEqual(app, "new")
        self.assertIn("NOTE=\n", out)

    def test_an_edit_of_the_owner_is_kept_and_named(self):
        self.put(self.mac, {"app.py": "mine\n"})
        out, app = self.launch()
        self.assertEqual(app, "mine")
        self.assertIn("NOTE=Update gagal, ini masih versi lama. Ada file yang berubah di Mac: app.py", out)

    def test_no_connection_is_said(self):
        self.git(self.mac, "remote", "set-url", "origin", str(self.root / "gone"))
        out, app = self.launch()
        self.assertEqual(app, "old")
        self.assertIn("NOTE=Update gagal: nggak bisa ambil versi terbaru", out)


if __name__ == "__main__":
    unittest.main()
