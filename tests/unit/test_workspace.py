from __future__ import annotations

import json
from pathlib import Path

import pytest

from paperflow.workspace import (
    default_workspace_dict,
    dump_yaml,
    init_workspace,
    install_workspace_resources,
    load_workspace_settings,
)
from paperflow.workspace_ops import create_workspace_backup
from paperflow.workspace_v3 import rollback_workspace_v3


def test_backup_keeps_default_and_custom_user_notes_without_reverting_edits(tmp_path: Path):
    vault = tmp_path / "vault"
    init_workspace(vault, overrides={"paths": {"user_note": {"root": "My notes"}}})
    dump_yaml(vault / ".paperflow/workspace.local.yaml", {
        "paths": {"user_note": {"root": "10 Papers/Custom Notes"}},
    })
    names = ["60 User Notes/paper.md", "My notes/paper.md", "10 Papers/Custom Notes/paper.md"]
    for name in names:
        path = vault / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text("private note", encoding="utf-8")
    backup = create_workspace_backup(vault, label="pre-paperflow-1.5", include_pdfs=True)
    manifest = json.loads((backup / "manifest.json").read_bytes())
    for name in names:
        assert sum(item["path"] == name for item in manifest["files"]) == 1
        assert (backup / "files" / name).read_text(encoding="utf-8") == "private note"
        (vault / name).write_text("edited since backup", encoding="utf-8")
    rollback_workspace_v3(vault, backup)
    for name in names:
        assert (vault / name).read_text(encoding="utf-8") == "edited since backup"


@pytest.mark.parametrize("folder", [".", ".paperflow", ".paperflow/backups/nested", "../outside"])
def test_user_note_backup_rejects_recursive_or_external_roots(tmp_path: Path, folder: str):
    vault = tmp_path / "vault"
    init_workspace(vault)
    dump_yaml(vault / ".paperflow/workspace.local.yaml", {
        "paths": {"user_note": {"root": folder}},
    })
    with pytest.raises(ValueError):
        create_workspace_backup(vault)


def test_backup_refuses_note_symlinks_outside_vault(tmp_path: Path):
    vault = tmp_path / "vault"
    init_workspace(vault)
    outside = tmp_path / "external.md"
    outside.write_text("unrelated", encoding="utf-8")
    try:
        (vault / "60 User Notes/paper.md").symlink_to(outside)
    except OSError:
        pytest.skip("Symlinks unavailable on this system")
    with pytest.raises(ValueError):
        create_workspace_backup(vault)
    assert not list((vault / ".paperflow/backups").rglob("paper.md"))


def test_init_and_load_arbitrary_vault(tmp_path: Path) -> None:
    vault = tmp_path / "My Vault"
    workspace_file = init_workspace(vault)

    assert workspace_file == vault / ".paperflow/workspace.yaml"
    root, settings = load_workspace_settings(vault)
    assert root == vault.resolve()
    assert settings.timezone == "Asia/Shanghai"
    assert settings.paths.raw_metadata.root == ".paperflow/data/raw"
    assert settings.updates.repository_url == (
        "https://github.com/threeyang3/PaperRead"
    )
    assert settings.updates.require_confirm_apply is True
    assert settings.zotero.enabled is True
    assert settings.zotero.collections.primary.name == "PaperFlow"
    assert settings.zotero.analysis_trigger.mode == "collection_only"
    assert settings.zotero.environment.core_service_port == 23140
    assert settings.integrations.zotero.enabled is True


def test_layering_local_environment_and_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    vault = tmp_path / "vault"
    init_workspace(vault)
    local = vault / ".paperflow/workspace.local.yaml"
    local.write_text("language_fallback: en\n", encoding="utf-8")
    monkeypatch.setenv("PAPERFLOW__DISCOVERY__LOOKBACK_DAYS", "9")

    _, settings = load_workspace_settings(
        vault, {"discovery": {"lookback_days": 11}}
    )

    assert settings.language_fallback == "en"
    assert settings.discovery.lookback_days == 11


def test_unknown_field_has_actionable_validation_error(tmp_path: Path) -> None:
    vault = tmp_path / "vault"
    init_workspace(vault)
    workspace = vault / ".paperflow/workspace.yaml"
    workspace.write_text(
        workspace.read_text(encoding="utf-8") + "\nunknown_key: true\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match=r"field=unknown_key.*fix=edit"):
        load_workspace_settings(vault)


def test_path_roots_reject_absolute_and_traversal() -> None:
    data = default_workspace_dict()
    data["paths"]["pdf"]["root"] = "../outside"
    from paperflow.workspace import WorkspaceSettings

    with pytest.raises(ValueError):
        WorkspaceSettings.model_validate(data)


def test_resources_install_internal_obsidian_automation(tmp_path: Path) -> None:
    vault = tmp_path / "vault"
    init_workspace(vault)
    _, settings = load_workspace_settings(vault)

    result = install_workspace_resources(vault, settings)

    plugin = vault / ".obsidian/plugins/paperflow-automation"
    assert (plugin / "main.js").exists()
    assert (plugin / "manifest.json").exists()
    assert (plugin / "styles.css").exists()
    assert (plugin / "data.json").exists()
    manifest = __import__("json").loads(
        (plugin / "manifest.json").read_text(encoding="utf-8")
    )
    assert manifest["version"] == "1.7.6"
    main_js = (plugin / "main.js").read_text(encoding="utf-8")
    assert 'require("./' not in main_js
    assert not (plugin / "reading-workspace.js").exists()
    assert "controlCenter" in __import__("json").loads(
        (plugin / "data.json").read_text(encoding="utf-8")
    )
    assert result["automation"]["enabled"] is True
    assert "paperflow-automation" in __import__("json").loads(
        (vault / ".obsidian/community-plugins.json").read_text(encoding="utf-8")
    )
    state = __import__("json").loads(
        (
            vault
            / ".paperflow/state/integrations/paperflow-automation.json"
        ).read_text(encoding="utf-8")
    )
    assert state["plugin_version"] == "1.7.6"
    assert state["integration_version"] == 10

    main = plugin / "main.js"
    main.write_text("// user customization\n", encoding="utf-8")
    upgraded = install_workspace_resources(vault, settings)
    assert main.read_text(encoding="utf-8") == "// user customization\n"
    assert main.with_name("main.js.new").exists()
    assert any(
        item["file"] == "main.js" and item["action"] == "merge-review"
        for item in upgraded["automation"]["actions"]
    )
