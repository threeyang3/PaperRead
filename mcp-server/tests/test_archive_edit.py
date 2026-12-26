"""Isolated publication tests. Enable real archive cases with READPAPER_TEST_DIR."""

from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from archive_edit import _merge, _render, apply_record


def note(**overrides):
    return {
        "paper_uid": "arxiv:2504.16054",
        "kind": "discussion",
        "title": "开放空间",
        "note_id": "c" * 32,
        "revision": 1,
        "question": "测试问题",
        "text": "测试内容。\n\n$x=1$",
        "model": "Example",
        "source_entry_id": "d" * 24,
        "source_revision": "e" * 40,
        "created_at": "2026-12-12T18:20:45+00:00",
        **overrides,
    }


class RegionTests(unittest.TestCase):
    def test_append_edit_replay(self):
        anchor, block = _render(note())
        self.assertIn("2026-12-13 02:20:45", block)
        before = "原笔记，保持原文\n\n"
        tail = "\n\n其他内容。\n"
        doc = _merge(before, anchor, block, 1) + tail
        self.assertEqual(_merge(doc, anchor, block, 1), doc)
        _, new = _render(note(revision=2, text="新内容"))
        self.assertEqual(_merge(doc, anchor, new, 2), before + new + "\n" + tail)

    def test_reject_manual_change_and_missing_versions(self):
        anchor, block = _render(note())
        _, new = _render(note(revision=2, title="新标题"))
        for doc in (block.replace("$x=1$", "$x=7$"), block + "\n" + block, "", block[:-1]):
            with self.assertRaises(ValueError):
                _merge(doc, anchor, new, 2)
        for rev in (1, 3):
            with self.assertRaises(ValueError):
                _merge(block, anchor, new, rev)

    def test_reject_partial_and_markup(self):
        for edit in (
            dict(title="fake\nheading"),
            dict(text="<!-- paperflow-turn:other -->"),
            dict(model="<!-- /foo"),
            dict(question="paperflow-mcp-test"),
            dict(text="<script>test</script>"),
            dict(source_entry_id="paperflow-mcp-test"),
            dict(chars=6000),
            dict(offset=1),
            dict(next_offset=20),
            dict(revision=True),
            dict(note_id="../file"),
            dict(source_revision="../ref"),
        ):
            with self.assertRaises(ValueError):
                _render(note(**edit))


@unittest.skipUnless(os.getenv("READPAPER_TEST_DIR"), "Set READPAPER_TEST_DIR for public archive")
class ArchiveTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        source = Path(os.environ["READPAPER_TEST_DIR"]).resolve()
        self.repo = Path(temp.name) / "repo"
        self.builder = Path(temp.name) / "trusted.py"
        shutil.copytree(source / "papers", self.repo / "papers", symlinks=True)
        (self.repo / "scripts").mkdir()
        for rel in ("scripts/build_catalog.py", "catalog.json", "analysis-index.json"):
            shutil.copyfile(source / rel, self.repo / rel)
        shutil.copyfile(source / "scripts/build_catalog.py", self.builder)

    def submit(self, **changes):
        return apply_record(self.repo, note(**changes), self.builder)

    def manifest(self):
        return {
            str(f.relative_to(self.repo)): sha256(f.read_bytes()).hexdigest()
            for f in self.repo.rglob("*")
            if f.is_file()
        }

    def test_publication_in_real_copy(self):
        before = self.manifest()
        first = self.submit()
        self.assertTrue(first["path"].endswith("/notes/dialogue.md"))
        after = self.manifest()
        self.assertEqual(sorted(first["paths"]), sorted(k for k in after if before.get(k) != after[k]))
        self.assertTrue(self.submit()["unchanged"])
        change = self.submit(text="修订", revision=2)
        self.assertEqual(change["paths"], [first["path"], "analysis-index.json"])
        self.assertTrue(self.submit(text="修订", revision=2)["unchanged"])
        with self.assertRaises(ValueError):
            self.submit()
        with self.assertRaises(ValueError):
            self.submit(kind="analysis")
        second = self.submit(kind="analysis", note_id="a" * 32)
        self.assertTrue(second["path"].endswith("/notes/paperflow-analysis.md"))
        analysis = json.loads((self.repo / "analysis-index.json").read_text())
        entries = {e["path"]: e for e in analysis["entries"]}
        self.assertEqual(entries[second["path"]]["kind"], "reading-note")
        self.assertIn("修订", entries[first["path"]]["sections"][0]["text"])
        meta = json.loads((self.repo / "catalog.json").read_text())["papers"]
        folder = next(p for p in meta if p["paper_uid"] == "arxiv:2504.16054")
        explainer = str(Path(folder["metadata_path"]).parent / "notes" / "explainer.zh-CN.md")
        self.assertEqual(before[explainer], self.manifest()[explainer])
        uid = next(p["paper_uid"] for p in meta if "2503.03726" in p["paper_uid"])
        third = self.submit(kind="analysis", note_id="b" * 32, paper_uid=uid)
        self.assertTrue(third["path"].endswith("/notes/explainer.zh-CN.md"))
        with self.assertRaises(ValueError):
            self.submit(paper_uid="arxiv:0000.00000")

    def test_stale_index_builder_and_symlink(self):
        link = self.repo / "papers" / "bad"
        link.symlink_to(self.repo)
        with self.assertRaises(ValueError):
            self.submit()
        link.unlink()
        with self.assertRaises(ValueError):
            apply_record(self.repo, note(), self.repo / "scripts/build_catalog.py")
        catalog = self.repo / "catalog.json"
        original = catalog.read_bytes()
        catalog.write_text("{}")
        with self.assertRaises(ValueError):
            self.submit()
        catalog.write_bytes(original)
        (self.repo / "scripts/build_catalog.py").write_text("raise SystemExit()")
        with self.assertRaises(ValueError):
            self.submit()

    def test_failed_index_update_restores_all(self):
        import archive_edit

        original = archive_edit._write
        before = self.manifest()

        def fail_once(path, data):
            if path.name == "analysis-index.json":
                raise OSError("disk full")
            original(path, data)

        with patch("archive_edit._write", side_effect=fail_once):
            with self.assertRaises(ValueError):
                self.submit()
        self.assertEqual(self.manifest(), before)


if __name__ == "__main__":
    unittest.main()
