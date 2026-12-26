"""A cloud plan can only drive a clean, local mirror of public ReadPaper."""

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import time
from types import SimpleNamespace

import pytest

from paperflow import cloud_bridge as bridge
from paperflow import readpaper_sync as sync
from paperflow.utils import atomic_json

PAPER, DOI = "arxiv:2601.12345", "doi:10.1000/xyz"
REV = "f" * 40


def manifest():
    return dict(
        schema=1,
        revision=REV,
        jobs=[
            dict(uid=uid, token=token * 64, local_pdf=uid == PAPER, priority=uid == PAPER)
            for uid, token in [(PAPER, "a"), (DOI, "b")]
        ],
        checked_at=datetime.now(timezone.utc).isoformat(),
        pending=["a" * 64, "b" * 64],
    )


@pytest.fixture
def client(tmp_path, monkeypatch):
    vault = tmp_path / "private"
    config = dict(
        enabled=True,
        branch="main",
        upstream="origin/main",
        repository=str(tmp_path / "checkout"),
        id="v1",
        provider="test",
    )
    atomic_json(sync._file(vault, "config.json"), config)
    path = tmp_path / "machine.json"
    atomic_json(path, dict(host="cloud", client="1" * 32))
    monkeypatch.setattr(bridge, "_config", lambda v: path)
    plan = manifest()
    events = []

    def transport(host, payload):
        assert host == "cloud" and set(payload) == {"op", "client", "done", "paused"}
        assert str(tmp_path) not in json.dumps(payload)
        pending = [
            j["token"]
            for j in plan["jobs"]
            if j["token"] not in payload["done"] + payload["paused"]
        ]
        return {**plan, "pending": pending}

    def git(repo, *args):
        events.append(args[0])
        return {
            "symbolic-ref": "main",
            "status": "",
            "remote": bridge.ORIGIN,
            "rev-parse": ("origin/main" if args[-1] == "@{upstream}" else REV),
            "fetch": "",
        }[args[0]]

    def update(repo, vault, uid, *args, **kwargs):
        events.append(uid)
        if uid == DOI:
            raise sync.NoLocalPDF("No eligible source")
        return {"pdf_sha256": "c" * 64}

    # The protocol runs on every test OS. Only POSIX installations support
    # the private OpenSSH binding, tested separately from document handling.
    monkeypatch.setattr(bridge, "_settings", lambda v: json.loads(path.read_bytes()))
    monkeypatch.setattr(bridge, "_transport", transport)
    monkeypatch.setattr(sync, "_git", git)
    monkeypatch.setattr(
        sync,
        "load_workspace_settings",
        lambda v: (
            None,
            SimpleNamespace(downloads=SimpleNamespace(enabled=True, max_pdf_size_mb=100)),
        ),
    )
    monkeypatch.setattr(
        sync,
        "_catalog",
        lambda repo: {u: dict(paper_uid=u, pdf_state="link-only") for u in (PAPER, DOI)},
    )
    monkeypatch.setattr(sync, "_update_paper", update)
    monkeypatch.setattr(sync, "sync_catalog", lambda *_: events.append("index"))
    monkeypatch.setattr(sync, "sync_notes_without_pdf", lambda *_: events.append("notes"))
    return vault, plan, events


def test_delivery_is_incremental_and_does_not_pull_or_publish(client):
    vault, plan, events = client
    sync.refresh(vault, catch_up=True)
    state = sync.status(vault)
    assert not state["errors"] and set(state["papers"]) == {PAPER}
    assert set(state["cloud_done"]) == {PAPER, DOI}
    assert events[-4:] == [PAPER, DOI, "notes", "index"]
    sync.refresh(vault, catch_up=True)
    assert events.count("index") == 1
    plan["jobs"][0]["token"] = "d" * 64
    sync.refresh(vault, catch_up=True)
    assert events.count(PAPER) == 2 and events.count(DOI) == 1
    assert not {"pull", "push", "fetch"} & set(events)
    plan["revision"] = "e" * 40
    sync.refresh(vault, catch_up=True)
    state = sync.status(vault)
    assert "checkout" in state["errors"] and state["revision"] == REV and events.count("fetch") == 1
    assert state["cloud_done"][PAPER] == "d" * 64
    plan["revision"] = REV
    sync.refresh(vault, catch_up=True)
    assert not sync.status(vault)["errors"] and events.count("index") == 2


