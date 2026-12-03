from __future__ import annotations

import hashlib
import json
import shutil
import sys
from contextlib import nullcontext
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock

import pymupdf
import pytest

from paperflow.ai import chatgpt_web_adapter as web
from paperflow.ai.mock_adapter import MockAdapter
from paperflow.application import PaperApplicationService
from paperflow.models import PaperMetadata
from paperflow.workspace import init_workspace, install_workspace_resources, load_workspace_settings
from paperflow.zotero.core_service import PaperFlowCoreService


class WebSession:
    def __init__(self, responses: list[tuple[int, str] | None], older_answer: str):
        self.responses = responses
        self.answers = [older_answer]
        self.waiting: tuple[int, str] | None = None
        self.now = 0.0
        self.sends = 0
        self.file_uploaded: Path | None = None
        self.context = Mock()
        self.context.pages = [self]
        self.locators = {
            "body": self.make_locator(text="ChatGPT"),
            'input[type="password"]': self.make_locator(count=0),
            'button[data-testid*="model"]': self.make_locator(),
            '[role="menu"]': self.make_locator(text="Thinking\nPro"),
            'input[type="file"]': self.make_locator(),
            "#prompt-textarea": self.make_locator(),
            'button[data-testid="send-button"]': self.make_locator(),
            'button[data-testid="stop-button"]': self.make_locator(count=0),
            '[data-message-author-role="assistant"]': self.make_locator(),
        }
        self.locator('button[data-testid="send-button"]').click.side_effect = self.send
        self.locator('input[type="file"]').set_input_files.side_effect = self.upload
        assistant = self.locator('[data-message-author-role="assistant"]')
        assistant.count.side_effect = lambda: len(self.answers)
        assistant.inner_text.side_effect = lambda: self.answers[-1]

    @staticmethod
    def make_locator(*, text: str = "", count: int = 1) -> Mock:
        locator = Mock()
        locator.first = locator.last = locator
        locator.count.return_value = count
        locator.inner_text.return_value = text
        locator.is_visible.return_value = bool(count)
        return locator

    def locator(self, selector: str) -> Mock:
        return self.locators[selector.split(",")[0]]

    def get_by_text(self, name: str, *, exact: bool) -> Mock:
        assert name == "Pro" and not exact
        return self.make_locator(text=name)

    def goto(self, url: str, **_options: object) -> None:
        assert url == "https://chatgpt.example.invalid/"

    def upload(self, path: str) -> None:
        self.file_uploaded = Path(path)
        assert self.file_uploaded.read_bytes() == b"%PDF-1.7\nfixture\n%%EOF\n"

    def send(self) -> None:
        self.waiting = self.responses[self.sends]
        self.sends += 1
        self.advance(0)

    def wait_for_timeout(self, milliseconds: int) -> None:
        self.now += milliseconds / 1000
        self.advance(milliseconds)

    def advance(self, milliseconds: int) -> None:
        if self.waiting is None:
            return
        remaining, answer = self.waiting
        if remaining <= milliseconds:
            self.answers.append(answer)
            self.waiting = None
        else:
            self.waiting = (remaining - milliseconds, answer)


@pytest.fixture
def browser_fixture(tmp_path, monkeypatch):
    root = tmp_path / "vault"
    for folder, filename in (
        ("schemas", "paper-analysis.schema.json"),
        ("prompts", "paper-analysis-v3.md"),
    ):
        (root / folder).mkdir(parents=True)
        shutil.copyfile(Path(__file__).resolve().parents[2] / folder / filename, root / folder / filename)
    source = root / "original.pdf"
    source.write_bytes(b"%PDF-1.7\nfixture\n%%EOF\n")
    monkeypatch.setattr(web.ChatGPTWebAdapter, "_paper_pdf", lambda _self, _meta: source)
    executable = tmp_path / "fixture.exe"
    executable.touch()
    adapter = web.ChatGPTWebAdapter(
        root,
        browser_executable=str(executable),
        browser_profile_dir=str(tmp_path / "browser"),
        base_url="https://chatgpt.example.invalid/",
        timeout=3,
        allow_pdf_upload=True,
    )
    metadata = PaperMetadata(paper_uid="arxiv:2504.16054", paper_title="Fixture paper")
    expected = MockAdapter().analyze(metadata, root / "unused.txt")
    older = expected.model_copy(update={"ai_summary_short": "Previous unrelated paper"})

    def open_session(responses: list[tuple[int, str] | None]) -> WebSession:
        session = WebSession(responses, older.model_dump_json())
        client = SimpleNamespace(
            chromium=SimpleNamespace(launch_persistent_context=Mock(return_value=session.context)),
        )
        package = ModuleType("playwright")
        api = ModuleType("playwright.sync_api")
        api.sync_playwright = lambda: nullcontext(client)
        monkeypatch.setitem(sys.modules, "playwright", package)
        monkeypatch.setitem(sys.modules, "playwright.sync_api", api)
        monkeypatch.setattr(web, "time", SimpleNamespace(monotonic=lambda: session.now))
        return session

    return root, adapter, metadata, expected, open_session


