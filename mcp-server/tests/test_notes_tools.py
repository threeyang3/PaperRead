"""Private tools use synthetic data, local in-memory MCP and fake publication receipts only."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from mcp.client import Client
from mcp.server import MCPServer

from notes_tools import Records, REPO, register

PAPER = "arxiv:2601.01234"
REV = "a" * 40
COMMIT = "b" * 40
ENTRY = "f" * 24
CREATE = dict(
    paper_uid=PAPER,
    kind="analysis",
    title="实验分析",
    question="问题？",
    text="我的分析",
    source_entry_id=ENTRY,
)


class FakeStore:
    def get(self):
        return SimpleNamespace(revision=REV, library=self)

    def fetch(self, uid):
        if uid != PAPER:
            raise ValueError("this internal error must never be returned")
        return {
            "title": "Synthetic paper",
            "metadata": {
                "catalog_url": f"{REPO}/blob/{REV}/papers/test/metadata.json",
                "entries": [{"entry_id": ENTRY}],
            },
        }


def key(row):
    return f"{row['note_id']}-{row['revision']}.json"


class ToolsTests(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.outbox = self.base / "outbox"
        self.receipts = self.base / "receipts"
        self.outbox.mkdir()
        self.receipts.mkdir()
        self.records = Records(FakeStore(), self.base, self.receipts)

    def receipt(self, row, *, success=True):
        stamp = (self.outbox / key(row)).stat()
        response = dict(
            note_id=row["note_id"],
            revision=row["revision"],
            _job=f"{stamp.st_ino}:{stamp.st_size}:{stamp.st_mtime_ns}:{stamp.st_ctime_ns}",
        )
        if success:
            url = f"{REPO}/blob/{COMMIT}/papers/test/notes/dialogue.md#paperflow-mcp-{row['note_id']}"
            response.update(status="published", commit=COMMIT, url=url)
        else:
            response.update(status="failed", reason="Cannot verify main")
        (self.receipts / key(row)).write_text(json.dumps(response))

    def test_plan_privacy_expiry_and_replay(self):
        r = self.records
        a = r.prepare(**CREATE)
        self.assertEqual(a["public_directory"], f"{REPO}/tree/main/papers/test/notes/")
        self.assertEqual(r.db.search()["total"], 0)
        self.assertEqual(list(self.outbox.iterdir()), [])
        path = next(r.plans.iterdir())
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertNotIn(a["plan_id"], path.read_text())
        with patch("notes_tools.time.time", return_value=path.stat().st_mtime + 601):
            with self.assertRaisesRegex(ValueError, "expired"):
                r.submit(a["plan_id"])
        with self.assertRaises(ValueError):
            r.submit("../../private")
        self.assertFalse(r.db.export()["revisions"])
        with ThreadPoolExecutor(max_workers=4) as pool:
            items = list(pool.map(r.submit, [a["plan_id"]] * 6))
        self.assertEqual(len({x["note_id"] for x in items}), 1)
        row = items[0]
        out = self.outbox / key(row)
        self.assertEqual(out.stat().st_mode & 0o777, 0o640)
        self.assertEqual(json.loads(out.read_text()), row)
        self.assertEqual(row["source_revision"], REV)
        self.assertNotIn("request_id", row)
        self.assertFalse(path.exists())
        self.receipt(row)
        before = out.stat().st_ino
        again = Records(FakeStore(), self.base, self.receipts)
        self.assertEqual(again.submit(a["plan_id"]), row)
        self.assertEqual(out.stat().st_ino, before)
        self.assertEqual(again.db.search()["total"], 1)

    def test_queue_failure_and_retry(self):
        r = self.records
        token = r.prepare(**CREATE)["plan_id"]
        self.outbox.rmdir()
        with self.assertRaises(FileNotFoundError):
            r.submit(token)
        row = r.db.search()["items"][0]
        self.assertEqual(r.status(row)["status"], "unqueued")
        self.outbox.mkdir()
        row = r.submit(token)
        self.assertEqual(r.status(row)["status"], "pending")
        self.receipt(row, success=False)
        self.assertEqual(r.status(row)["status"], "failed")
        self.assertEqual(r.status(r.submit(token))["status"], "failed")
        with self.assertRaisesRegex(ValueError, "preceding"):
            r.prepare(mode="replace", note_id=row["note_id"], expected_revision=1, text="new")
        r.retry(row["note_id"], 1)
        self.assertEqual(r.status(row)["status"], "pending")
        self.receipt(row)
        self.assertEqual(r.status(row)["commit"], COMMIT)

    def test_conflict_full_append_restore_and_receipt_identity(self):
        r = self.records
        data = {**CREATE, "text": "问" * 24000}
        row = r.submit(r.prepare(**data)["plan_id"])
        self.receipt(row)
        note = row["note_id"]
        edit = dict(mode="append", text="\n新内容", note_id=note, expected_revision=1)
        a = r.prepare(**edit)
        b = r.prepare(**edit)
        self.assertEqual(a["changes"]["text"]["start"], 24000)
        revised = r.submit(a["plan_id"])
        self.assertEqual(revised["text"], data["text"] + edit["text"])
        self.assertEqual(json.loads((self.outbox / key(revised)).read_text())["text"], revised["text"])
        with self.assertRaises(ValueError):
            r.submit(b["plan_id"])
        self.receipt(revised)
        with self.assertRaises(ValueError):
            r.submit(b["plan_id"])
        restored = r.submit(
            r.prepare(mode="restore", note_id=note, expected_revision=2, restore_revision=1)["plan_id"]
        )
        self.assertEqual(restored["revision"], 3)
        self.assertEqual(restored["text"], data["text"])
        (self.receipts / key(restored)).write_bytes((self.receipts / key(revised)).read_bytes())
        with self.assertRaisesRegex(ValueError, "receipt"):
            r.status(restored)

    def test_untrusted_and_invalid_fields_never_staged(self):
        for arg in [
            {"paper_uid": "unknown"},
            {"source_entry_id": "unknown"},
            {"text": "A <!-- comment -->"},
            {"text": "PaperFlow-MCP-abcdef"},
            {"title": "One\nTwo"},
            {"model": "Bad\tvalue"},
            {"text": "a" * 24001},
            {"question": "api_key = secret"},
            {"question": "密码：隐藏"},
            {"text": "github_pat_" + "x" * 60},
            {"title": "file:///Users/fake/test"},
            {"text": "Authorization: Bearer test"},
            {"text": "x\0y"},
        ]:
            with self.subTest(key=next(iter(arg))), self.assertRaises(ValueError):
                self.records.prepare(**{**CREATE, **arg})
        self.assertEqual(list(self.records.plans.iterdir()), [])
        self.assertEqual(list(self.outbox.iterdir()), [])

    def test_mcp_call_flow_offline(self):
        async def run():
            mcp = MCPServer("mock", subscriptions=False)
            register(mcp, FakeStore(), self.base, self.receipts)
            async with Client(mcp) as client:
                tools = {x.name: x for x in (await client.list_tools()).tools}
                self.assertEqual(len(tools), 7)
                for t in tools.values():
                    self.assertEqual(t.meta["securitySchemes"], [{"type": "oauth2", "scopes": ["notes"]}])
                self.assertTrue(tools["publish_record"].annotations.destructive_hint)
                self.assertTrue(tools["retry_publication"].annotations.open_world_hint)
                self.assertTrue(tools["record_history"].annotations.read_only_hint)

                async def call(tool, **kwargs):
                    response = await client.call_tool(tool, kwargs)
                    self.assertFalse(response.is_error)
                    self.assertEqual(response.structured_content, json.loads(response.content[0].text))
                    return response.structured_content

                error = await client.call_tool("prepare_record", {**CREATE, "paper_uid": "unknown"})
                self.assertTrue(error.is_error)
                self.assertNotIn("internal error", error.content[0].text)
                preview = await call("prepare_record", **CREATE)
                with patch("notes_tools.WAIT", 0):
                    first = await call("publish_record", plan_id=preview["plan_id"])
                self.assertEqual(first["status"], "pending")
                self.receipt(first)
                note_id = first["note_id"]
                status = await call("publication_status", note_id=note_id)
                self.assertEqual(status["status"], "published")
                self.assertEqual((await call("list_records"))["total"], 1)
                current = await call("get_record", note_id=note_id)
                self.assertEqual(current["text"], CREATE["text"])
                self.assertEqual(current["publication"]["commit"], COMMIT)
                self.assertEqual((await call("record_history", note_id=note_id))["total"], 1)
                replay = await call("retry_publication", note_id=note_id, revision=1)
                self.assertEqual(replay["status"], "published")

        asyncio.run(run())
