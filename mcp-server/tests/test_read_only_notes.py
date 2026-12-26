"""Test the Gemini journal with synthetic data and an in-process MCP client."""

import asyncio
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest

from mcp.client import Client
from mcp.server import MCPServer

from notes_store import NotesStore
from notes_tools import register


class ReadOnlyNotes(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="journal ?# ")))
        self.path = self.base / "notes.sqlite3"
        self.receipts = self.base / "receipts"

    def test_missing_journal_and_links_are_rejected_without_creation(self):
        with self.assertRaises(ValueError):
            register(MCPServer("mock"), None, self.base, self.receipts, read_only=True)
        self.assertEqual(list(self.base.iterdir()), [])
        actual = self.base / "actual.sqlite3"
        NotesStore(actual)
        self.path.symlink_to(actual)
        with self.assertRaises(ValueError):
            NotesStore(self.path, read_only=True)

    def test_read_only_is_enforced_by_sqlite_and_the_store(self):
        writer = NotesStore(self.path)
        note = writer.save("paper", "discussion", "title", "first", "a")["note_id"]
        self.path.chmod(0o400)
        before = self.path.read_bytes()
        reader = NotesStore(self.path, read_only=True)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o400)
        self.assertEqual(reader.get(note)["text"], "first")
        # Ensure SQLite itself blocks writes even if the file is writable again.
        self.path.chmod(0o600)
        with reader._transaction() as db:
            with self.assertRaises(sqlite3.OperationalError) as error:
                db.execute("CREATE TABLE unexpected(id)")
            self.assertEqual(error.exception.sqlite_errorcode, sqlite3.SQLITE_READONLY)
        with self.assertRaisesRegex(ValueError, "read-only"):
            reader.save("paper", "discussion", "title", "new", "b")
        with self.assertRaisesRegex(ValueError, "read-only"):
            reader.edit(note, 1, "replace", "new", "b")
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(list(self.base.iterdir()), [self.path])

    def test_live_queries_without_write_or_cleanup_tools(self):
        writer = NotesStore(self.path)
        mcp = MCPServer("mock", subscriptions=False)
        reader = register(mcp, None, self.base, self.receipts, read_only=True)
        reader.purge()
        self.assertEqual(list(self.base.iterdir()), [self.path])
        self.assertFalse(hasattr(reader, "prepare"))
        self.assertFalse(hasattr(reader, "submit"))
        self.assertFalse(hasattr(reader, "retry"))
        plans = self.base / "plans"
        plans.mkdir()
        stale = plans / "stale.json"
        stale.write_text("{}")
        os.utime(stale, (0, 0))
        reader.purge()
        self.assertTrue(stale.exists())

        async def run():
            async with Client(mcp) as client:
                tools = {tool.name: tool for tool in (await client.list_tools()).tools}
                self.assertEqual(set(tools), {"publication_status", "get_record", "list_records", "record_history"})
                for tool in tools.values():
                    self.assertTrue(tool.annotations.read_only_hint)
                    self.assertEqual(tool.meta["securitySchemes"], [{"type": "oauth2", "scopes": ["notes"]}])

                async def call(name, **kwargs):
                    result = await client.call_tool(name, kwargs)
                    self.assertFalse(result.is_error)
                    return result.structured_content

                self.assertEqual((await call("list_records"))["total"], 0)
                note = writer.save("paper", "discussion", "title", "first", "a")["note_id"]
                with writer._transaction(write=True):
                    self.assertEqual((await call("list_records"))["total"], 1)
                self.assertEqual((await call("publication_status", note_id=note))["status"], "unqueued")
                writer.edit(note, 1, "replace", "second", "b")
                self.assertEqual((await call("get_record", note_id=note))["text"], "second")
                self.assertEqual((await call("record_history", note_id=note))["total"], 2)

        asyncio.run(run())
        self.assertEqual(set(self.base.iterdir()), {self.path, plans})
