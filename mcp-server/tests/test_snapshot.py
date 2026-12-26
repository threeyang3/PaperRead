"""Offline update tests. Do not contact GitHub or read a personal collection."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import snapshot

SHA = "f" * 40
REPO = dict(id=1453666364, full_name="threeyang3/ReadPaper", visibility="public",
            private=False, default_branch="main")
REF = dict(ref="refs/heads/main", object={"sha": SHA, "type": "commit"})
CATALOG = {"papers": [{"title": "公开索引"}]}
ANALYSIS = {"entries": [{}]}


class UpdateTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "snapshot.json"
        self.path.write_bytes(b"previous")
        self.library = Mock(return_value=SimpleNamespace(paper_count=1, entry_count=1))
        self.enterContext(patch.dict(sys.modules, {"library": SimpleNamespace(Library=self.library)}))

    def test_pinned_pair(self):
        with patch.object(snapshot, "_get", side_effect=[REPO, REF, CATALOG, ANALYSIS]) as get:
            summary = snapshot.update(self.path)
        self.library.assert_called_once_with(CATALOG, ANALYSIS, SHA)
        self.assertEqual([c.args[:2] for c in get.call_args_list], [
            ("api.github.com", "/repos/threeyang3/ReadPaper"),
            ("api.github.com", "/repos/threeyang3/ReadPaper/git/ref/heads/main"),
            ("raw.githubusercontent.com", f"/threeyang3/ReadPaper/{SHA}/catalog.json"),
            ("raw.githubusercontent.com", f"/threeyang3/ReadPaper/{SHA}/analysis-index.json"),
        ])
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o640)
        snap = snapshot.read_snapshot(self.path)
        self.assertEqual(snap, dict(catalog=CATALOG, analysis=ANALYSIS, revision=SHA,
                                    fetched_at=summary["fetched_at"]))
        self.assertEqual(summary["entries"], 1)

    def test_live_main_uses_only_anonymous_https_after_repo_check(self):
        output = f"{SHA}\trefs/heads/main\n".encode()
        with patch.object(snapshot, "_get", side_effect=[REPO, CATALOG, ANALYSIS]) as get, \
                patch.object(snapshot.subprocess, "run", return_value=SimpleNamespace(stdout=output)) as git:
            self.assertEqual(snapshot.update(self.path, live_main=True)["revision"], SHA)
        self.assertEqual(get.call_count, 3)
        self.assertEqual(git.call_args.kwargs["env"]["GIT_ALLOW_PROTOCOL"], "https")
        self.assertNotIn("GIT_SSH_COMMAND", git.call_args.kwargs["env"])
        self.assertIn("http.followRedirects=false", git.call_args.args[0])
        self.assertIn("https://github.com/threeyang3/ReadPaper.git", git.call_args.args[0])

    def test_live_main_rejects_untrusted_or_ambiguous_ref(self):
        with patch.object(snapshot, "_get", return_value=dict(REPO, private=True)), \
                patch.object(snapshot.subprocess, "run") as git:
            with self.assertRaises(ValueError):
                snapshot.update(self.path, live_main=True)
            git.assert_not_called()
        for line in ("", SHA+" refs/heads/dev", SHA+" refs/heads/main extra", "../other refs/heads/main"):
            with patch.object(snapshot, "_get", return_value=REPO), \
                    patch.object(snapshot.subprocess, "run", return_value=SimpleNamespace(stdout=line.encode())):
                with self.assertRaises(ValueError):
                    snapshot.update(self.path, live_main=True)
            self.assert_unchanged()

    def assert_unchanged(self):
        self.assertEqual(self.path.read_bytes(), b"previous")
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_reject_untrusted_sources_before_downloading(self):
        for responses in (
            [dict(REPO, private=True)], [dict(REPO, visibility="private")],
            [dict(REPO, id=88888)], [dict(REPO, full_name="other/ReadPaper")],
            [dict(REPO, default_branch="other")], [REPO, dict(REF, ref="refs/heads/dev")],
            [REPO, dict(REF, object={"sha": "../other", "type": "commit"})],
        ):
            with patch.object(snapshot, "_get", side_effect=responses):
                with self.assertRaises(ValueError):
                    snapshot.update(self.path)
            self.assert_unchanged()

    def test_failed_download_invalid_library_and_failed_rename(self):
        with patch.object(snapshot, "_get", side_effect=[REPO, REF, CATALOG, TimeoutError()]):
            with self.assertRaises(TimeoutError):
                snapshot.update(self.path)
        self.assert_unchanged()
        self.library.side_effect = ValueError("invalid pair")
        with patch.object(snapshot, "_get", side_effect=[REPO, REF, CATALOG, ANALYSIS]):
            with self.assertRaises(ValueError):
                snapshot.update(self.path)
        self.assert_unchanged()
        self.library.side_effect = None
        with patch.object(snapshot, "_get", side_effect=[REPO, REF, CATALOG, ANALYSIS]), \
                patch.object(snapshot.os, "replace", side_effect=OSError("rename failed")):
            with self.assertRaises(OSError):
                snapshot.update(self.path)
        self.assert_unchanged()

    def test_input_bounds_and_no_redirects(self):
        for status, length, body in ((302, 0, b""), (200, 44, b"{}"), (200, 4, b"{}"),
                                     (200, None, b"{}      "), (200, 2, b"[]"), (200, 2, b"{{")):
            response = Mock(status=status, length=length)
            response.read.return_value = body
            with patch.object(snapshot.http.client, "HTTPSConnection") as connect:
                connect.return_value.getresponse.return_value = response
                with self.assertRaises(ValueError):
                    snapshot._get(snapshot.RAW, "/test", 5)
                connect.assert_called_once_with(snapshot.RAW, timeout=12)
                connect.return_value.close.assert_called_once()

    def test_read_rejects_bad_envelope(self):
        for value in ([], {}, dict(catalog={}, analysis={}, revision="../", fetched_at="2026-10-01"),
                      dict(catalog={}, analysis={}, revision=SHA, fetched_at="2026-10-01")):
            self.path.write_text(json.dumps(value))
            with self.assertRaises(ValueError):
                snapshot.read_snapshot(self.path)


if __name__ == "__main__":
    unittest.main()
