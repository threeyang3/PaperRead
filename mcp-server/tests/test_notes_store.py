"""Synthetic tests only. No private database, downloads or network required."""

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from notes_store import NotesStore

UID = "arxiv:1234.56789"
TEXT = "  # 实验\n\n$x+1$ 🧪\n\n"


class JournalTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "journal.sqlite3"
        self.store = NotesStore(self.path)

    def create(self, req="message:1"):
        return self.store.save(
            UID,
            "discussion",
            "π0.5 测试",
            TEXT,
            req,
            question="第一轮？",
            source_entry_id="abc",
            source_revision="a" * 40,
            model="example",
        )

    def test_roundtrip_restart_and_pages(self):
        first = self.create()
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(first["revision"], 1)
        self.assertFalse(first["replayed"])
        self.assertTrue(first["created_at"].endswith("+08:00"))
        store = NotesStore(self.path)
        page = store.get(first["note_id"], limit=6)
        self.assertEqual(page["question"], "第一轮？")
        self.assertEqual(page["source_revision"], "a" * 40)
        rest = store.get(first["note_id"], page["revision"], page["next_offset"])
        self.assertEqual(page["text"] + rest["text"], TEXT)
        self.assertIsNone(rest["next_offset"])
        self.assertEqual(page["chars"], len(TEXT))
        self.assertEqual(store.export(), json.loads(json.dumps(self.store.export())))

    def test_append_replace_restore(self):
        note = self.create()["note_id"]
        tail = "\n## 追问\n下一步"
        self.store.edit(note, 1, "append", tail, "b")
        self.store.edit(note, 2, "replace", "修正", "c", title="新标题", question="")
        recovered = self.store.edit(note, 3, "restore", "", "d", restore_revision=2)
        self.assertEqual((recovered["revision"], recovered["restored_from"]), (4, 2))
        self.assertEqual(self.store.get(note)["text"], TEXT + tail)
        self.assertEqual(self.store.get(note)["title"], "π0.5 测试")
        self.assertEqual(self.store.get(note)["question"], "第一轮？")
        self.assertEqual(self.store.get(note, 3)["title"], "新标题")
        self.assertEqual(self.store.get(note, 3)["question"], "")
        self.assertEqual(self.store.get(note, 1)["text"], TEXT)
        a = self.store.history(note, limit=2)
        b = self.store.history(note, offset=a["next_offset"])
        self.assertEqual([x["revision"] for x in a["items"] + b["items"]], [4, 3, 2, 1])
        self.assertIsNone(b["next_offset"])
        self.assertEqual([x["revision"] for x in self.store.export()["revisions"]], [1, 2, 3, 4])

    def test_query_filters_newest_only(self):
        note = self.create()["note_id"]
        self.store.edit(note, 1, "replace", "Second 50%_", "b")
        self.store.save("another", "analysis", "第二篇", "replacement", "c")
        self.assertEqual(self.store.search(UID, "实验")["total"], 0)
        for q in ("%", "sEcond", "第一轮", "π0.5", "_"):
            self.assertEqual(self.store.search(query=q)["total"], 1)
        self.assertEqual(self.store.search(query="' or 1=1")["total"], 0)
        self.assertEqual(self.store.search(paper_uid="another", query="第一")["total"], 0)
        one = self.store.search(limit=1)
        self.assertEqual(one["total"], 2)
        self.assertEqual(self.store.search(offset=one["next_offset"])["items"][0]["note_id"], note)

    def test_idempotent_after_later_revision(self):
        note = self.create()["note_id"]
        args = (note, 1, "append", "答", "turn-2")
        saved = self.store.edit(*args)
        self.store.edit(note, 2, "append", "说明", "turn-3")
        self.assertEqual(self.create()["note_id"], note)
        self.assertEqual(self.store.edit(*args), dict(saved, replayed=True))
        with self.assertRaisesRegex(ValueError, "Request ID"):
            self.store.edit(note, 1, "append", "不同", "turn-2")
        with self.assertRaisesRegex(ValueError, "Request ID"):
            self.create("turn-2")
        with self.assertRaisesRegex(ValueError, "Revision conflict"):
            self.store.edit(note, 1, "append", "过期", "turn-4")
        self.assertEqual(self.store.get(note)["text"], TEXT + "答说明")

    def test_parallel_requests_and_optimistic_concurrency(self):
        with ThreadPoolExecutor(max_workers=8) as pool:
            records = list(pool.map(self.create, ["same"] * 12))
            self.assertEqual(sum(not x["replayed"] for x in records), 1)
            self.assertEqual(len({x["note_id"] for x in records}), 1)
            note = records[0]["note_id"]

            def update(i):
                try:
                    self.store.edit(note, 1, "append", str(i), f"append-{i}")
                    return True
                except ValueError as exc:
                    self.assertIn("Revision conflict", str(exc))
                    return False

            self.assertEqual(sum(pool.map(update, range(8))), 1)
            self.assertEqual(self.store.history(note)["total"], 2)

    def test_original_versions_immutable(self):
        self.create()
        connection = sqlite3.connect(self.path)
        self.addCleanup(connection.close)
        for command in ("UPDATE journal SET title='bad'", "DELETE FROM journal"):
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(command)
        self.assertEqual(self.store.export()["revisions"][0]["text"], TEXT)

    def test_validation_and_quota_fail_closed(self):
        note = self.create()["note_id"]
        for fn, args in [
            (self.create, ("private message",)),
            (self.store.save, (UID, "private", "t", "body", "r")),
            (self.store.save, (UID, "analysis", "t", "x" * 24001, "r")),
            (self.store.save, (UID, "analysis", "  ", "body", "r")),
            (self.store.save, (UID, "analysis", "t", "\ud800", "r")),
            (self.store.edit, (note, True, "replace", "body", "r")),
            (self.store.edit, (note, 1, "restore", "", "r")),
            (self.store.edit, (note, 1, "delete", "", "r")),
            (self.store.edit, (note, 1, "append", "x" * 24001, "r")),
            (self.store.get, (note, None, len(TEXT) + 1)),
            (self.store.get, (note, 2)),
            (self.store.get, ("private message",)),
            (self.store.get, ("a" * 32,)),
            (self.store.search, ("", "", 0, 31)),
            (self.store.history, (note, -1)),
        ]:
            with self.subTest(fn=fn.__name__), self.assertRaises(ValueError) as ctx:
                fn(*args)
            self.assertNotIn("private message", str(ctx.exception))
        for key in ("MAX_BYTES", "MAX_ROWS", "MAX_VERSIONS", "MAX_NOTE"):
            with patch("notes_store." + key, 1), self.assertRaises(ValueError):
                self.store.edit(note, 1, "append", "x", "add")
        self.assertEqual(self.store.get(note)["revision"], 1)
        self.assertEqual(self.store.edit(note, 1, "append", "x", "add")["revision"], 2)

    def test_reject_symlink(self):
        link = self.path.with_suffix(".link")
        link.symlink_to(self.path)
        with self.assertRaises(ValueError):
            NotesStore(link)


if __name__ == "__main__":
    unittest.main()
