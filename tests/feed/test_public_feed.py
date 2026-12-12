from __future__ import annotations

import json
import shutil
import subprocess
import tarfile
from pathlib import Path
from unittest.mock import patch

import pytest
import respx
import httpx
import fitz
import zstandard

from paperflow.data.records import (
    AIAnalysisRecord,
    AnalysisIdentity,
    RawPaperRecord,
    UserPaperRecord,
)
from paperflow.feed import (
    auto_publish_feed,
    build_feed,
    create_snapshot,
    feed_git_status,
    init_feed_repository,
    scan_feed,
    sync_feed,
    validate_feed,
)
from paperflow.feed.git_ops import _git, normalize_github_repository_url
from paperflow.feed.subscriber import _acquire, _download_linked_pdf
from paperflow.community.publisher import build_outbox, build_pr_tree, immutable_snapshot
from paperflow.zotero.standalone_sync import sync_core_feed
from paperflow.workspace import (
    WorkspaceSettings,
    default_workspace_dict,
    init_workspace,
    install_workspace_resources,
    load_workspace_settings,
)


def _settings() -> WorkspaceSettings:
    data = default_workspace_dict()
    data["publishing"].update(
        {
            "enabled": True,
            "feed_id": "test-feed",
            "name": "Test PaperFlow Feed",
            "publisher_name": "Test Publisher",
            "publisher_url": "https://example.test",
            "data_license": "CC0-1.0",
            "pdf_policy": "link-only",
            "include_pdf_files": False,
        }
    )
    return WorkspaceSettings.model_validate(data)


def _workspace(tmp_path: Path) -> tuple[Path, str]:
    root = tmp_path / "publisher"
    raw = RawPaperRecord(
        paper_uid="arxiv:2607.00001",
        source="arxiv",
        source_id="2607.00001",
        source_version=1,
        metadata={
            "paper_title": "Safe public paper",
            "paper_pdf_url": "https://arxiv.org/pdf/2607.00001",
            "paper_abs_url": "https://arxiv.org/abs/2607.00001",
        },
    )
    identity = AnalysisIdentity(
        provider="mock",
        model="deterministic-v1",
        profile="full_analysis",
        prompt_version="paper-analysis-v2",
        source_content_hash="content",
    )
    ai = AIAnalysisRecord(
        paper_uid=raw.paper_uid,
        analysis_id=identity.analysis_id,
        identity=identity,
        analyzed_at="2026-07-17T12:00:00+08:00",
        status="complete",
        analysis={"ai_summary_short": "Public analysis"},
    )
    raw_path = root / ".paperflow/data/raw/arxiv/2607.00001/v1.json"
    ai_path = (
        root
        / ".paperflow/data/ai/full_analysis/2607.00001/v1"
        / f"{ai.analysis_id}.json"
    )
    raw_path.parent.mkdir(parents=True)
    ai_path.parent.mkdir(parents=True)
    raw_path.write_text(raw.model_dump_json(indent=2), encoding="utf-8")
    ai_path.write_text(ai.model_dump_json(indent=2), encoding="utf-8")
    user = UserPaperRecord(
        paper_uid=raw.paper_uid,
        user={"user_priority": 5, "user_notes": "private"},
    )
    user_path = root / ".paperflow/data/user/2607.00001.yaml"
    user_path.parent.mkdir(parents=True)
    user_path.write_text(user.model_dump_json(indent=2), encoding="utf-8")
    repository_root = Path(__file__).parents[2]
    schema_dir = root / "schemas"
    schema_dir.mkdir()
    for name in [
        "raw-paper.schema.json",
        "ai-analysis.schema.json",
        "feed.schema.json",
        "community-contribution.schema.json",
        "community-profile.schema.json",
        "community-retraction.schema.json",
        "community-manifest.schema.json",
    ]:
        shutil.copy2(repository_root / "schemas" / name, schema_dir / name)
    return root, identity.analysis_id


def test_remote_feed_clone_does_not_open_a_windows_console(tmp_path: Path) -> None:
    destination = tmp_path / "feed"
    with patch("paperflow.feed.subscriber.subprocess.run") as run:
        run.return_value.returncode = 0
        assert _acquire("https://example.test/feed.git", "main", destination) == destination

    assert run.call_args.kwargs["creationflags"] == getattr(subprocess, "CREATE_NO_WINDOW", 0)


