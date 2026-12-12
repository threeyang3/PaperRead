from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from paperflow.cli import app
from paperflow.obsidian.bases import rebuild_bases
from paperflow.validation import validate_all
from paperflow.workspace import init_workspace, install_workspace_resources, load_workspace_settings


@pytest.mark.parametrize("custom", [False, True])
def test_validate_reads_the_initialized_workspace_and_configured_paths(
    tmp_path: Path, custom: bool
):
    overrides = (
        {
            "paths": {
                "note": {"root": "Library/Papers"},
                "pdf": {"root": "Library/PDF"},
                "inbox": {"root": "Requests/New"},
            },
            "obsidian": {"bases": {"root": "Dash/Views", "paper_source_folder": "Library/Papers"}},
        }
        if custom
        else {}
    )
    init_workspace(tmp_path, overrides=overrides)
    _, settings = load_workspace_settings(tmp_path)
    install_workspace_resources(tmp_path, settings)
    assert not (tmp_path / "paperflow.yaml").exists()
    assert validate_all(tmp_path) == []
    result = CliRunner().invoke(app, ["validate", "--vault", str(tmp_path)])
    assert result.exit_code == 0, result.output

    note = tmp_path / settings.paths.note.root / "broken.md"
    request = tmp_path / settings.paths.inbox.root / "invalid.md"
    manifest = tmp_path / settings.paths.pdf.root / "v1.assets/manifest.json"
    manifest.parent.mkdir()
    for file in (note, request, manifest):
        file.write_text("{}", encoding="utf-8")
    base = tmp_path / settings.obsidian.bases.root / "Paper Library.base"
    base.unlink()
    errors = "\n".join(validate_all(tmp_path))
    for file in (note, request, manifest, base):
        assert file.name in errors


def test_validate_does_not_create_or_repair_files(tmp_path: Path):
    result = CliRunner().invoke(app, ["validate", "--vault", str(tmp_path)])
    assert result.exit_code == 1
    assert ".paperflow/workspace.yaml" in result.output
    assert not list(tmp_path.iterdir())

    init_workspace(tmp_path, overrides={"obsidian": {"create_bases": False}})
    _, settings = load_workspace_settings(tmp_path)
    install_workspace_resources(tmp_path, settings)
    assert validate_all(tmp_path) == []
    schema = tmp_path / ".paperflow/schemas/paper-relationships.schema.json"
    schema.write_text("{", encoding="utf-8")
    assert any("relationship schema" in error for error in validate_all(tmp_path))
    assert schema.read_text(encoding="utf-8") == "{"


def test_bases_follow_configured_note_and_base_roots(tmp_path: Path) -> None:
    paths = rebuild_bases(
        tmp_path,
        "zh-CN",
        base_root="Dash/Views",
        paper_root="Library/Papers",
        request_roots=("Inbox/New", "Inbox/Done", "Inbox/Failed"),
    )

    assert paths
    assert all(path.is_relative_to(tmp_path / "Dash/Views") for path in paths)
    library = (tmp_path / "Dash/Views/Paper Library.base").read_text(encoding="utf-8")
    requests = (tmp_path / "Dash/Views/Paper Requests.base").read_text(encoding="utf-8")
    assert 'file.inFolder("Library/Papers")' in library
    assert 'file.inFolder("Inbox/New")' in requests
    assert "type: cards" in library
    assert "image: formula.paper_cover" in library
    assert "paper_cover: file.embeds[0]" in library
    assert "name: 视觉浏览" in library
    assert "name: 触觉论文" in library
    assert "card_first_author: paper_first_author" in library
    assert "formula.card_first_author:" in library
    assert "displayName: 第一作者" in library
    assert "formula.card_reading_status" in library
