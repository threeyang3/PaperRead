"""Offline delivery planning and SSH document-boundary checks."""

import importlib
from io import BytesIO
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

# bridge adjusts its path to find its peers under python -I. Keep that local to import.
with patch.object(sys, "path", sys.path.copy()):
    planner = importlib.import_module("planner")
    bridge = importlib.import_module("bridge")

REVISION = "a" * 40
FIRST, SECOND, OTHER = "arxiv:2601.01234", "arxiv:2601.01235", "doi:10.1000/test"
CLIENT = "a" * 32


def fixture():
    catalog, analysis = dict(schema_version=1, papers=[]), dict(schema_version=1, entries=[])
    tree = {"truncated": False, "tree": []}
    for index, uid in enumerate((FIRST, SECOND, OTHER)):
        folder = f"papers/paper-{index}"
        tree["tree"].append({"type": "tree", "path": folder, "sha": str(index + 1) * 40})
        catalog["papers"].append(
            {
                "paper_uid": uid,
                "metadata_path": folder + "/metadata.json",
                "pdf_state": "archived" if uid == SECOND else "link-only",
                "title": "Synthetic catalog title",
                "year": 2026,
            }
        )
        body = "<!-- paperflow-mcp-start -->" if uid == SECOND else "ordinary note"
        analysis["entries"].append(
            {
                "paper_uid": uid,
                "kind": "discussion",
                "path": folder + "/notes/dialogue.md",
                "provider": None,
                "model": None,
                "analyzed_at": None,
                "source_version": None,
                "pdf_sha256": None,
                "sha256": "e" * 64,
                "sections": [{"heading": "Test", "text": body}],
            }
        )
    return catalog, analysis, tree


