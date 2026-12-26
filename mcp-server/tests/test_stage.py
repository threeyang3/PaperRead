"""Check the public / site-local boundary without accessing a deployment."""

from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class Staging(unittest.TestCase):
    def test_local_render_only(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "stage"

            def run(main, label="node-1"):
                return subprocess.run(
                    [
                        sys.executable,
                        str(ROOT / "ops/stage.py"),
                        str(target),
                        "--main",
                        main,
                        "--gemini",
                        "second.example.net",
                        "--label",
                        label,
                    ],
                    capture_output=True,
                ).returncode

            for bad in (
                "second.example.net",
                "https://example.net",
                "site.example\nadd",
                "*.example.net",
                "127.0.0.1",
                "a..example",
                "localhost:80",
            ):
                self.assertNotEqual(run(bad), 0)
                self.assertFalse(target.exists())

            self.assertNotEqual(run("first.example.net", "<script>"), 0)
            self.assertEqual(run("first.example.net"), 0)
            self.assertNotEqual(run("first.example.net"), 0)
            self.assertEqual(
                {p.name for p in (target / "src").glob("*")},
                {p.name for p in (ROOT / "src").glob("*.py")},
            )
            owner = (target / "src/owner_oauth.py").read_text(encoding="utf-8")
            self.assertIn("请在 node-1 上", owner)
            for template, host in (
                ("records", "first.example.net"),
                ("gemini", "second.example.net"),
            ):
                proxy = target / f"ops/paperflow-{template}.caddy"
                self.assertIn(host, owner)
                self.assertIn("header_up Host " + host, proxy.read_text(encoding="utf-8"))
            self.assertEqual(len([p for p in target.rglob("*") if p.is_file()]), 18)