def _provider_state(root: Path) -> dict:
    path = root / ".paperflow/state/chatgpt-web.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def test_current_response_supersedes_an_existing_answer(browser_fixture):
    root, adapter, metadata, expected, open_session = browser_fixture
    session = open_session([(1000, expected.model_dump_json())])

    analysis = adapter.analyze(metadata, root / "unused.txt")

    assert analysis == expected
    assert session.sends == 1
    assert session.file_uploaded is not None
    assert session.file_uploaded.is_relative_to(root / ".paperflow/runtime/staging")
    assert not session.file_uploaded.exists()
    assert _provider_state(root)["status"] == "ready"
    assert _provider_state(root)["actual_model"] == "Pro"
    session.context.close.assert_called_once()


def test_format_repair_accepts_an_immediate_new_message(browser_fixture):
    root, adapter, metadata, expected, open_session = browser_fixture
    session = open_session([(0, "No structured result"), (0, expected.model_dump_json())])

    assert adapter.analyze(metadata, root / "unused.txt") == expected
    assert session.sends == 2
    assert session.now == 0
    session.context.close.assert_called_once()


@pytest.mark.parametrize("responses", [[None], [(0, "No structured result"), None]])
def test_timeout_rejects_previous_messages_and_closes_session(browser_fixture, responses):
    root, adapter, metadata, _, open_session = browser_fixture
    session = open_session(responses)

    with pytest.raises(TimeoutError):
        adapter.analyze(metadata, root / "unused.txt")

    assert _provider_state(root).get("status") != "ready"
    assert not list((root / ".paperflow/logs/ai").glob("*.txt"))
    assert session.file_uploaded is not None and not session.file_uploaded.exists()
    session.context.close.assert_called_once()


def test_schema_validation_failure_does_not_mark_the_provider_ready(browser_fixture):
    from jsonschema import ValidationError

    root, adapter, metadata, _, open_session = browser_fixture
    response = '{"unrelated": true}'
    session = open_session([(0, response), (0, response)])
    adapter._save_state("ready", "previous successful run")

    with pytest.raises(ValidationError):
        adapter.analyze(metadata, root / "unused.txt")

    assert _provider_state(root)["status"] == "failed"
    assert not list((root / ".paperflow/logs/ai").glob("*.txt"))
    session.context.close.assert_called_once()


def test_vault_versions_analysis_by_the_observed_web_model(tmp_path, monkeypatch):
    uid = "arxiv:2606.00123"
    init_workspace(
        tmp_path, overrides={"ai": {"profiles": {
            "web_analysis": {"provider": "chatgpt-web", "model": "configured-alias"},
        }}},
    )
    install_workspace_resources(tmp_path, load_workspace_settings(tmp_path)[1])
    core = PaperFlowCoreService(tmp_path, port=0)
    core.import_paper({
        "paper_uid": uid,
        "paper_source": "arxiv",
        "paper_arxiv_id": "2606.00123",
        "paper_title": "Web model writeback",
        "paper_year": 2026,
    })
    with pymupdf.open() as document:
        document.new_page().insert_text((70, 80), "Local PDF for testing provenance.")
        pdf = document.tobytes()
    sha256 = hashlib.sha256(pdf).hexdigest()
    core.stage_pdf_chunk(
        uid, pdf, offset="0", total=str(len(pdf)), expected_sha256=sha256, filename="source.pdf",
    )
    service = PaperApplicationService(tmp_path)

    models = iter(["Thinking", "Thinking", "Pro"])

    def analyze(web_adapter, metadata, text_path):
        web_adapter.actual_model = next(models)
        return MockAdapter().analyze(metadata, text_path)

    monkeypatch.setattr(web.ChatGPTWebAdapter, "analyze", analyze)

    def run(expected_model: str) -> Path:
        result = service.analyze_paper(uid, provider="chatgpt-web")
        record = result["record"]
        path = tmp_path / record["layer_paths"]["ai"]
        analysis = json.loads(path.read_text(encoding="utf-8"))
        assert record["ai_analysis_model"] == analysis["identity"]["model"] == expected_model
        assert (tmp_path / record["note_path"]).is_file()
        return path

    initial = run("Thinking")
    before = initial.read_bytes()
    assert run("Thinking") == initial
    assert run("Pro") != initial
    assert initial.read_bytes() == before
    assert core.paper_pdf(uid).sha256 == sha256
    assert service.config.workspace.ai.providers["chatgpt-web"].model == ""
    assert service.config.workspace.ai.profiles["web_analysis"].model == "configured-alias"


def test_desktop_client_delegates_web_analysis_before_browser_access(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PAPERFLOW_WEB_ANALYSIS_PRODUCER", "gpt-pro")
    adapter = web.ChatGPTWebAdapter(tmp_path, allow_pdf_upload=True)
    metadata = PaperMetadata(paper_uid="arxiv:2504.16054", paper_title="Fixture paper")
    with pytest.raises(PermissionError, match="Zotero GPT Pro"):
        adapter.analyze(metadata, tmp_path / "unused")