def test_build_validate_and_sync_feed_without_user_data(tmp_path: Path) -> None:
    publisher, analysis_id = _workspace(tmp_path)
    feed = tmp_path / "feed"

    result = build_feed(publisher, _settings(), feed)

    assert result["paper_count"] == 1
    assert result["analysis_count"] == 1
    assert (feed / "feed.yaml").read_text(encoding="utf-8").startswith(
        "feed_schema_version: 2"
    )
    assert validate_feed(feed)["ok"]
    assert scan_feed(feed) == []
    all_text = "\n".join(
        path.read_text(encoding="utf-8", errors="ignore")
        for path in feed.rglob("*")
        if path.is_file()
    )
    assert "user_priority" not in all_text
    assert "private" not in all_text
    assert not list(feed.rglob("*.pdf"))
    assert (feed / ".gitattributes").read_text(encoding="utf-8") == (
        "* text=auto eol=lf\n"
    )

    subscriber = tmp_path / "subscriber"
    sync = sync_feed(
        subscriber,
        url=str(feed),
        name="community",
        trust="metadata-and-ai",
    )
    assert sync["created"] == 2
    assert sync["user_records_modified"] == 0
    assert sync["remote_code_executed"] is False
    assert list((subscriber / ".paperflow/data/raw/subscriptions").rglob("*.json"))
    assert list((subscriber / ".paperflow/data/ai/subscriptions").rglob(f"{analysis_id}.json"))
    repeated = sync_feed(
        subscriber,
        url=str(feed),
        name="community",
        trust="metadata-and-ai",
    )
    assert repeated["created"] == 0
    assert repeated["reused"] == 2


def test_standalone_core_sync_preserves_feed_contract(tmp_path: Path) -> None:
    publisher, analysis_id = _workspace(tmp_path)
    feed = tmp_path / "feed"
    build_feed(publisher, _settings(), feed)

    core = tmp_path / "core"
    result = sync_core_feed(core, url=str(feed), name="core-feed", trust="metadata-and-ai")
    assert result["created"] == 2
    assert result["remote_code_executed"] is False
    assert list((core / "data/raw/subscriptions").rglob("*.json"))
    assert list((core / "data/ai/subscriptions").rglob(f"{analysis_id}.json"))
    inbox = core / "data/subscriptions/inbox/arxiv_2607.00001.json"
    assert inbox.is_file()
    inbox_record = json.loads(inbox.read_text(encoding="utf-8"))
    assert inbox_record["status"] == "pending-confirmation"
    assert inbox_record["created_at"].endswith("+00:00")
    assert inbox_record["updated_at"].endswith("+00:00")
    assert inbox_record["artifact_permission"] == "REMOTE_READ_ONLY"
    repeated = sync_core_feed(core, url=str(feed), name="core-feed", trust="metadata-and-ai")
    assert repeated["created"] == 0
    assert repeated["reused"] == 2
    assert json.loads(inbox.read_text(encoding="utf-8"))["status"] == "pending-confirmation"
    assert not (core / ".paperflow").exists()


@pytest.mark.skipif(shutil.which("git") is None, reason="Git not installed")
def test_feed_validates_after_windows_autocrlf_clone(tmp_path: Path) -> None:
    publisher, _ = _workspace(tmp_path)
    feed = tmp_path / "feed"
    build_feed(publisher, _settings(), feed)
    subprocess = __import__("subprocess")
    for command in [
        ["git", "init", "-b", "main"],
        ["git", "config", "user.name", "PaperFlow Test"],
        ["git", "config", "user.email", "paperflow@example.invalid"],
        ["git", "add", "."],
        ["git", "commit", "-m", "fixture"],
    ]:
        subprocess.run(command, cwd=feed, check=True, capture_output=True)
    clone = tmp_path / "clone"
    subprocess.run(
        [
            "git",
            "-c",
            "core.autocrlf=true",
            "clone",
            str(feed),
            str(clone),
        ],
        check=True,
        capture_output=True,
    )

    assert validate_feed(clone)["checksums"] == "ok"


def test_publisher_does_not_republish_subscription_cache(
    tmp_path: Path,
) -> None:
    publisher, _ = _workspace(tmp_path)
    subscribed_raw = (
        publisher
        / ".paperflow/data/raw/subscriptions/community/arxiv_9999.00001/v1.json"
    )
    subscribed_ai = (
        publisher
        / ".paperflow/data/ai/subscriptions/community/arxiv_9999.00001/analysis.json"
    )
    subscribed_raw.parent.mkdir(parents=True)
    subscribed_ai.parent.mkdir(parents=True)
    subscribed_raw.write_text(
        '{"paper_uid":"arxiv:9999.00001","source":"arxiv",'
        '"source_id":"9999.00001","source_version":1,"metadata":{}}',
        encoding="utf-8",
    )
    subscribed_ai.write_text(
        '{"paper_uid":"arxiv:9999.00001","analysis_id":"remote"}',
        encoding="utf-8",
    )

    result = build_feed(publisher, _settings(), tmp_path / "feed")

    assert result["paper_count"] == 1
    assert result["analysis_count"] == 1
    text = (tmp_path / "feed/manifests/papers.jsonl").read_text(
        encoding="utf-8"
    )
    assert "9999.00001" not in text