class PlannerTests(unittest.TestCase):
    def test_priority_local_pdf_and_incremental_tokens(self):
        catalog, analysis, tree = fixture()

        def current():
            return planner.jobs(catalog, analysis, tree)

        queue = current()
        self.assertEqual([row["uid"] for row in queue], [SECOND, FIRST, OTHER])
        self.assertEqual([row["priority"] for row in queue], [True, False, False])
        self.assertEqual([row["local_pdf"] for row in queue], [False, True, False])
        for row in queue:
            self.assertEqual(set(row), {"uid", "priority", "token", "local_pdf"})
            self.assertRegex(row["token"], r"^[0-9a-f]{64}$")
        catalog["papers"][0] = dict(reversed(list(catalog["papers"][0].items())))
        tree["tree"].reverse()
        self.assertEqual(current(), queue)
        tree["tree"][1]["sha"] = "b" * 40  # note changed in SECOND's directory
        changed = current()
        self.assertNotEqual(queue[0]["token"], changed[0]["token"])
        self.assertEqual(queue[1:], changed[1:])
        catalog["papers"][0]["title"] = "Corrected title"
        edited = current()
        self.assertNotEqual(edited[1]["token"], changed[1]["token"])
        self.assertEqual(edited[0], changed[0])
        self.assertEqual(edited[2], changed[2])

    def test_invalid_or_incomplete_catalog(self):
        catalog, analysis, tree = fixture()
        for invalid in (
            {"truncated": True},
            {"tree": []},
            {"tree": [*tree["tree"][:-1], {**tree["tree"][-1], "type": "blob"}]},
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                planner.jobs(catalog, analysis, {**tree, **invalid})
        catalog["papers"].append({**catalog["papers"][-1], "paper_uid": OTHER.upper()})
        with self.assertRaises(ValueError):
            planner.jobs(catalog, analysis, tree)

    def test_one_public_revision_cached_and_kept_after_failure(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        catalog, analysis, tree = fixture()
        revision = self.enterContext(
            patch.object(planner.snapshot, "_revision", return_value=REVISION)
        )
        fetch = self.enterContext(
            patch.object(planner.snapshot, "_get", side_effect=[catalog, analysis, tree])
        )
        plan = planner.refresh(root)
        revision.assert_called_once_with(live_main=True)
        self.assertEqual(
            [args.args[0] for args in fetch.call_args_list],
            [planner.snapshot.RAW, planner.snapshot.RAW, planner.snapshot.API],
        )
        for request in fetch.call_args_list:
            self.assertIn(REVISION, request.args[1])
        self.assertEqual(json.loads((root / "plan.json").read_bytes()), plan)
        self.assertEqual((root / "plan.json").stat().st_mode & 0o777, 0o640)
        self.assertEqual(planner.refresh(root)["jobs"], plan["jobs"])
        self.assertEqual(fetch.call_count, 3)
        previous = {path.name: path.read_bytes() for path in root.iterdir()}
        revision.return_value = "b" * 40
        for responses in (
            [TimeoutError()],
            [catalog, analysis, {**tree, "truncated": True}],
            [catalog, {"schema_version": 1, "entries": []}],
        ):
            fetch.side_effect = responses
            with self.assertRaises((TimeoutError, ValueError)):
                planner.refresh(root)
            self.assertEqual(previous, {path.name: path.read_bytes() for path in root.iterdir()})
        with patch.object(planner.os, "replace", side_effect=OSError()), self.assertRaises(OSError):
            planner.save(root / "plan.json", {"jobs": []})
        self.assertEqual(previous, {path.name: path.read_bytes() for path in root.iterdir()})


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for name in ("public", "clients", "discovery"):
            (self.root / name).mkdir()
        self.path = self.root / "public/plan.json"
        self.client = self.root / "clients" / (CLIENT + ".json")
        self.plan = {"schema": 1, "revision": REVISION, "jobs": planner.jobs(*fixture())}
        self.request = dict(op="sync", client=CLIENT, done=[], paused=[])
        planner.save(self.path, self.plan)

    def test_fresh_and_stale_receipts_client_isolation_and_resume(self):
        first, second, third = [job["token"] for job in self.plan["jobs"]]
        request = {**self.request, "done": [first, first, "f" * 64], "paused": [second]}
        answer = bridge.process(request, self.root)
        self.assertEqual(answer["pending"], [third])
        self.assertEqual(answer["paused"], [second])
        self.assertIsNone(answer["discovery"])
        self.assertEqual(bridge.process(request, self.root), answer)
        self.assertEqual(self.client.stat().st_mode & 0o777, 0o600)
        saved = self.client.read_bytes()
        self.assertEqual(
            json.loads(saved),
            dict(revision=REVISION, pending=[third], paused=[second], done=[first]),
        )
        report = {"schema_version": 1, "status": "partial", "checked": 2}
        planner.save(self.root / "discovery/discovery.json", report)
        another = bridge.process({**self.request, "client": "b" * 32}, self.root)
        self.assertEqual(another["pending"], [first, second, third])
        self.assertEqual(another["discovery"], report)
        self.assertEqual(self.client.read_bytes(), saved)
        self.plan["jobs"][0]["token"] = "0" * 64
        planner.save(self.path, self.plan)
        next_sync = bridge.process({**request, "paused": []}, self.root)
        self.assertEqual(next_sync["pending"], ["0" * 64, second, third])
        self.assertNotIn(first, self.client.read_text())

    def test_invalid_optional_report_does_not_block_delivery(self):
        for raw in (b"{", b"[]", b'{"score":NaN}', b" " * (512 * 1024) + b"{}"):
            (self.root / "discovery/discovery.json").write_bytes(raw)
            result = bridge.process(self.request, self.root)
            self.assertIsNone(result["discovery"])
            self.assertEqual(len(result["pending"]), 3)

    def test_request_allowlist_and_no_private_fields(self):
        for patch_data in (
            {"op": "other"},
            {"client": "../outside"},
            {"client": None},
            {"client": "a" * 31},
            {"private": "note"},
            {"done": "f" * 64},
            {"paused": ["z" * 64]},
            {"done": ["a" * 64] * 2501},
            {"paused": [None]},
            {"op": "publish"},
            {"op": "receipt"},
        ):
            with self.subTest(field=list(patch_data)), self.assertRaises(ValueError):
                bridge.process({**self.request, **patch_data}, self.root)
        self.assertEqual(list(self.client.parent.iterdir()), [])

    def test_bounded_stdin_and_output_with_constant_error(self):
        self.enterContext(patch.object(bridge, "ROOT", self.root))

        def invoke(data, *, fail=True):
            source, output = BytesIO(data), BytesIO()
            with patch.object(
                bridge,
                "sys",
                SimpleNamespace(
                    stdin=SimpleNamespace(buffer=source), stdout=SimpleNamespace(buffer=output)
                ),
            ):
                if not fail:
                    bridge.main()
                    return json.loads(output.getvalue())
                with self.assertRaises(SystemExit) as exc:
                    bridge.main()
                self.assertEqual(exc.exception.code, "PaperFlow request unavailable")
                self.assertTrue(exc.exception.__suppress_context__)
                self.assertEqual(output.getvalue(), b"")
                self.assertLessEqual(source.tell(), 384 * 1024 + 1)

        good = json.dumps(self.request).encode()
        for bad in [
            b"[]",
            b"null",
            b"{",
            b'{"op":"sync","private":"never echo"}',
            good + b" " * (400 * 1024),
        ]:
            invoke(bad)
        self.assertFalse(self.client.exists())
        with patch.object(bridge, "process", return_value={"private": "x" * (2 * 1024 * 1024)}):
            invoke(good)
        self.assertEqual(invoke(good, fail=False)["jobs"], self.plan["jobs"])


if __name__ == "__main__":
    unittest.main()
