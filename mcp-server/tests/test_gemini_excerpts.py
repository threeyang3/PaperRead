"""Synthetic journal, in-process MCP clients, no external transports."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from mcp.client import Client
from mcp.server import MCPServer

from notes_tools import register
from test_notes_tools import FakeStore, PAPER


class GeminiExcerpts(IsolatedAsyncioTestCase):
    def setUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory()))
        self.receipts = self.base / "receipts"
        self.receipts.mkdir()
        self.mcp = MCPServer("gemini", subscriptions=False)
        self.db = register(self.mcp, FakeStore(), self.base, self.receipts, gemini=True).db

    def save(self, key, body, paper=PAPER):
        return self.db.save(paper, "analysis", key, body, key, question="hidden-question",
                            model="hidden-model")["note_id"]

    async def call(self, client, name="list_records", **args):
        result = await client.call_tool(name, args)
        self.assertFalse(result.is_error, name)
        return result.structured_content

    async def test_filtered_pages_and_explicit_opt_in(self):
        bodies = ["short", "甲" * 180, "乙" * 181, "🌱" * 600, "文" * 600 + "hidden-tail", "末" * 1201]
        notes = {self.save(f"match-{i}", body): body for i, body in enumerate(bodies)}
        self.save("match-other", "other-paper", "other")
        self.save("unrelated", "other-record")
        filters = dict(paper_uid=PAPER, query="match")
        async with Client(self.mcp) as client:
            default = await self.call(client, **filters)
            self.assertEqual(len(default["items"]), 6)
            self.assertEqual(default, await self.call(client, **filters, include_excerpt=False))
            self.assertNotIn("excerpt", str(default))
            for args in ({"include_excerpt": "true"}, {"include_excerpt": 1},
                         {"include_excerpt": True, "limit": 31}, {"include_excerpt": True, "limit": 0}):
                self.assertTrue((await client.call_tool("list_records", args)).is_error)

            first = await self.call(client, **filters, include_excerpt=True, limit=30)
            self.assertEqual((first["total"], len(first["items"]), first["next_offset"]), (6, 5, 5))
            self.assertNotIn("short", str(first))
            last = await self.call(client, **filters, include_excerpt=True, offset=first["next_offset"])
            self.assertIsNone(last["next_offset"])
            rows = first["items"] + last["items"]
            self.assertEqual([r["note_id"] for r in rows], list(reversed(notes)))
            for row in rows:
                text = notes[row["note_id"]]
                self.assertEqual(row["excerpt"], text[:600])
                self.assertIs(row["excerpt_truncated"], len(text) > 600)
            for marker in ("hidden-tail", "hidden-question", "hidden-model", "other-paper", "other-record"):
                self.assertNotIn(marker, str(rows))

    async def test_revision_is_pinned_across_an_intervening_edit(self):
        body = "初版" * 1500
        note = self.save("first", body)
        search = self.db.search

        def search_then_edit(*args, **kwargs):
            page = search(*args, **kwargs)
            self.db.edit(note, 1, "replace", "new version", "second")
            return page

        async with Client(self.mcp) as client:
            with patch.object(self.db, "search", search_then_edit):
                row, = (await self.call(client, include_excerpt=True))["items"]
            self.assertEqual((row["revision"], row["publication"]["revision"]), (1, 1))
            self.assertEqual(row["excerpt"], body[:600])
            self.assertEqual((await self.call(client, "get_record", note_id=note))["text"], "new version")
            ref = dict(note_id=note, revision=1)
            part = await self.call(client, "get_record", **ref, offset=len(row["excerpt"]))
            self.assertEqual((part["text"], part["next_offset"]), (body[600:1800], 1800))
            end = await self.call(client, "get_record", **ref, offset=part["next_offset"])
            self.assertEqual((end["text"], end["next_offset"]), (body[1800:], None))
            self.assertEqual((await self.call(client, "get_record", **ref, limit=6000))["text"], body)

    async def test_default_profile_keeps_existing_contract(self):
        note = self.save("shared", "阅" * 6100)
        original = MCPServer("original", subscriptions=False)
        register(original, FakeStore(), self.base, self.receipts)
        async with Client(original) as client:
            schemas = {t.name: t.input_schema["properties"] for t in (await client.list_tools()).tools}
            self.assertNotIn("include_excerpt", schemas["list_records"])
            self.assertNotIn("excerpt", str(await self.call(client)))
            page = await self.call(client, "get_record", note_id=note)
            self.assertEqual((len(page["text"]), page["next_offset"]), (6000, 6000))
