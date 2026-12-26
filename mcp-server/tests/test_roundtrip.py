"""OAuth → MCP → SQLite → publisher → local-only Git → public index round trip."""

import io
import json
import os
from pathlib import Path
import subprocess
import tarfile
import unittest
from unittest.mock import patch

from library import Library
import publisher
from test_publisher import REAL_RUN, local_git
import test_records


@unittest.skipUnless(os.getenv("READPAPER_TEST_DIR"), "Set READPAPER_TEST_DIR for public archive")
class Roundtrip(unittest.TestCase):
    def test_publication(self):
        # Reuse the OAuth harness with a synthetic catalog whose UID corresponds
        # to a real paper. Never load a Git credential or enable network transport.
        harness = test_records.AuthTest()
        self.addCleanup(harness.doCleanups)
        harness.setUp()
        root = harness.base.resolve()
        home = root
        source = Path(os.environ["READPAPER_TEST_DIR"]).resolve()
        seed, remote = root / "seed", root / "remote.git"
        seed.mkdir()
        remote.mkdir()
        data = local_git(
            source,
            "archive",
            "--format=tar",
            "HEAD",
            "--",
            "papers",
            "catalog.json",
            "analysis-index.json",
            "scripts/build_catalog.py",
            ".github/workflows",
        )
        with tarfile.open(fileobj=io.BytesIO(data)) as tar:
            tar.extractall(seed, filter="data")
        builder = root / "builder.py"
        builder.write_bytes((seed / "scripts/build_catalog.py").read_bytes())
        local_git(remote, "init", "--bare", "--initial-branch=main", "--template=")
        local_git(seed, "init", "--initial-branch=main", "--template=")
        local_git(seed, "add", "--all")
        local_git(seed, "commit", "-m", "seed")
        local_git(seed, "push", str(remote), "HEAD:main")

        def only_file(argv, **kw):
            self.assertEqual(argv[0], "/usr/bin/git")
            kw["env"]["GIT_ALLOW_PROTOCOL"] = "file"
            return REAL_RUN(argv, **kw)

        self.enterContext(patch.object(publisher, "REMOTE", str(remote)))
        self.enterContext(patch.object(publisher, "BUILDER", builder))
        self.enterContext(patch.dict(os.environ, {"GIT_SSH_COMMAND": "/usr/bin/false"}))
        self.enterContext(patch.object(subprocess, "run", only_file))
        self.enterContext(patch("notes_tools.WAIT", 0))
        self.enterContext(patch("publisher.print", create=True))
        _, token = harness.flow()

        def call(name, **args):
            response = harness.rpc(token, "tools/call", name=name, arguments=args).json()["result"]
            self.assertFalse(response["isError"], name)
            return response["structuredContent"]

        def publish(**args):
            plan = call("prepare_record", **args)
            ident = plan["plan_id"]
            row = call("publish_record", plan_id=ident)
            self.assertEqual(row["status"], "pending")
            publisher.scan(home, root / "outbox")
            receipt = call("publication_status", note_id=row["note_id"])
            self.assertEqual(receipt["status"], "published", receipt.get("reason"))
            replay = call("publish_record", plan_id=ident)
            self.assertEqual(receipt, {key: replay[key] for key in receipt})
            self.assertTrue((home / "refresh").exists())
            self.assertEqual(local_git(remote, "rev-parse", "main").decode().strip(), receipt["commit"])
            catalog, index = [
                json.loads(local_git(remote, "show", "main:" + filename))
                for filename in ("catalog.json", "analysis-index.json")
            ]
            library = Library(catalog, index, receipt["commit"])
            self.assertEqual(library.search("PFroundtrip")["results"][0]["id"], test_records.UID)
            return row["note_id"]

        note = publish(
            paper_uid=test_records.UID,
            title="PFroundtrip",
            kind="discussion",
            question="实验说明了什么？",
            text="第一版。",
        )
        publish(note_id=note, mode="append", expected_revision=1, text="\n\n追加讨论。")
        self.assertEqual(call("get_record", note_id=note)["text"], "第一版。\n\n追加讨论。")
        publish(note_id=note, mode="replace", expected_revision=2, text="重新整理。")
        publish(note_id=note, mode="restore", expected_revision=3, restore_revision=1)
        self.assertEqual(call("get_record", note_id=note)["text"], "第一版。")
        self.assertEqual(call("record_history", note_id=note)["total"], 4)
        publish(paper_uid=test_records.UID, title="独立分析", kind="analysis", text="测试稿。")
        self.assertEqual(call("list_records")["total"], 2)
        self.assertEqual(int(local_git(remote, "rev-list", "--count", "main")), 6)
