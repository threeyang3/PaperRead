"""Reconciliation and retries with synthetic public jobs and an isolated journal."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager, redirect_stdout
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

import test_turns as fixture
import bridge
import journal_health
import planner
import turns


class ReplyRecovery(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.state = self.root / "turns"
        for name in ("publisher", "receipts", "outbox"):
            (self.state / name).mkdir(parents=True)
        self.job = self.state / "outbox" / (fixture.EXAMPLE["id"] + ".json")
        self.receipt = self.state / "receipts" / self.job.name
        self.enterContext(patch.object(Path, "touch"))
        self.enterContext(redirect_stdout(io.StringIO()))

    def send(self, op, **changes):
        return bridge.process({"op": op, "turn": {**fixture.EXAMPLE, **changes}}, self.root)

    def poll(self, first):
        return bridge.process(
            {"op": "receipt", "id": first["id"], "sha256": first["sha256"]}, self.root
        )

    def terminal_failure(self):
        with patch.object(turns, "_publish", side_effect=RuntimeError("unreleased")) as worker:
            turns.scan(self.state)
            turns.scan(self.state)
            with patch.object(turns.time, "time", return_value=10**12):
                turns.scan(self.state)
                turns.scan(self.state)
            self.assertEqual(worker.call_count, 2)
        self.assertNotIn("unreleased", self.receipt.read_text())

    def test_failed_retry_uses_original_identity_and_fingerprint(self):
        self.assertEqual(self.send("retry")["status"], "missing")
        self.assertFalse(self.job.exists())
        first = self.send("publish")
        self.terminal_failure()
        self.assertEqual(self.poll(first)["status"], "failed")
        self.assertFalse(self.job.exists())
        self.assertEqual(self.send("publish")["status"], "failed")
        with self.assertRaises(ValueError):
            self.send("retry", answer="changed")
        self.assertFalse(self.job.exists())
        self.assertEqual(self.send("retry"), first)
        self.assertEqual(self.poll(first), first)
        initial = self.job.stat().st_ino
        self.assertEqual(self.send("retry"), first)
        self.assertEqual(initial, self.job.stat().st_ino)
        self.terminal_failure()
        self.assertEqual(self.poll(first)["status"], "failed")
        self.assertEqual(self.send("retry"), first)
        with patch.object(turns, "_publish", return_value="b" * 40) as publisher:
            turns.scan(self.state)
            turns.scan(self.state)
            publisher.assert_called_once_with(self.state / "publisher", fixture.EXAMPLE)
        self.assertEqual(self.poll(first)["status"], "published")
        self.assertFalse(self.job.exists())
        self.assertEqual(self.send("retry")["status"], "published")

    def test_bad_receipt_is_frozen_and_other_jobs_run(self):
        self.send("publish")
        self.receipt.write_bytes(b"{")
        self.send("publish", id="e" * 64)
        with patch.object(turns, "_publish", return_value="a" * 40) as publisher:
            turns.scan(self.state)
            publisher.assert_called_once()
            self.assertEqual(publisher.call_args.args[1]["id"], "e" * 64)
        self.assertEqual(self.receipt.read_bytes(), b"{")
        self.assertTrue(self.job.exists())

    def test_old_receipt_and_full_queue_cleanup(self):
        first = self.send("publish")
        self.receipt.write_text(json.dumps({**first, "status": "failed"}))
        # 127 additional active jobs leave no slots until the failed body is reclaimed.
        for i in range(127):
            (self.job.parent / f"{i:064x}.json").write_bytes(b"{}")
        self.send("publish", id="b" * 64)
        self.assertFalse(self.job.exists())
        self.assertEqual(self.poll(first)["status"], "failed")
        with self.assertRaises(ValueError):
            self.send("retry")
        (self.job.parent / f"{0:064x}.json").unlink()
        self.assertEqual(self.send("retry"), first)
        with patch.object(turns, "_publish", return_value="b" * 40) as worker:
            turns.scan(self.state)
            worker.assert_called_once()


class DualPublication(unittest.TestCase):
    """Race real publisher workers against a shared, synthetic file-only Git main."""

    def git(self, folder, *args):
        return fixture.REAL_RUN(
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
            cwd=folder,
            env={
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_CONFIG_GLOBAL": "/dev/null",
                "GIT_ALLOW_PROTOCOL": "file",
                "PATH": "/usr/bin:/bin",
            },
            capture_output=True,
            check=True,
        ).stdout

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.cloud = self.root / "turns"
        self.home = self.root / "mcp"
        self.outbox = self.root / "outbox"
        self.remote = self.root / "remote.git"
        seed = self.root / "seed"
        for folder in (
            self.cloud / "publisher",
            self.cloud / "receipts",
            self.cloud / "outbox",
            self.home / "receipts",
            self.outbox,
            self.root / "public",
            self.root / "clients",
            seed,
            self.remote,
        ):
            folder.mkdir(parents=True)
        self.git(self.remote, "init", "--bare", "-b", "main", "--template=")
        self.git(seed, "init", "-b", "main", "--template=")
        note = seed / "papers/test/notes/explainer.zh-CN.md"
        note.parent.mkdir(parents=True)
        note.write_text("# Original public content\n")
        (note.parent.parent / "metadata.json").write_text("{}")

        def build(tree):
            catalog, analysis = fixture._build(tree)
            catalog["papers"][0]["pdf_state"] = "link-only"
            return catalog, analysis

        for name, data in fixture.archive_edit._indexes(build, seed)[0].items():
            (seed / name).write_bytes(data)
        self.git(seed, "add", ".")
        self.git(seed, "commit", "-m", "synthetic seed")
        self.git(seed, "push", str(self.remote), "main")

        self.pub = fixture.publisher
        self.enterContext(patch.object(self.pub, "HOME", self.home))
        self.enterContext(patch.object(self.pub, "CLOUD_HOME", self.cloud / "publisher"))
        self.enterContext(patch.object(self.pub, "REMOTE", str(self.remote)))
        self.enterContext(patch.object(self.pub, "REVIEWED_CI", b""))
        self.enterContext(
            patch.object(fixture.archive_edit, "_trusted_builder", return_value=build)
        )
        self.enterContext(patch.dict(os.environ, {"GIT_SSH_COMMAND": "/usr/bin/false"}))

        def file_only(args, **kwargs):
            self.assertEqual(args[0], "/usr/bin/git")
            self.assertTrue(Path(kwargs["cwd"]).is_relative_to(self.root))
            kwargs["env"]["GIT_ALLOW_PROTOCOL"] = "file"
            return fixture.REAL_RUN(args, **kwargs)

        self.enterContext(patch.object(subprocess, "run", file_only))
        self.logs = self.enterContext(redirect_stdout(io.StringIO()))
        self.refreshes = []

        def notify(path):
            # Redirect the oneshot worker's absolute refresh path in this test.
            self.assertIn(path, (self.home / "refresh", Path("/var/lib/paperflow-publish/refresh")))
            self.refreshes.append(path)
            (self.home / "refresh").write_bytes(b"")

        self.enterContext(patch.object(Path, "touch", notify))
        with self.pub.repository_lock(self.home):
            pass  # Same provisioning as the MCP publisher on startup.

    def test_concurrent_writes_replay_snapshot_and_privacy(self):
        private = "private-journal-canary"
        (self.home / "private-fixture").write_text(private)
        record = {
            "note_id": "e" * 32,
            "revision": 1,
            "kind": "analysis",
            "title": "Synthetic review",
            "paper_uid": fixture.EXAMPLE["paper_uid"],
            "text": "Approved MCP sentence",
            "created_at": "2026-12-26T04:00:00+00:00",
        }
        job = record["note_id"] + "-1.json"
        (self.outbox / job).write_text(json.dumps(record))
        payload = dict(op="publish", turn=fixture.EXAMPLE)
        with self.assertRaises(ValueError):
            bridge.process(
                {**payload, "turn": {**payload["turn"], "personal_note": private}}, self.root
            )
        first = bridge.process(payload, self.root)
        self.assertEqual(first["status"], "queued")
        sync = threading.Barrier(2)
        original = self.pub.repository_lock

        @contextmanager
        def arrive(home):
            sync.wait(timeout=8)
            with original(home):
                yield

        with (
            patch.object(self.pub, "repository_lock", arrive),
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            mcp = pool.submit(self.pub.scan, self.home, self.outbox)
            desktop = pool.submit(turns.scan, self.cloud)
            mcp.result(timeout=60)
            desktop.result(timeout=60)

        ack = json.loads((self.home / "receipts" / job).read_bytes())
        self.assertEqual(ack["status"], "published")
        poll = dict(op="receipt", id=first["id"], sha256=first["sha256"])
        reply = bridge.process(poll, self.root)
        self.assertEqual(reply["status"], "published")
        self.assertEqual(len(self.refreshes), 2)
        self.assertNotEqual(ack["commit"], reply["commit"])
        self.assertFalse((self.cloud / "outbox" / (first["id"] + ".json")).exists())
        self.assertEqual(bridge.process(payload, self.root), reply)
        self.assertEqual(bridge.process(poll, self.root), reply)
        self.pub.scan(self.home, self.outbox)
        turns.scan(self.cloud)
        self.assertEqual(len(self.refreshes), 2)
        history = self.git(self.remote, "rev-list", "main").decode().splitlines()
        self.assertEqual(len(history), 3)
        self.assertEqual(set(history[:2]), {ack["commit"], reply["commit"]})
        primary = self.git(
            self.remote, "show", "main:papers/test/notes/explainer.zh-CN.md"
        ).decode()
        dialogue = self.git(self.remote, "show", "main:papers/test/notes/dialogue.md").decode()
        for text in ("Original public content", record["text"], fixture.EXAMPLE["answer"]):
            self.assertEqual(primary.count(text), 1)
        self.assertEqual(dialogue.count(fixture.EXAMPLE["answer"]), 1)

        # Both snapshot consumers fetch the *same local revision* after the two events.
        tip = history[0]
        public_index = self.root / "snapshot.json"
        snap = planner.snapshot

        def fetch(host, path, _limit):
            if host == snap.API:
                self.assertIn("/git/trees/" + tip, path)
                folder = self.git(self.remote, "rev-parse", tip + ":papers/test").decode().strip()
                return {
                    "truncated": False,
                    "tree": [{"path": "papers/test", "type": "tree", "sha": folder}],
                }
            self.assertEqual(host, snap.RAW)
            self.assertTrue(path.startswith("/" + snap.REPO + "/" + tip + "/"))
            name = path.rsplit("/", 1)[1]
            self.assertIn(name, ("catalog.json", "analysis-index.json"))
            return json.loads(self.git(self.remote, "show", tip + ":" + name))

        with patch.object(snap, "_revision", return_value=tip), patch.object(snap, "_get", fetch):
            snap.update(public_index, live_main=True)
            plan = planner.refresh(self.root / "public")
        contents = snap.read_snapshot(public_index)
        self.assertEqual(contents["revision"], plan["revision"])
        self.assertEqual(plan["revision"], tip)
        self.assertTrue(plan["jobs"][0]["priority"])
        self.assertIn(record["text"], json.dumps(contents))
        self.assertIn(fixture.EXAMPLE["answer"], json.dumps(contents, ensure_ascii=False))
        before = public_index.read_bytes()
        with (
            patch.object(snap, "_revision", return_value="f" * 40),
            patch.object(snap, "_get", side_effect=TimeoutError),
            self.assertRaises(TimeoutError),
        ):
            snap.update(public_index, live_main=True)
        self.assertEqual(public_index.read_bytes(), before)
        sync_reply = bridge.process(dict(op="sync", client="a" * 32, done=[], paused=[]), self.root)
        self.assertEqual(sync_reply["revision"], tip)
        housekeeping = (
            json.dumps([ack, reply, sync_reply], ensure_ascii=False) + self.logs.getvalue()
        )
        for text in (
            private,
            record["text"],
            fixture.EXAMPLE["question"],
            fixture.EXAMPLE["answer"],
            str(self.root),
        ):
            self.assertNotIn(text, housekeeping)
        self.assertNotIn(private, primary + dialogue + before.decode())


class JournalCheck(unittest.TestCase):
    def test_missing_and_broken_delivery_is_observable_without_mutation(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        out, receipts = base / "outbox", base / "receipts"
        out.mkdir()
        receipts.mkdir()
        (base / ".submission.lock").touch()
        db_path = base / "notes.sqlite3"
        with closing(sqlite3.connect(db_path)) as db:
            db.execute("CREATE TABLE journal (note_id TEXT, revision INTEGER)")
            db.executemany("INSERT INTO journal VALUES (?,1)", [(x * 32,) for x in "abcdef"])
            db.commit()
        for x in "abcd":
            (out / (x * 32 + "-1.json")).write_bytes(b"{}")
        old = out / ("b" * 32 + "-1.json")
        os.utime(old, (1, 1))
        st = (out / ("c" * 32 + "-1.json")).stat()
        failed = {
            "note_id": "c" * 32,
            "status": "failed",
            "revision": 1,
            "_job": f"{st.st_ino}:{st.st_size}:{st.st_mtime_ns}:{st.st_ctime_ns}",
        }
        (receipts / ("c" * 32 + "-1.json")).write_text(json.dumps(failed))
        (receipts / ("d" * 32 + "-1.json")).write_bytes(b"{")
        (receipts / ("e" * 32 + "-1.json")).write_text(
            json.dumps(
                {"note_id": "e" * 32, "revision": 1, "status": "published", "commit": "f" * 40}
            )
        )

        def snapshot():
            return {p: p.read_bytes() for p in base.rglob("*") if p.is_file()}

        before = snapshot()
        self.assertEqual(
            journal_health.check(base, receipts),
            {
                "invalid": 1,
                "published": 1,
                "failed": 1,
                "pending": 1,
                "stalled": 1,
                "unqueued": 1,
            },
        )
        self.assertEqual(before, snapshot())


class RevisionHealth(unittest.TestCase):
    def test_read_only_snapshot_comparison_discloses_only_commits_and_dates(self):
        from datetime import datetime, timezone
        from revision_health import check

        now = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            plan = Path(tmp) / "plan"
            snapshot = Path(tmp) / "snapshot"
            plan.write_text(json.dumps(dict(revision="1" * 40, checked_at=now.isoformat())))
            snapshot.write_text(
                json.dumps(
                    dict(revision="1" * 40, fetched_at=now.isoformat(), payload="PRIVATE-FIXTURE")
                )
            )
            state = check(plan, snapshot, public="1" * 40, desktop="1" * 40, now=now)
            self.assertTrue(state["ok"])
            self.assertNotIn("PRIVATE-FIXTURE", str(state))
            snapshot.write_text(
                json.dumps(dict(revision="2" * 40, fetched_at="2025-12-31T00:00:00Z"))
            )
            result = check(plan, snapshot, public="1" * 40, desktop="3" * 40, now=now)
            self.assertEqual(
                set(result["issues"]),
                {
                    "desktop-differs-from-github",
                    "mcp-differs-from-github",
                    "mcp-clock-or-freshness",
                },
            )
            self.assertIn("revision-mismatch", check(plan, snapshot, now=now)["issues"])
            snapshot.write_text("PRIVATE-FIXTURE")
            broken = check(plan, snapshot, now=now)
            self.assertEqual(broken["issues"], ["mcp-unavailable"])
            self.assertNotIn("PRIVATE-FIXTURE", str(broken))


if __name__ == "__main__":
    unittest.main()
