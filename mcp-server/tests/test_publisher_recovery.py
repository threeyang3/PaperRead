"""File-only Git race, durable receipt and shared worker lock regression tests."""

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

import publisher as pub
import test_publisher as fixture


class PublicationRecovery(unittest.TestCase):
    def prepare(self):
        f = fixture.PublisherTests()
        self.addCleanup(f.doCleanups)
        f.setUp()
        return f

    def test_lost_ack_and_advanced_main_do_not_push_twice(self):
        f = self.prepare()
        real = pub._git
        targets = []

        def advance(home, work, *args):
            result = real(home, work, *args)
            if args[0] == "push":
                targets.append(f.git("rev-parse", "main").decode().strip())
                # Another trusted maintainer commits after the push was accepted.
                fixture.local_git(f.seed, "fetch", str(f.origin), "main")
                fixture.local_git(f.seed, "merge", "--ff-only", "FETCH_HEAD")
                (f.seed / "README.md").write_text("concurrent update")
                f.push_seed()
                raise subprocess.TimeoutExpired("git", 90)
            return result

        name = f.spool("accepted")
        with patch.object(pub, "_git", advance):
            f.scan()
        self.assertEqual(len(targets), 1)
        self.assertEqual(f.receipt(name)["commit"], targets[0])
        self.assertNotEqual(f.git("rev-parse", "main").decode().strip(), targets[0])
        # The next real checkout must succeed even after the reconciliation fetch.
        second = f.spool("new revision", 2)
        f.scan()
        self.assertEqual(f.receipt(second)["status"], "published")
        self.assertEqual(f.git("show", "main:README.md"), b"concurrent update")

    def test_unconfirmed_push_never_reports_success(self):
        f = self.prepare()
        real = pub._git

        def interrupted(home, work, *args):
            if args[0] == "push":
                raise pub.Failure("push transport interrupted")
            return real(home, work, *args)

        name = f.spool()
        with patch.object(pub, "_git", interrupted):
            f.scan()
        self.assertEqual(f.receipt(name)["status"], "failed")
        self.assertEqual(f.git("show", "main:" + fixture.PATH), b"fixture")

    def test_invalid_receipt_blocks_only_that_record(self):
        f = self.prepare()
        first = f.spool("kept for review")
        later = f.spool("must not overwrite", 2)
        independent = "f" * 32 + "-1.json"
        (f.box / independent).write_text(
            json.dumps({"note_id": "f" * 32, "kind": "analysis", "text": "other", "revision": 1})
        )
        (f.receipts / first).write_bytes(b"{")
        f.scan()
        self.assertFalse((f.receipts / later).exists())
        self.assertEqual((f.receipts / first).read_bytes(), b"{")
        self.assertEqual(f.receipt(independent)["status"], "published")
        self.assertEqual(f.git("show", "main:" + fixture.PATH), b"other")

    def test_same_inode_even_with_separate_worktrees(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        main, cloud = root / "one", root / "two"
        main.mkdir()
        cloud.mkdir()
        self.enterContext(patch.object(pub, "HOME", main))
        self.enterContext(patch.object(pub, "CLOUD_HOME", cloud))
        started = threading.Event()
        locked = threading.Event()

        def use_cloud():
            started.set()
            with pub.repository_lock(cloud):
                locked.set()

        with ThreadPoolExecutor(max_workers=1) as pool:
            with pub.repository_lock(main):
                wait = pool.submit(use_cloud)
                self.assertTrue(started.wait(3))
                self.assertFalse(locked.wait(0.1))
            wait.result(timeout=3)
        self.assertTrue(locked.is_set())
        self.assertFalse((cloud / "repository.lock").exists())
        self.assertEqual((main / "repository.lock").stat().st_mode & 0o777, 0o600)
        (main / "repository.lock").unlink()
        with self.assertRaises(FileNotFoundError), pub.repository_lock(cloud):
            self.fail("Missing shared lock must stop the second publisher")


if __name__ == "__main__":
    unittest.main()
