"""Offline public-reply queue and publication tests. All Git operations use local files."""

import hashlib
import importlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src/paperflow"), str(ROOT / "mcp-server/src")]
archive_edit = importlib.import_module("archive_edit")
publisher = importlib.import_module("publisher")
turns = importlib.import_module("turns")

EXAMPLE = {
    "id": "a" * 64,
    "source_version": 1,
    "pdf_sha256": "b" * 64,
    "paper_uid": "arxiv:2601.01234",
    "provider": "chatgpt-web",
    "model": "Test",
    "local_date": "2026-12-26",
    "section": "method",
    "question": "如何验证？",
    "answer": "请检查测量误差。https://arxiv.org/abs/2601.01234",
}
REAL_RUN = subprocess.run


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.state = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        for name in ("outbox", "receipts", "publisher"):
            (self.state / name).mkdir()
        self.job = self.state / "outbox" / (EXAMPLE["id"] + ".json")

    def submit(self, **changes):
        return turns.handle({"op": "publish", "turn": {**EXAMPLE, **changes}}, self.state)

    def test_reject_unsafe_before_spool(self):
        for changes in (
            {"extra": "unexpected"},
            {"id": "../escape"},
            {"model": "credential\n"},
            {"answer": "Bearer " + "a" * 16},
            {"answer": "access_token: private"},
            {"answer": "file:///home/example/private.pdf"},
            {"paper_uid": "local:private"},
            {"question": "USER_NOTES_START"},
            {"answer": "![private](private.png)"},
            {"answer": "https://example.org/file?sig=private"},
            {"question": "<!-- paperflow-turn:override -->"},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.submit(**changes)
        self.assertFalse(list(self.job.parent.iterdir()))

    def test_idempotent_receipt_and_replay(self):
        first = self.submit()
        self.assertEqual(first["status"], "queued")
        self.assertEqual(first, self.submit())
        self.assertEqual(self.job.stat().st_mode & 0o777, 0o640)
        with self.assertRaises(ValueError):
            self.submit(answer="changed")
        with (
            patch.object(turns, "_publish", return_value="a" * 40) as worker,
            patch.object(Path, "touch"),
        ):
            turns.scan(self.state)
            turns.scan(self.state)
            worker.assert_called_once()
        reply = turns.handle(
            {"op": "receipt", "id": first["id"], "sha256": first["sha256"]}, self.state
        )
        self.assertEqual(reply["status"], "published")
        self.assertEqual(reply["commit"], "a" * 40)
        self.assertEqual(reply, self.submit())
        self.assertFalse(self.job.exists())
        with self.assertRaises(ValueError):
            self.submit(answer="changed")

    def test_symlink_and_bounded_failure(self):
        self.job.symlink_to(self.state / "missing")
        with patch.object(turns, "_publish") as worker:
            turns.scan(self.state)
            worker.assert_not_called()
        self.job.unlink()
        self.submit()
        with patch.object(turns, "_publish", side_effect=ValueError("private")) as worker:
            turns.scan(self.state)
            turns.scan(self.state)
            with patch.object(turns.time, "time", return_value=10**12):
                turns.scan(self.state)
                turns.scan(self.state)
            self.assertEqual(worker.call_count, 2)
        self.assertEqual(self.submit()["status"], "failed")
        self.assertNotIn("private", (self.state / "receipts" / self.job.name).read_text())


def _build(repo):
    """Synthetic fixture with canonical Markdown and both indexes."""
    notes = repo / "papers/test/notes"
    paper = {
        "paper_uid": EXAMPLE["paper_uid"],
        "title": "Fixture",
        "year": 2026,
        "metadata_path": "papers/test/metadata.json",
        "notes": [],
    }
    rows = []
    for path in sorted(notes.rglob("*.md")):
        name = path.relative_to(repo).as_posix()
        paper["notes"].append(name)
        rows.append(
            {
                "paper_uid": paper["paper_uid"],
                "path": name,
                "kind": "discussion" if path.name == "dialogue.md" else "reading-note",
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                "provider": None,
                "model": None,
                "analyzed_at": None,
                "source_version": None,
                "pdf_sha256": None,
                "sections": [{"heading": path.stem, "text": path.read_text()}],
            }
        )
    return ({"schema_version": 1, "papers": [paper]}, {"schema_version": 1, "entries": rows})


class GitTests(unittest.TestCase):
    def test_two_projections_without_empty_commits_or_foreign_edits(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        home, seed, remote = (base / name for name in ("home", "seed", "origin.git"))
        for path in (home, seed, remote):
            path.mkdir()

        def git(directory, *args):
            return REAL_RUN(
                [
                    "/usr/bin/git",
                    "-c",
                    "core.hooksPath=/dev/null",
                    "-c",
                    "user.name=Test",
                    "-c",
                    "user.email=test@example.invalid",
                    *args,
                ],
                cwd=directory,
                check=True,
                capture_output=True,
                env={
                    "GIT_CONFIG_NOSYSTEM": "1",
                    "GIT_CONFIG_GLOBAL": "/dev/null",
                    "GIT_ALLOW_PROTOCOL": "file",
                    "PATH": "/usr/bin:/bin",
                },
            ).stdout

        git(remote, "init", "--bare", "-b", "main", "--template=")
        git(seed, "init", "-b", "main", "--template=")
        note = seed / "papers/test/notes/explainer.zh-CN.md"
        note.parent.mkdir(parents=True)
        note.write_text("MCP entry must remain unchanged\n")
        (note.parent.parent / "metadata.json").write_text("{}")
        for name, data in archive_edit._indexes(_build, seed)[0].items():
            (seed / name).write_bytes(data)
        git(seed, "add", ".")
        git(seed, "commit", "-m", "seed")
        git(seed, "push", str(remote), "main")

        def local(args, **kwargs):
            self.assertEqual(args[0], "/usr/bin/git")
            self.assertEqual(kwargs["env"]["GIT_ALLOW_PROTOCOL"], "ssh")
            kwargs["env"]["GIT_ALLOW_PROTOCOL"] = "file"
            return REAL_RUN(args, **kwargs)

        self.enterContext(patch.object(subprocess, "run", local))
        self.enterContext(patch.object(publisher, "REMOTE", str(remote)))
        self.enterContext(patch.dict(os.environ, {"GIT_SSH_COMMAND": "/usr/bin/false"}))
        self.enterContext(patch.object(archive_edit, "_trusted_builder", return_value=_build))
        with self.assertRaises(ValueError):
            turns._publish(home, EXAMPLE)  # workflow guard
        self.enterContext(patch.object(publisher, "REVIEWED_CI", b""))
        with self.assertRaises(ValueError):
            turns._publish(home, {**EXAMPLE, "paper_uid": "arxiv:1234.01234"})
        target = turns._publish(home, EXAMPLE)
        self.assertEqual(turns._publish(home, EXAMPLE), target)
        self.assertEqual(git(remote, "rev-list", "--count", "main").strip(), b"2")
        for name in ("explainer.zh-CN.md", "dialogue.md"):
            text = git(remote, "show", "main:papers/test/notes/" + name).decode()
            self.assertEqual(text.count(EXAMPLE["answer"]), 1)
            self.assertEqual(text.count("paperflow-turn:" + EXAMPLE["id"]), 1)
        self.assertIn(
            "MCP entry must remain unchanged",
            git(remote, "show", "main:papers/test/notes/explainer.zh-CN.md").decode(),
        )
        version = {**EXAMPLE, "pdf_sha256": "c" * 64, "id": "d" * 64}
        (note.parent.parent / "metadata.json").write_text(
            json.dumps({"source_pdf_sha256": EXAMPLE["pdf_sha256"]})
        )
        self.assertIn(
            "papers/test/notes/gpt-pro/v1-" + "c" * 16 + "/dialogue.md",
            turns._materialize(seed, version),
        )


if __name__ == "__main__":
    unittest.main()
