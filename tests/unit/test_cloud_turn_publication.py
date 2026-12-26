"""An opted-in local outbox can use SSH without running a second Git publisher."""

import json
from pathlib import Path

import pytest

from paperflow import cloud_turn
from paperflow import readpaper_publication as pub
from paperflow.utils import atomic_json

REMOTE = "https://github.com/threeyang3/ReadPaper.git"
TURN = {
    "id": "f" * 64,
    "paper_uid": "arxiv:2601.01234",
    "pdf_sha256": "b" * 64,
    "source_version": 1,
    "provider": "chatgpt-web",
    "producer": "gpt-pro",
    "protocol": "paperflow.discussion.v1",
    "model": "Example",
    "section": "problem",
    "question": "如何验证？",
    "answer": "## 分析\n\n测试用公开内容。",
    "local_date": "2026-12-25",
    "discussed_at": "2026-12-25T01:02:03+00:00",
}


@pytest.fixture
def outbox(tmp_path: Path, monkeypatch):
    vault = tmp_path / "client"
    repo = tmp_path / "checkout"
    repo.mkdir()
    config = {
        "enabled": True,
        "since": "2026-12-01T00:00:00Z",
        "remote": REMOTE,
        "repository": str(repo),
    }
    atomic_json(pub._settings(vault), config)
    folder = pub._outbox(vault, config)
    turn = TURN.copy()
    pub._enqueue(folder, turn)
    job = folder / "pending" / (turn["id"] + ".json")
    atomic_json(
        repo / "catalog.json", {"schema_version": 1, "papers": [{"paper_uid": turn["paper_uid"]}]}
    )

    def git(path, *args, **kwargs):
        assert path == repo and args[0] in {"remote", "symbolic-ref", "rev-parse", "status"}
        assert not kwargs.get("authenticated")
        return {"remote": REMOTE, "symbolic-ref": "main", "rev-parse": "a" * 40, "status": ""}[
            args[0]
        ]

    monkeypatch.setattr(pub, "_git", git)
    monkeypatch.setattr(pub, "_publish", lambda *_: pytest.fail("second Git writer"))
    monkeypatch.setattr(pub, "_read_turn", lambda *_: (turn, {"paper_title": "private metadata"}))
    monkeypatch.setattr(pub.cloud_bridge, "active", lambda root: True)
    monkeypatch.setattr(pub.cloud_bridge, "bound_at", lambda root: "2026-12-12T00:00:00Z")
    monkeypatch.setattr(
        pub.cloud_bridge, "request", lambda *_: pytest.fail("unexpected transmission")
    )
    return vault, repo, config, turn, job


def retry(vault, job):
    atomic_json(job, {**json.loads(job.read_bytes()), "retry_after": 0})
    pub.publish_pending(vault)


def test_queue_to_confirmed_commit(outbox, monkeypatch):
    vault, _, _, turn, job = outbox
    sent = []

    def request(root, payload):
        assert root == vault
        sent.append(payload)
        if payload["op"] == "publish":
            projection = payload["turn"]
            assert set(projection) == cloud_turn.FIELDS
            assert "private" not in json.dumps(payload)
            assert projection["answer"].startswith("### ")
            return {"id": turn["id"], "sha256": cloud_turn.validate(projection), "status": "queued"}
        assert set(payload) == {"op", "id", "sha256"}
        return {**payload, "status": "published", "commit": "c" * 40}

    monkeypatch.setattr(pub.cloud_bridge, "request", request)
    pub.publish_pending(vault)
    assert pub.configure_publication(vault, "status")["last_result"]["status"] == "queued"
    assert job.is_file()
    retry(vault, job)
    assert not job.exists()
    assert pub.configure_publication(vault, "status")["last_result"]["commit"] == "c" * 40
    assert [p["op"] for p in sent] == ["publish", "receipt"]


def test_unknown_outcome_does_not_fallback_or_leak(outbox, monkeypatch):
    vault, _, _, _, job = outbox

    def fail(*_):
        raise ValueError("private text in transport exception")

    monkeypatch.setattr(pub.cloud_bridge, "request", fail)
    pub.publish_pending(vault)
    assert "private" not in job.read_text()
    assert "cloud_sha256" in json.loads(job.read_bytes())
    monkeypatch.setattr(pub.cloud_bridge, "active", lambda _: False)
    retry(vault, job)
    assert "fallback disabled" in job.read_text()
    monkeypatch.setattr(pub.cloud_bridge, "active", lambda _: True)
    monkeypatch.setattr(
        pub.cloud_bridge,
        "request",
        lambda _, p: {**p, "id": "wrong", "status": "published", "commit": "a" * 40},
    )
    retry(vault, job)
    assert "does not match" in job.read_text()


def test_pause_not_public_or_untrusted_source(outbox):
    vault, repo, config, _, job = outbox
    pub.configure_publication(vault, "pause")
    pub.publish_pending(vault)
    assert "error" not in json.loads(job.read_bytes())
    atomic_json(pub._settings(vault), config)
    atomic_json(repo / "catalog.json", {"schema_version": 1, "papers": []})
    retry(vault, job)
    assert "keeping the reply local" in job.read_text()
    with pytest.raises(ValueError):
        pub._cloud_checkout({**config, "remote": "https://example.invalid/other/private"})


def test_history_uses_local_clean_mirror(outbox, monkeypatch):
    vault, repo, config, _, job = outbox

    def history(root, stage):
        assert stage == repo and root == vault
        return [], {"matched": 1, "missing": 0, "errors": {}}

    monkeypatch.setattr(pub, "missing_history", history)
    info = pub._reconcile(vault, config, job.parent.parent)
    assert (info["matched"], info["checked_commit"], info["state"]) == (1, "a" * 40, "complete")


@pytest.mark.parametrize(
    "sensitive",
    [
        "USER_NOTES_START",
        "![[private.png]]",
        "https://example.org/?token=test",
        "/Users/local/notes.md",
        "C:\\Users\\Test\\private",
        "password: private",
    ],
)
def test_private_content_checked_before_ssh(outbox, sensitive):
    vault, _, _, turn, job = outbox
    turn["answer"] = sensitive
    pub.publish_pending(vault)
    assert "privacy" in job.read_text() and "cloud_sha256" not in job.read_text()


@pytest.mark.parametrize("since", ["2026-12-01T00:00:00Z", "2026-12-30T00:00:00Z"])
def test_old_missing_or_queued_private_history_not_replayed(outbox, monkeypatch, since):
    vault, _, config, turn, job = outbox
    config["since"] = since
    atomic_json(pub._settings(vault), config)
    turn["discussed_at"] = (
        "2026-12-11T00:00:00Z" if since.startswith("2026-12-01") else TURN["discussed_at"]
    )
    item = json.loads(job.read_bytes())
    job.unlink()
    monkeypatch.setattr(
        pub, "missing_history", lambda *_: ([item], {"matched": 0, "missing": 1, "errors": {}})
    )
    history = pub._reconcile(vault, config, job.parent.parent)
    assert history["review_required"] == 1 and not job.exists()
    atomic_json(job, item)
    pub.publish_pending(vault)
    assert json.loads(job.read_bytes())["review_required"] is True
    assert pub.configure_publication(vault, "status")["cloud_only"] is True
    monkeypatch.setattr(pub.cloud_bridge, "active", lambda _: False)
    with pytest.raises(ValueError, match="Restore"):
        pub.configure_publication(vault, "resume")
    atomic_json(job, item)
    pub.publish_pending(vault)
    assert "fallback disabled" in job.read_text()
