"""Offline integration. File transport only. No remotes outside the test fixture."""

import contextlib
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import publisher as pub

NOTE_ID = "3a" * 16
PATH = "papers/test/notes/dialogue.md"
CI = ".github/workflows/archive-pdfs.yml"
REAL_RUN = subprocess.run


def local_git(cwd, *args):
    return REAL_RUN(
        [
            "/usr/bin/git",
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "user.email=test@example.invalid",
            "-c",
            "user.name=Test",
            *args,
        ],
        cwd=cwd,
        check=True,
        capture_output=True,
        env={
            "PATH": "/usr/bin:/bin",
            "GIT_ALLOW_PROTOCOL": "file",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": "/dev/null",
        },
    ).stdout


def fake_edit(work, record, builder):
    path = work / PATH
    content = record["text"]
    changed = content != path.read_text()
    if changed:
        path.write_text(content)
        (work / "analysis-index.json").write_text(json.dumps([content]))
    return {
        "path": PATH,
        "paths": [PATH, "analysis-index.json"] if changed else [],
        "unchanged": not changed,
        "anchor": "paperflow-mcp-" + NOTE_ID,
    }


class PublisherTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.home, self.box, self.origin, self.seed = [base / n for n in ("home", "outbox", "remote", "seed")]
        self.receipts = self.home / "receipts"
        for p in (self.home, self.box, self.origin, self.seed, self.receipts):
            p.mkdir()
        local_git(self.origin, "init", "--bare", "--initial-branch=main", "--template=")
        local_git(self.seed, "init", "--initial-branch=main", "--template=")
        for filename in (CI, PATH, "catalog.json", "analysis-index.json", "README.md"):
            p = self.seed / filename
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("fixture")
        self.push_seed()
        reviewed = self.git("ls-tree", "-rz", "main", "--", ".github/workflows/")
        patches = [
            patch.object(pub, "REMOTE", str(self.origin)),
            patch.object(pub, "REVIEWED_CI", reviewed),
            patch.object(pub, "_apply_record", fake_edit),
            patch.dict(os.environ, {"GIT_SSH_COMMAND": "/usr/bin/false"}),
            patch.object(subprocess, "run", self.run_file_git),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.calls = []

    def run_file_git(self, args, **kwargs):
        self.assertEqual(args[0], "/usr/bin/git")
        self.assertIn("core.hooksPath=/dev/null", args)
        self.assertEqual(kwargs["env"]["GIT_ALLOW_PROTOCOL"], "ssh")
        kwargs["env"]["GIT_ALLOW_PROTOCOL"] = "file"
        self.calls.append(args)
        return REAL_RUN(args, **kwargs)

    def git(self, *args):
        return local_git(self.origin, *args)

    def push_seed(self):
        local_git(self.seed, "add", "--all")
        local_git(self.seed, "commit", "-m", "fixture")
        local_git(self.seed, "push", str(self.origin), "HEAD:main")

    def spool(self, text="new text", rev=1):
        job = f"{NOTE_ID}-{rev}.json"
        temp = self.box / "tmp"
        temp.write_text(json.dumps({"note_id": NOTE_ID, "revision": rev, "kind": "discussion", "text": text}))
        temp.replace(self.box / job)
        return job

    def scan(self):
        with contextlib.redirect_stdout(io.StringIO()) as logs:
            pub.scan(self.home, self.box)
        self.assertNotIn("secret fixture", logs.getvalue())

    def receipt(self, job):
        p = self.receipts / job
        self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o640)
        self.assertNotIn("secret fixture", p.read_text())
        return json.loads(p.read_text())

    def test_publish_then_edit(self):
        a, b = self.spool("first"), self.spool("second", 2)
        self.scan()
        for job in (a, b):
            r = self.receipt(job)
            self.assertEqual(r["status"], "published", r)
            self.assertIn(r["commit"] + "/" + PATH, r["url"])
        self.assertEqual(self.git("rev-list", "--count", "main").strip(), b"3")
        self.assertEqual(self.git("show", "main:" + PATH), b"second")
        self.assertEqual(self.git("log", "-1", "--format=%an").strip(), b"PaperFlow Bot")
        self.assertEqual(self.receipt(b)["commit"], self.git("rev-parse", "main").decode().strip())
        self.assertEqual(len(list(self.box.glob("*.json"))), 2)
        self.spool("different content", 2)
        count = len(self.calls)
        self.scan()
        self.assertEqual(len(self.calls), count)
        self.assertFalse(list(self.home.glob("job-*")))

    def test_no_empty_commit(self):
        job = self.spool("fixture")
        self.scan()
        self.assertEqual(self.receipt(job)["status"], "published")
        self.assertFalse(any("push" in c or "commit-tree" in c for c in self.calls))

    def test_failure_and_explicit_retry(self):
        job = self.spool()
        with patch.object(pub, "_apply_record", side_effect=ValueError("secret fixture")):
            self.scan()
        self.assertEqual(self.receipt(job)["status"], "failed")
        count = len(self.calls)
        self.scan()
        self.assertEqual(len(self.calls), count)
        self.spool()
        self.scan()
        self.assertEqual(self.receipt(job)["status"], "published")

    def test_reject_workflow_change(self):
        (self.seed / CI).write_text("changed")
        self.push_seed()
        job = self.spool()
        self.scan()
        self.assertIn("Workflow", self.receipt(job)["reason"])
        self.assertFalse(any("push" in c for c in self.calls))

    def test_reject_new_workflow(self):
        (self.seed / CI).with_name("new.yml").write_text("changed")
        self.push_seed()
        job = self.spool()
        self.scan()
        self.assertIn("Workflow", self.receipt(job)["reason"])
        self.assertFalse(any("push" in c for c in self.calls))

    def test_unexpected_files(self):
        def unsafe_edit(work, record, builder):
            (work / "README.md").write_text("unexpected")
            return fake_edit(work, record, builder)

        job = self.spool()
        with patch.object(pub, "_apply_record", unsafe_edit):
            self.scan()
        self.assertEqual(self.receipt(job)["status"], "failed")
        self.assertFalse(any("push" in c for c in self.calls))

    def test_concurrent_change(self):
        def race(work, record, builder):
            (self.seed / "README.md").write_text("parallel edit")
            self.push_seed()
            return fake_edit(work, record, builder)

        job = self.spool()
        with patch.object(pub, "_apply_record", race):
            self.scan()
        self.assertIn("main changed", self.receipt(job)["reason"])
        self.assertEqual(self.git("show", "main:README.md"), b"parallel edit")
        self.assertFalse(any("push" in c for c in self.calls))

    def test_reject_links(self):
        (self.seed / "bad-link").symlink_to("README.md")
        self.push_seed()
        job = self.spool()
        self.scan()
        self.assertEqual(self.receipt(job)["status"], "failed")
        self.assertFalse(any("checkout-index" in c for c in self.calls))
        with self.assertRaises(pub.Failure):
            pub._check_tree(b"160000 commit " + b"1" * 40 + b" -\tsubmodule\0")

    def test_bad_spool(self):
        job = self.spool()
        (self.box / job).unlink()
        (self.box / job).symlink_to(self.seed / "README.md")
        self.scan()
        self.assertEqual(self.receipt(job)["status"], "failed")
        self.assertFalse(self.calls)
