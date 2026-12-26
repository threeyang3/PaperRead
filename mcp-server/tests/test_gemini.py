"""Offline Gemini integration, isolated from the default PaperFlow process."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


if __name__ == "__main__" and os.environ.get("PAPERFLOW_GEMINI") == "1":
    from unittest.mock import patch
    from starlette.testclient import TestClient

    import test_multiclient_http as flow
    import test_notes_tools as publication
    import test_records as fixtures
    from notes_store import NotesStore
    from owner_oauth import ISSUER, ORIGIN, Owner, PATH, PREFIX, RESOURCE
    from records import build_app

    class GeminiService(unittest.TestCase):
        # Reuse the actual DCR, owner consent, PKCE, and token exchange checks.
        connect = flow.MultiClientHTTP.connect
        exchange = flow.MultiClientHTTP.exchange
        call = flow.MultiClientHTTP.call
        read = flow.MultiClientHTTP.read
        refresh = flow.MultiClientHTTP.refresh
        rpc = fixtures.AuthTest.rpc
        receipt = publication.ToolsTests.receipt
        test_google_bundle = flow.MultiClientHTTP.test_google_six_callbacks_only_authorize_production

        def setUp(self):
            self.assertEqual(ORIGIN, "https://gemini.example.org")
            root = Path(self.enterContext(tempfile.TemporaryDirectory()))
            self.base = root / "gemini-auth"  # pairing helper expects self.base to hold the grants
            self.source = root / "archive"
            self.receipts = root / "receipts"
            self.outbox = self.source / "outbox"
            for directory in (self.base, self.source, self.receipts, self.outbox):
                directory.mkdir()
            catalog, analysis = fixtures.dataset()
            snapshot = root / "snapshot.json"
            snapshot.write_text(json.dumps(dict(
                revision=fixtures.REV, catalog=catalog, analysis=analysis, fetched_at="2026-12-25T00:00:00+00:00"
            )))
            notes = NotesStore(self.source / "notes.sqlite3")
            self.note = notes.save(request_id="seed", **fixtures.PREVIEW)["note_id"]
            # Seed a valid-looking token beside the journal, in the other deployment's grant store.
            with Owner(self.source).db() as db:
                Owner.insert(db, "access", "original-token", "legacy-client", {
                    "resource": "https://paperflow.example.org" + PATH,
                    "subject": "owner", "scopes": ["notes"],
                }, 3600)
            self.original = (self.source / "oauth.sqlite3").read_bytes()
            app = build_app(self.source, self.receipts, snapshot, auth_root=self.base)
            self.client = self.enterContext(TestClient(app, base_url=ORIGIN, follow_redirects=False))

        def tearDown(self):
            self.assertEqual((self.source / "oauth.sqlite3").read_bytes(), self.original)

        def pairing(self, client, other=None):
            pair, finish, verifier, params = flow.MultiClientHTTP.pairing(self, client, other)
            with self.assertRaises(ValueError):
                Owner(self.base).approve(pair, allow_publish="true")
            self.assertEqual(finish().status_code, 403)
            return pair, finish, verifier, params

        def test_discovery_and_isolation(self):
            for root in (None, self.source):
                with self.assertRaises(ValueError):
                    build_app(self.source, self.source / "receipts", self.source / "snapshot.json", auth_root=root)
            self.assertEqual(RESOURCE, "https://gemini.example.org/paperflow/records/mcp")
            self.assertEqual(ISSUER, "https://gemini.example.org/paperflow/oauth")
            metadata = self.client.get("/.well-known/oauth-protected-resource" + PATH).json()
            self.assertEqual(metadata["resource"], RESOURCE)
            self.assertEqual(metadata["authorization_servers"], [ISSUER])
            server = self.client.get("/.well-known/oauth-authorization-server" + PREFIX).json()
            self.assertEqual(server["issuer"], ISSUER)
            self.assertEqual(server["registration_endpoint"], ISSUER + "/register")
            for callback in (fixtures.CALLBACK, flow.CLAUDE):
                reply = self.client.post(PREFIX + "/register", json={"redirect_uris": [callback]})
                self.assertEqual(reply.status_code, 400)
            for token in (None, {"access_token": "original-token"}):
                for response in (self.rpc(token), self.rpc(token, "tools/call", name="library_status", arguments={}),
                                 self.rpc(token, "tools/call", name="list_records", arguments={})):
                    self.assertEqual(response.status_code, 401)
                    self.assertIn(ORIGIN + "/.well-known/oauth-protected-resource" + PATH,
                                  response.headers["www-authenticate"])

        def register_google(self):
            response = self.client.post(PREFIX + "/register", json={"redirect_uris": flow.GOOGLE_CALLBACKS})
            self.assertEqual(response.status_code, 201)
            return {**response.json(), "redirect_uris": [flow.GOOGLE_CALLBACKS[2]]}

        def check_tools(self, tokens, *, publish=False):
            tools = self.rpc(tokens).json()["result"]["tools"]
            expected = fixtures.PUBLIC | {"list_records", "get_record", "record_history", "publication_status"}
            if publish:
                expected |= {"preview_new_record", "preview_record_edit", "preview_record_restore",
                             "publish_record", "retry_publication"}
            self.assertEqual({t["name"] for t in tools}, expected)
            self.assertEqual(len(tools), 14 if publish else 9)
            for tool in tools:
                self.assertEqual(tool["_meta"]["securitySchemes"], [{"type": "oauth2", "scopes": ["notes"]}])

        def use(self, tokens, name, **args):
            result = self.call(tokens, name, args).json()["result"]
            self.assertFalse(result["isError"], result)
            return result["structuredContent"]

        def test_preview_schemas_and_logging(self):
            writer = self.connect(self.register_google(), allow_publish=True)
            tools = {t["name"]: t for t in self.rpc(writer).json()["result"]["tools"]}
            for name, required in {
                "preview_new_record": {"paper_uid", "kind", "title", "text"},
                "preview_record_edit": {"note_id", "expected_revision", "mode", "text"},
                "preview_record_restore": {"note_id", "expected_revision", "restore_revision"},
            }.items():
                tool = tools[name]
                schema = tool["inputSchema"]
                self.assertEqual(set(schema["required"]), required)
                self.assertNotIn("anyOf", json.dumps(schema))
                self.assertTrue(all(p.get("description") for p in schema["properties"].values()))
                for field in ("readOnlyHint", "openWorldHint", "destructiveHint"):
                    self.assertFalse(tool["annotations"][field])
            with self.assertLogs("paperflow", level="INFO") as logs:
                plan = self.use(writer, "preview_new_record", **fixtures.PREVIEW)
            self.assertEqual(plan["status"], "preview")
            self.assertIn("tool=preview_new_record outcome=ok", str(logs.output))
            for value in [plan["plan_id"], writer["access_token"], fixtures.PREVIEW["text"]]:
                self.assertNotIn(value, str(logs.output))
            self.assertFalse(list(self.outbox.iterdir()))
            self.assertEqual(self.read(writer)["total"], 1)

        def test_quick_reads_and_private_timing(self):
            reader = self.connect(self.register_google())
            with self.assertLogs("paperflow", level="INFO") as out:
                listing = self.rpc(reader).json()["result"]["tools"]
                status = self.use(reader, "library_status")
                hits = self.use(reader, "search_papers", query=fixtures.UID, include_analysis=True)
                paper = self.use(reader, "fetch", id=fixtures.UID)
                full = self.use(reader, "fetch", id=fixtures.UID, full=True)
                saved = self.use(reader, "list_records", include_excerpt=True)
                fail = self.call(reader, "fetch", {"id": "nonexistent_marker"}).json()["result"]
            self.assertTrue(fail["isError"])
            self.assertEqual(len(listing), 9)
            for t in listing:
                self.assertNotIn("anyOf", json.dumps(t["inputSchema"]))
                self.assertTrue(t["annotations"]["readOnlyHint"])
            self.assertEqual(status["revision"], fixtures.REV)
            self.assertIn("paper_count", status)
            self.assertNotIn("source", status)
            self.assertNotIn("text", paper)
            self.assertIn("text", full)
            original = full["metadata"]["entries"][0]
            entry = paper["metadata"]["entries"][0]
            self.assertEqual(entry["section_count"], len(original["sections"]))
            self.assertEqual(entry["entry_id"], original["entry_id"])
            self.assertNotIn("sections", entry)
            hit = hits["results"][0]
            self.assertEqual(hit["id"], fixtures.UID)
            section = self.use(reader, "read_analysis", paper_uid=hit["id"], entry_id=hit["entry_id"],
                               section=hit["section"], max_chars=1200)
            self.assertEqual(hit["analysis"], {k: section[k] for k in hit["analysis"]})
            basic = self.use(reader, "search_papers", query=fixtures.UID)
            self.assertNotIn("analysis", basic["results"][0])
            self.assertEqual(saved["items"][0]["excerpt"], fixtures.PREVIEW["text"])
            self.assertFalse(saved["items"][0]["excerpt_truncated"])
            logs = "\n".join(out.output)
            self.assertRegex(logs, r"tools/list profile=gemini count=9 ms=\d+\.\d+")
            for name in ("search_papers", "library_status", "list_records"):
                self.assertRegex(logs, rf"tool={name} outcome=ok profile=gemini ms=\d+\.\d+")
            self.assertIn("tool=fetch outcome=error profile=gemini", logs)
            for value in (fixtures.UID, self.note, fixtures.PREVIEW["text"], reader["access_token"], "nonexistent_marker"):
                self.assertNotIn(value, logs)

        def test_read_only_tools(self):
            client = self.register_google()
            tokens = self.connect(client)
            self.check_tools(tokens)
            self.assertEqual(self.read(tokens)["items"][0]["note_id"], self.note)
            writes = {
                "prepare_record": fixtures.PREVIEW,
                "preview_new_record": fixtures.PREVIEW,
                "preview_record_edit": dict(note_id=self.note, expected_revision=1, mode="append", text="test"),
                "preview_record_restore": dict(note_id=self.note, expected_revision=2, restore_revision=1),
                "publish_record": {"plan_id": "a" * 64},
                "retry_publication": {"note_id": self.note, "revision": 1},
            }
            for name, args in writes.items():
                with self.subTest(name=name):
                    reply = self.call(tokens, name, args, _meta={"subject": "owner"}).json()
                    self.assertTrue("error" in reply or reply["result"]["isError"])
            self.assertFalse(list((self.source / "outbox").iterdir()))
            self.assertFalse(list((self.base / "plans").glob("*.json")))
            renewed = self.refresh(client, tokens)
            self.assertEqual(renewed.status_code, 200)
            self.check_tools(renewed.json())
            self.assertEqual(self.read(renewed.json())["total"], 1)

        def test_grants_follow_the_registration_across_upgrades_and_downgrades(self):
            client = self.register_google()
            reader = self.connect(client)
            other = self.connect(self.register_google())
            self.check_tools(reader)
            writer = self.connect(client, allow_publish=True)
            self.assertEqual(self.rpc(reader).status_code, 401)
            self.assertEqual(self.refresh(client, reader).status_code, 400)
            self.check_tools(writer, publish=True)
            self.check_tools(other)
            refreshed = self.refresh(client, writer)
            self.assertEqual(refreshed.status_code, 200)
            active = refreshed.json()
            self.check_tools(active, publish=True)
            ref = flow.digest(client["client_id"])[:16]
            owner = Owner(self.base)
            self.assertEqual({c["ref"]: c["permission"] for c in owner.clients()}[ref], "publish")
            plan = self.use(active, "prepare_record", **fixtures.PREVIEW)["plan_id"]
            self.assertEqual(len(list((self.base / "plans").glob("*.json"))), 1)
            self.assertFalse(list((self.source / "plans").glob("*.json")))
            downgraded = self.connect(client)
            self.assertEqual({c["permission"] for c in owner.clients()}, {"read"})
            for old in (writer, active):
                self.assertEqual(self.rpc(old).status_code, 401)
                self.assertEqual(self.refresh(client, old).status_code, 400)
            for token in (other, downgraded):
                self.check_tools(token)
                denied = self.call(token, "publish_record", {"plan_id": plan}, _meta={"subject": "owner"}).json()
                self.assertTrue("error" in denied or denied["result"]["isError"])
                self.assertEqual(self.read(token)["total"], 1)
            self.assertFalse(list(self.outbox.iterdir()))

        def test_synthetic_publication_revisions_and_retry(self):
            writer = self.connect(self.register_google(), allow_publish=True)

            def submit(*, fail_once=False, **args):
                before = set(self.outbox.iterdir())
                tool = "preview_record_edit" if "note_id" in args else "preview_new_record"
                plan = self.use(writer, tool, **args)
                self.assertEqual(plan["status"], "preview")
                self.assertEqual(set(self.outbox.iterdir()), before)
                with patch("notes_tools.asyncio.sleep", side_effect=AssertionError("waited for Git")):
                    row = self.use(writer, "publish_record", plan_id=plan["plan_id"])
                self.assertEqual(row["status"], "pending")
                self.assertIs(row["saved"], True)
                self.assertIn("已加入发布队列", row["message"])
                self.assertNotIn("url", row)
                self.assertEqual(row, self.use(writer, "publish_record", plan_id=plan["plan_id"]))
                self.assertEqual(row["revision"], plan["next_revision"])
                self.assertEqual(set(self.outbox.iterdir()) - before, {self.outbox / publication.key(row)})
                ref = {"note_id": row["note_id"], "revision": row["revision"]}
                if fail_once:
                    self.receipt(row, success=False)
                    self.assertEqual(self.use(writer, "publication_status", **ref)["status"], "failed")
                    self.assertEqual(self.use(writer, "retry_publication", **ref)["status"], "pending")
                self.receipt(row)
                self.assertEqual(self.use(writer, "publication_status", **ref)["status"], "published")
                return row["note_id"]

            analysis = submit(paper_uid=fixtures.UID, kind="analysis", title="Synthetic analysis", text="A")
            discussion = submit(paper_uid=fixtures.UID, kind="discussion", title="Synthetic discussion",
                                text="B", question="Why?", fail_once=True)
            self.assertNotEqual(analysis, discussion)
            self.assertEqual(self.read(writer)["total"], 3)
            self.assertEqual(submit(mode="append", note_id=discussion, expected_revision=1, text="C"), discussion)
            self.assertEqual(submit(mode="replace", note_id=discussion, expected_revision=2, text="D"), discussion)
            history = self.use(writer, "record_history", note_id=discussion)
            self.assertEqual([r["revision"] for r in history["items"]], [3, 2, 1])
            for revision, text in enumerate(("B", "BC", "D"), 1):
                record = self.use(writer, "get_record", note_id=discussion, revision=revision)
                self.assertEqual((record["text"], record["question"]), (text, "Why?"))
            self.assertEqual(self.use(writer, "get_record", note_id=analysis)["text"], "A")
            self.assertFalse(list((self.base / "plans").glob("*.json")))

else:
    class IsolatedGeminiTest(unittest.TestCase):
        def test_gemini_process(self):
            # Auth and server settings are resolved at import time.
            process = subprocess.run(
                [sys.executable, "-B", str(Path(__file__).resolve()), "-q"],
                env={**os.environ, "PAPERFLOW_GEMINI": "1"},
                capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(process.returncode, 0, process.stdout + process.stderr)


if __name__ == "__main__":
    unittest.main()