def test_failure_backoff_and_paused_papers_survive_reconnect(client, monkeypatch):
    vault, plan, events = client

    def fail(repo, vault, uid, *args, reserve):
        if uid == DOI:
            raise sync.NoLocalPDF("Ineligible")
        reserve("public-source")
        events.append("download")
        raise ValueError("failed")

    monkeypatch.setattr(sync, "_update_paper", fail)
    for _ in range(3):
        sync.refresh(vault, catch_up=True)
    state = sync.status(vault)
    assert state["cloud_paused"] == {PAPER: "a" * 64}
    assert set(state["errors"]) == {PAPER} and events.count("download") == 2
    plan["checked_at"] = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    sync.refresh(vault, catch_up=True)
    assert set(sync.status(vault)["errors"]) == {PAPER, "checkout"}
    plan["checked_at"] = manifest()["checked_at"]
    sync.refresh(vault, catch_up=True)
    assert set(sync.status(vault)["errors"]) == {PAPER}
    assert events.count("download") == 2 and events.count("index") == 2


def test_invalid_binding_manifest_and_payload_rejected(client, monkeypatch):
    vault, plan, events = client
    with pytest.raises(ValueError):
        bridge.request(vault, dict(op="sync", done=[], paused=[], note="private"))
    with pytest.raises(ValueError):
        bridge.request(vault, dict(op="receipt", id=1, sha256="f" * 64))
    plan["jobs"][1]["uid"] = PAPER.upper()
    with pytest.raises(ValueError, match="Repeated"):
        bridge.plan(vault, {})
    monkeypatch.setattr(bridge, "_transport", lambda *_: {**manifest(), "pending": []})
    with pytest.raises(ValueError, match="disagree"):
        bridge.plan(vault, {})
    assert not events


def test_invalid_machine_alias_cannot_change_ssh_options(tmp_path, monkeypatch):
    vault = tmp_path
    path = tmp_path / "invalid.json"
    monkeypatch.setattr(bridge, "_config", lambda v: path)
    atomic_json(bridge._config(vault), dict(host="-oProxyCommand=anything", client="1" * 32))
    with pytest.raises(ValueError, match="binding"):
        bridge._settings(vault)


def test_dashboard_preserves_local_changes(tmp_path: Path, monkeypatch):
    from paperflow import workspace

    settings = SimpleNamespace(paths=SimpleNamespace(dashboard=SimpleNamespace(root="overview")))
    monkeypatch.setattr(workspace, "load_workspace_settings", lambda v: (None, settings))
    discovery = dict(
        schema_version=1,
        status="ok",
        updates=[],
        generated_at="2026-12-25T17:05:42+00:00",
        candidates=[dict(paper_uid=PAPER, title="[[link]] <tag>\n# new", version=1)],
    )
    # A narrow Windows locale cannot encode Chinese inside a strftime format.
    # Make that failure visible on runners with a UTF-8 locale as well.
    original = time.strftime

    def narrow_strftime(fmt, *args):
        fmt.encode("cp1252")
        return original(fmt, *args)

    monkeypatch.setattr(time, "strftime", narrow_strftime)
    assert bridge.report(tmp_path, discovery) == "updated"
    target = tmp_path / "overview/PaperFlow Discovery.md"
    content = target.read_text(encoding="utf-8")
    assert "2026-12-26 01:05 北京时间" in content
    assert "[[link]]" not in content and "<tag>" not in content
    assert bridge.report(tmp_path, discovery) == "unchanged"
    target.write_text("user edits", encoding="utf-8")
    assert bridge.report(tmp_path, discovery) == "local-edits"
    assert target.read_text(encoding="utf-8") == "user edits"