def test_rendered_markdown_edits_cannot_change_published_ai_analysis(
    tmp_path: Path,
) -> None:
    publisher, _ = _workspace(tmp_path)
    feed = tmp_path / "feed"
    build_feed(publisher, _settings(), feed)
    analysis_manifest = json.loads(
        (feed / "manifests/analyses.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()[0]
    )
    published_ai = feed / analysis_manifest["path"]
    before = published_ai.read_bytes()
    note = publisher / "10 Papers/2026/2607.00001.md"
    note.parent.mkdir(parents=True)
    note.write_text(
        "---\ntype: paper\n---\n\nLocally rewritten analysis and user notes.\n",
        encoding="utf-8",
    )

    build_feed(publisher, _settings(), feed)

    assert published_ai.read_bytes() == before
    assert b"Locally rewritten" not in published_ai.read_bytes()


def test_community_annotation_round_trip_renders_read_only_local_note(
    tmp_path: Path,
) -> None:
    publisher, _ = _workspace(tmp_path)
    snapshot = immutable_snapshot(
        {
            "contribution_id": "ann-roundtrip",
            "paper_uid": "arxiv:2607.00001",
            "kind": "passage-comment",
            "body": "A published annotation comment.",
            "tags": ["method"],
            "anchor": {
                "pdf_version": 1,
                "pdf_sha256": "a" * 64,
                "page": 2,
                "exact_quote": "A short verified quote.",
            },
            "created_at": "2026-07-20T10:00:00+08:00",
        },
        creator="threeyang3",
        license_name="CC-BY-4.0",
    )
    build_outbox(publisher, snapshot, dry_run=False)
    settings = _settings()
    settings = settings.model_copy(
        update={
            "publishing": settings.publishing.model_copy(
                update={"include_community_contributions": True}
            )
        }
    )
    feed = tmp_path / "feed"
    build_feed(publisher, settings, feed)
    subscriber = tmp_path / "subscriber"

    result = sync_feed(
        subscriber,
        url=str(feed),
        name="community",
        trust="metadata-and-ai",
        capabilities=["raw", "ai", "community"],
    )

    assert result["community"]["accepted"] == 1
    assert result["community"]["private_user_records_modified"] == 0
    note = (
        subscriber
        / "70 Community/Unclassified/arxiv_2607.00001.community.md"
    )
    assert note.is_file()
    text = note.read_text(encoding="utf-8")
    assert "# 社区观点 · Safe public paper" in text
    assert "### 段落评论 · @threeyang3" in text
    assert "passage-comment" not in text
    assert "A published annotation comment." in text
    assert "A short verified quote." in text
    assert not (subscriber / ".paperflow/data/user").exists()


def test_standalone_core_community_subscription_isolated_from_user_data(
    tmp_path: Path,
) -> None:
    publisher, _ = _workspace(tmp_path)
    snapshot = immutable_snapshot(
        {
            "contribution_id": "core-ann-roundtrip",
            "paper_uid": "arxiv:2607.00001",
            "kind": "passage-comment",
            "body": "Core community subscription comment.",
            "tags": ["method"],
            "anchor": {
                "pdf_version": 1,
                "pdf_sha256": "a" * 64,
                "page": 2,
                "exact_quote": "A short verified quote.",
            },
            "created_at": "2026-07-20T10:00:00+08:00",
        },
        creator="threeyang3",
        license_name="CC-BY-4.0",
    )
    build_outbox(publisher, snapshot, dry_run=False)
    settings = _settings().model_copy(
        update={
            "publishing": _settings().publishing.model_copy(
                update={"include_community_contributions": True}
            )
        }
    )
    feed = tmp_path / "core-feed"
    build_feed(publisher, settings, feed)
    core = tmp_path / "core"
    result = sync_core_feed(
        core,
        url=str(feed),
        name="core-community",
        trust="metadata-and-ai",
        capabilities=["raw", "ai", "community"],
    )
    assert result["community"]["accepted"] == 1
    assert list((core / "data/community/subscriptions").rglob("r1.json"))
    note = core / "documents/zotero/arxiv_2607.00001.community.md"
    assert note.is_file()
    assert "Core community subscription comment." in note.read_text(encoding="utf-8")
    assert not (core / "data/user").exists() or not list((core / "data/user").rglob("*"))


def test_feed_build_uses_installed_workspace_schemas(tmp_path: Path) -> None:
    publisher, _ = _workspace(tmp_path)
    installed = publisher / ".paperflow/schemas"
    installed.parent.mkdir(parents=True, exist_ok=True)
    (publisher / "schemas").replace(installed)
    feed = tmp_path / "feed"

    result = build_feed(publisher, _settings(), feed)

    schema = json.loads(
        (feed / "schemas/feed.schema.json").read_text(encoding="utf-8")
    )
    assert result["validation"]["ok"]
    assert schema["properties"]["feed_schema_version"]["enum"] == [1, 2]


@pytest.mark.skipif(shutil.which("git") is None, reason="Git not installed")
def test_auto_publish_is_idempotent_and_requires_persisted_authorization(
    tmp_path: Path,
) -> None:
    publisher, _ = _workspace(tmp_path)
    settings = _settings()
    settings = settings.model_copy(
        update={
            "publishing": settings.publishing.model_copy(
                update={
                    "repository_url": "https://github.com/example/paper-feed",
                }
            )
        }
    )
    feed = publisher / ".paperflow/publish/feed"
    init_feed_repository(
        feed,
        remote_url=settings.publishing.repository_url,
    )
    with pytest.raises(ValueError, match="persisted authorization"):
        auto_publish_feed(
            publisher,
            settings,
            push=False,
            confirmed_automation=False,
        )

    first = auto_publish_feed(
        publisher,
        settings,
        push=False,
        confirmed_automation=True,
    )
    second = auto_publish_feed(
        publisher,
        settings,
        push=False,
        confirmed_automation=True,
    )

    assert first["status"] == "committed"
    assert first["privacy_scan"] == "passed"
    assert second["status"] == "unchanged"
    assert second["published"] is False


@pytest.mark.skipif(shutil.which("git") is None, reason="Git not installed")
@pytest.mark.parametrize("case", ["unstaged", "staged", "ignored", "within-managed-folder"])
def test_unattended_publish_preserves_private_files_and_the_index(
    tmp_path: Path, case: str
) -> None:
    publisher, _ = _workspace(tmp_path)
    settings = _settings()
    settings.publishing.repository_url = "https://github.com/example/paper-feed"
    feed = publisher / ".paperflow/publish/feed"
    init_feed_repository(feed, remote_url=settings.publishing.repository_url)
    private = feed / ("feed.yaml" if case == "staged" else "private notes.md")
    if case == "within-managed-folder":
        private = feed / "papers/private notes.md"
        private.parent.mkdir()
    private.write_text("personal notes", encoding="utf-8")
    if case == "staged":
        subprocess.run(["git", "add", "--", private.name], cwd=feed, check=True)
    elif case == "ignored":
        (feed / ".git/info/exclude").write_text("private notes.md\n", encoding="utf-8")

    def index_entries() -> bytes:
        return subprocess.check_output(["git", "ls-files", "--stage"], cwd=feed)

    before = index_entries()
    with pytest.raises(ValueError, match="Automatic publishing paused"):
        auto_publish_feed(publisher, settings, push=False, confirmed_automation=True)
    assert index_entries() == before
    assert private.read_text(encoding="utf-8") == "personal notes"
    assert not (feed / "checksums/sha256.txt").exists()
    assert not (feed / ".git/refs/heads/main").exists()


@pytest.mark.skipif(shutil.which("git") is None, reason="Git not installed")
@pytest.mark.parametrize("case", ["other-branch", "different-push-url", "multiple-push-urls"])
def test_unattended_publish_checks_actual_git_destination_before_build(tmp_path: Path, case: str):
    publisher, _ = _workspace(tmp_path)
    settings = _settings()
    settings.publishing.repository_url = "https://github.com/example/paper-feed"
    feed = publisher / ".paperflow/publish/feed"
    init_feed_repository(
        feed, remote_url=settings.publishing.repository_url,
        branch="other" if case == "other-branch" else "main",
    )
    if case != "other-branch":
        add = ["git", "remote", "set-url", "--add", "--push", "origin"]
        if case == "multiple-push-urls":
            subprocess.run([*add, settings.publishing.repository_url + ".git"], cwd=feed, check=True)
        subprocess.run([*add, "https://github.com/example/other.git"], cwd=feed, check=True)
    with pytest.raises(ValueError, match="Automatic publishing paused"):
        auto_publish_feed(publisher, settings, push=False, confirmed_automation=True)
    assert not (feed / "feed.yaml").exists()


@pytest.mark.skipif(shutil.which("git") is None, reason="Git not installed")
@pytest.mark.parametrize("history", ["unborn", "aligned", "private", "missing-remote", "intervening"])
def test_auto_push_checks_history_even_when_the_tree_is_clean(tmp_path: Path, history: str):
    publisher, _ = _workspace(tmp_path)
    settings = _settings()
    settings.publishing.repository_url = "https://github.com/example/paper-feed"
    feed = publisher / ".paperflow/publish/feed"
    init_feed_repository(feed, remote_url=settings.publishing.repository_url)
    remote = ""
    if history != "unborn":
        auto_publish_feed(publisher, settings, push=False, confirmed_automation=True)
        remote = _git(feed, "rev-parse", "HEAD").stdout.strip()
        settings.publishing.name = "Changed Feed"

    def private_history():
        private = feed / "private.md"
        private.write_text("private notes", encoding="utf-8")
        _git(feed, "add", private.name)
        _git(feed, "commit", "-m", "local only")
        _git(feed, "rm", private.name)
        _git(feed, "commit", "-m", "remove local notes")
        assert not _git(feed, "status", "--porcelain").stdout

    if history in {"private", "missing-remote"}:
        private_history()
        if history == "missing-remote":
            remote = ""
    pushes = []

    def offline_git(path, *args, **kwargs):
        if args[0] == "ls-remote":
            assert args == ("ls-remote", "--refs", "origin", "refs/heads/main")
            if history == "intervening":
                private_history()
            output = f"{remote}\trefs/heads/main\n" if remote else ""
            return subprocess.CompletedProcess(args, 0, stdout=output)
        if args[0] == "push":
            pushes.append(args[-1])
            return subprocess.CompletedProcess(args, 0)
        return _git(path, *args, **kwargs)

    with patch("paperflow.feed.automation._git", side_effect=offline_git):
        if history in {"unborn", "aligned"}:
            result = auto_publish_feed(publisher, settings, push=True, confirmed_automation=True)
            assert result["pushed"]
            tip = _git(feed, "rev-parse", "HEAD").stdout.strip()
            assert pushes == [f"{tip}:refs/heads/main"]
        else:
            with pytest.raises(ValueError, match="Feed history"):
                auto_publish_feed(publisher, settings, push=True, confirmed_automation=True)
            assert not pushes


def test_privacy_scan_blocks_paths_secrets_user_notes_and_pdf(tmp_path: Path) -> None:
    feed = tmp_path / "unsafe"
    feed.mkdir()
    (feed / "unsafe.json").write_text(
        '{"user_priority": 5, "path": "C:/Users/alice/Vault", '
        '"token": "abcdefgh12345678", "body": "USER_NOTES_START"}',
        encoding="utf-8",
    )
    (feed / "paper.pdf").write_bytes(b"%PDF-1.7")
    (feed / "figure.PNG").write_bytes(b"local figure")
    (feed / "derived.json").write_text(
        '{"visual_assets": [{"path": "80 Attachments/figure.png"}]}', encoding="utf-8"
    )

    findings = scan_feed(feed)

    assert any("user field" in item for item in findings)
    assert any("absolute local path" in item for item in findings)
    assert any("possible secret" in item for item in findings)
    assert any("user notes" in item for item in findings)
    assert any("forbidden file" in item for item in findings)
    assert "forbidden file: figure.PNG" in findings
    assert "embedded or derived media: derived.json" in findings


@pytest.mark.parametrize("extra", [
    {"body": "<!-- USER_NOTES_START --> private"},
    {"body": '<img src="figure.png">'},
    {"extensions": {"context": [{"access_token": "private"}]}},
])
def test_community_snapshot_rejects_private_content(extra: dict) -> None:
    with pytest.raises(ValueError, match="privacy scan"):
        immutable_snapshot(
            {"paper_uid": "arxiv:2607.00001", "contribution_id": "public", "kind": "question", **extra},
            creator="reader", license_name="CC-BY-4.0",
        )


def test_outbox_and_pr_tree_preserve_immutable_revisions(tmp_path: Path) -> None:
    publisher, _ = _workspace(tmp_path)
    draft = {"paper_uid": "arxiv:2607.00001", "contribution_id": "public", "kind": "question"}
    snapshot = immutable_snapshot(draft, creator="reader", license_name="CC-BY-4.0")
    relative = build_outbox(publisher, snapshot, dry_run=False)["path"]
    outbox = publisher / ".paperflow/data/community/outbox" / relative
    before = outbox.read_bytes()
    build_outbox(publisher, snapshot, dry_run=False)
    replacement = immutable_snapshot(
        {**draft, "body": "An edited question"}, creator="reader", license_name="CC-BY-4.0"
    )
    for dry_run in (True, False):
        with pytest.raises(ValueError, match="immutable"):
            build_outbox(publisher, replacement, dry_run=dry_run)
    assert outbox.read_bytes() == before
    pr = tmp_path / "pr"
    build_pr_tree(publisher, pr, dry_run=False)
    assert (pr / relative).read_bytes() == before
    outbox.write_text(replacement.model_dump_json(), encoding="utf-8")
    with pytest.raises(ValueError, match="immutable"):
        build_pr_tree(publisher, pr, dry_run=False)
    assert (pr / relative).read_bytes() == before

    tampered = snapshot.model_copy(update={"body": "Unsigned edit"})
    outbox.write_text(tampered.model_dump_json(), encoding="utf-8")
    with pytest.raises(ValueError, match="content hash mismatch"):
        build_pr_tree(publisher, tmp_path / "candidate", dry_run=False)
    settings = _settings()
    settings.publishing.include_community_contributions = True
    with pytest.raises(ValueError, match="content hash mismatch"):
        build_feed(publisher, settings, tmp_path / "feed")
    assert not (tmp_path / "candidate").exists()
    assert not (tmp_path / "feed").exists()


def test_build_requires_license_and_link_only_policy(tmp_path: Path) -> None:
    publisher, _ = _workspace(tmp_path)
    data = default_workspace_dict()
    data["publishing"].update(
        {"feed_id": "x", "name": "x", "data_license": ""}
    )
    with pytest.raises(ValueError, match="data_license"):
        build_feed(
            publisher, WorkspaceSettings.model_validate(data), tmp_path / "feed"
        )


def test_tampered_feed_and_malicious_manifest_path_are_rejected(
    tmp_path: Path,
) -> None:
    publisher, _ = _workspace(tmp_path)
    feed = tmp_path / "feed"
    build_feed(publisher, _settings(), feed)
    raw = next((feed / "papers").rglob("v1.json"))
    raw.write_text(raw.read_text(encoding="utf-8") + " ", encoding="utf-8")
    with pytest.raises(ValueError, match="Checksum mismatch"):
        validate_feed(feed)

    build_feed(publisher, _settings(), feed)
    papers = feed / "manifests/papers.jsonl"
    item = json.loads(papers.read_text(encoding="utf-8").splitlines()[0])
    item["path"] = "../outside.json"
    papers.write_text(json.dumps(item) + "\n", encoding="utf-8")
    checksum = feed / "checksums/sha256.txt"
    lines = [
        line
        for line in checksum.read_text(encoding="utf-8").splitlines()
        if not line.endswith("manifests/papers.jsonl")
    ]
    lines.append(
        __import__("hashlib").sha256(papers.read_bytes()).hexdigest()
        + "  manifests/papers.jsonl"
    )
    checksum.write_text("\n".join(lines) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="escapes"):
        validate_feed(feed)


@respx.mock
def test_linked_pdf_download_validates_header_and_hash(tmp_path: Path) -> None:
    document = fitz.open()
    document.new_page()
    content = document.tobytes()
    document.close()
    digest = __import__("hashlib").sha256(content).hexdigest()
    respx.get("https://example.test/paper.pdf").mock(
        return_value=httpx.Response(200, content=content)
    )
    item = {
        "paper_uid": "arxiv:2607.00001",
        "source_id": "2607.00001",
        "pdf": {
            "source_url": "https://example.test/paper.pdf",
            "expected_sha256": digest,
            "expected_size": len(content),
        },
    }
    assert _download_linked_pdf(tmp_path, item)
    target = tmp_path / "80 Attachments/Papers/Unclassified/2607.00001/v1.pdf"
    assert target.read_bytes() == content


def test_feed_sync_renders_note_with_selected_analysis(tmp_path: Path) -> None:
    publisher, analysis_id = _workspace(tmp_path)
    feed = tmp_path / "feed"
    build_feed(publisher, _settings(), feed)
    subscriber = tmp_path / "subscriber"
    init_workspace(subscriber)
    _, settings = load_workspace_settings(subscriber)
    install_workspace_resources(subscriber, settings)

    result = sync_feed(
        subscriber,
        url=str(feed),
        name="community",
        trust="metadata-and-ai",
        auto_render_notes=True,
    )

    assert result["rendered_notes"] == 1
    note = subscriber / "10 Papers/Unclassified/Safe-public-paper-2607.00001.md"
    assert note.exists()
    text = note.read_text(encoding="utf-8")
    assert analysis_id in text and "Public analysis" in text
    assert "<!-- USER_NOTES_START -->" in text


def test_feed_render_matches_analysis_to_the_raw_version_hash(tmp_path: Path) -> None:
    publisher, analysis_id = _workspace(tmp_path)
    directory = publisher / ".paperflow/data/raw/arxiv/2607.00001"
    raw = json.loads((directory / "v1.json").read_text(encoding="utf-8"))
    for version, digest in enumerate(("content", "different", ""), 1):
        raw.update(source_version=version, pdf_sha256=digest)
        raw["metadata"]["paper_title"] = f"Version {version}"
        (directory / f"v{version}.json").write_text(json.dumps(raw), encoding="utf-8")
    feed = tmp_path / "feed"
    build_feed(publisher, _settings(), feed)
    subscriber = tmp_path / "subscriber"
    init_workspace(subscriber)
    _, local_settings = load_workspace_settings(subscriber)
    install_workspace_resources(subscriber, local_settings)

    result = sync_feed(subscriber, url=str(feed), name="versions", auto_render_notes=True)

    assert result["rendered_notes"] == 3
    for version in (1, 2, 3):
        note = next((subscriber / "10 Papers").rglob(f"Version-{version}-*.md"))
        text = note.read_text(encoding="utf-8")
        assert f"paper_arxiv_version: {version}" in text
        assert (analysis_id in text) is (version == 1)
        assert ("Public analysis" in text) is (version == 1)


@pytest.mark.parametrize(
    "conflict", ["other-uid", "newer", "local", "renamed", "other-sidecar", "stale-derived"]
)
def test_feed_render_keeps_local_paper_identity_and_revision(tmp_path: Path, conflict: str):
    from paperflow.obsidian.frontmatter import write_note

    publisher, _ = _workspace(tmp_path)
    feed = tmp_path / "feed"
    build_feed(publisher, _settings(), feed)
    subscriber = tmp_path / "subscriber"
    init_workspace(subscriber)
    _, settings = load_workspace_settings(subscriber)
    install_workspace_resources(subscriber, settings)
    note = subscriber / "10 Papers/Unclassified/Safe-public-paper-2607.00001.md"
    uid = "arxiv:2607.00001"
    data = subscriber / ".paperflow/data"
    user = data / "user/2607.00001.yaml"
    if conflict == "other-sidecar":
        user.write_text(UserPaperRecord(paper_uid="other", user={"user_rating": 4}).model_dump_json())
    elif conflict == "renamed":
        (data / "papers").mkdir(exist_ok=True)
        (data / "papers/arxiv_2607.00001.json").write_text(json.dumps({
            "paper_uid": uid, "paper_arxiv_version": 2, "note_path": "10 Papers/renamed.md",
        }))
    elif conflict == "stale-derived":
        (data / "derived/2607.00001.json").write_text(json.dumps({
            "paper_uid": uid, "derived": {
                "paper_pdf_path": "local/v2.pdf", "system_content_hash": "wrong-version",
            },
        }))
    else:
        write_note(note, {
            "paper_uid": "other" if conflict == "other-uid" else uid,
            "paper_arxiv_version": 2 if conflict == "newer" else 1,
            "system_import_method": "zotero" if conflict == "local" else "feed:test-feed",
        }, "<!-- USER_NOTES_START -->private<!-- USER_NOTES_END -->")
    before = {p: p.read_bytes() if p.exists() else None for p in (note, user)}

    result = sync_feed(subscriber, url=str(feed), name="versions", auto_render_notes=True)

    assert result["created"] == 2
    if conflict == "stale-derived":
        assert result["rendered_notes"] == 1
        text = note.read_text(encoding="utf-8")
        assert "Public analysis" in text
        assert "wrong-version" not in text and "local/v2.pdf" not in text
    else:
        assert result["rendered_notes"] == 0
        assert {p: p.read_bytes() if p.exists() else None for p in before} == before


@pytest.mark.parametrize("synchronize", [sync_feed, sync_core_feed])
@pytest.mark.parametrize(
    "trust,capabilities",
    [("metadata-only", ["raw", "ai", "community"]), ("metadata-and-ai", ["raw"])],
)
def test_raw_subscription_keeps_ai_out_of_rendered_notes(
    tmp_path: Path, synchronize, trust: str, capabilities: list[str]
) -> None:
    publisher, analysis_id = _workspace(tmp_path)
    feed = tmp_path / "feed"
    settings = _settings()
    settings.publishing.include_community_contributions = True
    build_feed(publisher, settings, feed)
    subscriber = tmp_path / "subscriber"
    if synchronize is sync_feed:
        init_workspace(subscriber)
        _, local_settings = load_workspace_settings(subscriber)
        install_workspace_resources(subscriber, local_settings)
    with patch("paperflow.feed.subscriber._download_linked_pdf") as vault_download, patch(
        "paperflow.zotero.standalone_sync._download_pdf"
    ) as core_download:
        result = synchronize(
            subscriber, url=str(feed), name="raw", trust=trust, capabilities=capabilities,
            auto_render_notes=True, auto_download_pdf=trust == "metadata-only",
        )
    vault_download.assert_not_called()
    core_download.assert_not_called()
    assert result["capabilities"] == ["raw"]
    assert result["created"] == 1
    assert not list(subscriber.rglob(f"{analysis_id}.json"))
    if synchronize is sync_feed:
        note = next((subscriber / "10 Papers").rglob("Safe-public-paper*.md"))
        text = note.read_text(encoding="utf-8")
        assert "Public analysis" not in text and analysis_id not in text
    else:
        assert result["rendered_notes"] == 0
        assert not list(subscriber.rglob("*.analysis.md"))


@pytest.mark.parametrize("synchronize", [sync_feed, sync_core_feed])
@pytest.mark.parametrize("capabilities", [[], ["community"], ["ai"]])
def test_subscription_without_raw_skips_paper_cache_and_inbox(
    tmp_path: Path, synchronize, capabilities: list[str]
) -> None:
    publisher, _ = _workspace(tmp_path)
    feed = tmp_path / "feed"
    settings = _settings()
    settings.publishing.include_community_contributions = True
    build_feed(publisher, settings, feed)
    subscriber = tmp_path / "subscriber"
    for dry_run in (True, False):
        result = synchronize(
            subscriber, url=str(feed), name="no-raw", capabilities=capabilities, dry_run=dry_run,
        )
        assert result["capabilities"] == capabilities
        assert result["created"] == int("ai" in capabilities)
    assert not list(subscriber.rglob("raw/subscriptions"))
    assert not list(subscriber.rglob("subscriptions/inbox"))


def test_feed_snapshot_is_zstd_and_checksummed(tmp_path: Path) -> None:
    publisher, _ = _workspace(tmp_path)
    feed = tmp_path / "feed"
    build_feed(publisher, _settings(), feed)

    result = create_snapshot(feed, tmp_path / "snapshots")

    archive = Path(result["archive"])
    assert archive.suffixes[-2:] == [".tar", ".zst"]
    assert archive.read_bytes()[:4] == b"\x28\xb5\x2f\xfd"
    assert archive.name in Path(result["checksums"]).read_text(encoding="utf-8")


@pytest.mark.skipif(shutil.which("git") is None, reason="Git not installed")
def test_feed_snapshot_excludes_git_repository_metadata(tmp_path: Path) -> None:
    publisher, _ = _workspace(tmp_path)
    feed = tmp_path / "feed"
    build_feed(publisher, _settings(), feed)
    init_feed_repository(
        feed,
        remote_url="https://github.com/example/paper-feed",
    )
    secret = feed / ".git/private-token.txt"
    secret.write_text("never archive this", encoding="utf-8")

    result = create_snapshot(feed, tmp_path / "snapshots")
    tar_path = tmp_path / "snapshot.tar"
    decompressor = zstandard.ZstdDecompressor()
    with Path(result["archive"]).open("rb") as source, tar_path.open("wb") as target:
        decompressor.copy_stream(source, target)
    with tarfile.open(tar_path) as archive:
        assert not any(".git" in Path(name).parts for name in archive.getnames())


def test_github_repository_url_is_strictly_normalized() -> None:
    assert (
        normalize_github_repository_url(
            "https://github.com/example/paper-feed"
        )
        == "https://github.com/example/paper-feed.git"
    )
    with pytest.raises(ValueError):
        normalize_github_repository_url("git@github.com:example/feed.git")
    with pytest.raises(ValueError):
        normalize_github_repository_url(
            "https://github.com/example/feed.git?token=private"
        )
    with pytest.raises(ValueError):
        normalize_github_repository_url("https://example.com/example/feed")


@pytest.mark.skipif(shutil.which("git") is None, reason="Git not installed")
def test_feed_git_init_disables_hooks_and_git_metadata_is_private(
    tmp_path: Path,
) -> None:
    feed = tmp_path / "feed"
    result = init_feed_repository(
        feed,
        remote_url="https://github.com/example/paper-feed",
        branch="main",
    )

    assert result["created"]
    assert result["origin"].endswith("/example/paper-feed.git")
    assert result["network_contacted"] is False
    status = feed_git_status(feed)
    assert status["repository"]
    assert status["origin"] == result["origin"]
    (feed / ".git/logs").mkdir(parents=True, exist_ok=True)
    (feed / ".git/logs/private.log").write_text(
        "token=not-public", encoding="utf-8"
    )
    assert scan_feed(feed) == []
