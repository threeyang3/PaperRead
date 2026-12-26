"""Two PaperFlow writers against one synthetic journal and an offline queue."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile
from threading import Barrier
from unittest import TestCase
from unittest.mock import patch

from mcp.server import MCPServer

import notes_tools
import test_notes_tools as fixture


class SharedWriter(TestCase):
    receipt = fixture.ToolsTests.receipt

    def setUp(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.base, self.auth = tmp / "main", tmp / "gemini"
        self.outbox, self.receipts = self.base / "outbox", tmp / "receipts"
        for path in (self.base, self.auth, self.outbox, self.receipts):
            path.mkdir()
        self.store = fixture.FakeStore()
        self.main = notes_tools.Records(self.store, self.base, self.receipts)
        self.gemini = notes_tools.register(
            MCPServer("test", subscriptions=False), self.store, self.base, self.receipts,
            plans_root=self.auth,
        )

    def test_previews_and_replay_are_isolated_but_records_are_shared(self):
        self.assertEqual(self.main.plans, self.base / "plans")
        self.assertEqual(self.gemini.plans, self.auth / "plans")
        for writer, other, prefix in (
            (self.main, self.gemini, "plan:"),
            (self.gemini, self.main, "gemini-plan:"),
        ):
            token = writer.prepare(**fixture.CREATE)["plan_id"]
            with self.assertRaisesRegex(ValueError, "Preview expired or not found"):
                other.submit(token)
            row = writer.submit(token)
            self.assertEqual(other.db.revision_record(row["note_id"]), row)
            self.assertEqual(writer.db.submitted_record(prefix + writer._path(token).stem), row)
            with self.assertRaisesRegex(ValueError, "Preview expired or not found"):
                other.submit(token)
            self.assertEqual(writer.submit(token), row)
        self.assertEqual(self.main.db.search()["total"], 2)

    def race(self, action):
        ready = Barrier(2, timeout=5)

        def run(writer):
            ready.wait()
            return action(writer)

        with ThreadPoolExecutor(max_workers=2) as pool:
            return list(pool.map(run, (self.main, self.gemini)))

    def test_simultaneous_edits_cannot_overwrite_each_other(self):
        row = self.main.submit(self.main.prepare(**fixture.CREATE)["plan_id"])
        self.receipt(row)
        note = row["note_id"]
        plans = {
            writer: writer.prepare(
                mode="replace", text=text, expected_revision=1, note_id=note,
            )["plan_id"]
            for writer, text in ((self.main, "main edit"), (self.gemini, "Gemini edit"))
        }

        def submit(writer):
            try:
                return writer.submit(plans[writer])
            except ValueError as exc:
                self.assertRegex(str(exc), "preceding version|Revision conflict")
                return None

        results = self.race(submit)
        self.assertEqual(results.count(None), 1)
        self.assertIn(self.gemini.db.revision_record(note), results)
        self.assertEqual(self.main.db.history(note)["total"], 2)
        self.assertEqual(len(list(self.outbox.glob("*.json"))), 2)

    def test_simultaneous_retries_replace_a_failed_job_only_once(self):
        row = self.gemini.submit(self.gemini.prepare(**fixture.CREATE)["plan_id"])
        self.receipt(row, success=False)
        with patch("notes_tools._atomic", wraps=notes_tools._atomic) as enqueue:
            self.assertEqual(self.race(lambda w: w.retry(row["note_id"], 1)), [row, row])
        enqueue.assert_called_once_with(self.outbox / fixture.key(row), row, 0o640)
        self.assertEqual(self.main.status(row)["status"], "pending")
