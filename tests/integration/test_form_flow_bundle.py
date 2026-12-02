from __future__ import annotations

import json
from pathlib import Path

import pytest

from paperflow.obsidian.form_flow import (
    install_or_upgrade,
    integration_status,
    try_install_official_plugin,
)


def _vault(tmp_path: Path) -> Path:
    vault = tmp_path / "vault"
    plugin = vault / ".obsidian/plugins/form-flow"
    plugin.mkdir(parents=True)
    (plugin / "manifest.json").write_text(
        json.dumps({"id": "form-flow", "version": "0.0.8"}),
        encoding="utf-8",
    )
    (vault / ".obsidian/community-plugins.json").write_text(
        '["form-flow"]', encoding="utf-8"
    )
    return vault


def test_install_and_status_require_official_form_flow(tmp_path: Path) -> None:
    vault = _vault(tmp_path)
    assert not integration_status(vault)["configured"]
    result = install_or_upgrade(vault)

    assert all(
        item["action"] == "installed" for item in result["actions"]
    )
    status = integration_status(vault)
    assert status["healthy"] and status["configured"]
    assert status["plugin"]["version"] == "0.0.8"
    data = vault / ".obsidian/plugins/form-flow/data.json"
    settings = json.loads(data.read_text(encoding="utf-8"))
    assert settings["scriptFolder"] == "90 System/Forms/scripts"
    assert settings["formIntegrations"]["90 System/Forms/添加论文.cform"]["asCommand"]
    assert result["configuration_changed"] and result["reload_required"]

    second = install_or_upgrade(vault)
    assert not second["configuration_changed"] and not second["reload_required"]


def test_preparation_respects_existing_form_flow_folders_and_shortcuts(tmp_path: Path) -> None:
    vault = _vault(tmp_path)
    original = {
        "formFolder": "My Forms",
        "scriptFolder": "Personal Notes/Scripts",
        "formIntegrations": {"My Forms/My Form.cform": {"asCommand": True}},
        "otherPreference": {"preserve": True},
    }
    data = vault / ".obsidian/plugins/form-flow/data.json"
    data.write_text(json.dumps(original), encoding="utf-8")
    own_script = vault / "Personal Notes/Scripts/hand-authored.js"
    own_script.parent.mkdir(parents=True)
    own_script.write_text("personal script", encoding="utf-8")
    other_settings = vault / ".obsidian/app.json"
    other_settings.write_bytes(b"{}")

    result = install_or_upgrade(vault)

    settings = json.loads(data.read_text(encoding="utf-8"))
    assert settings == {
        **original,
        "formIntegrations": {
            **original["formIntegrations"],
            "90 System/Forms/添加论文.cform": {"asCommand": True},
        },
    }
    assert own_script.read_text(encoding="utf-8") == "personal script"
    installed = own_script.with_name("paper-import-request.js")
    assert installed.is_file() and result["reload_required"]
    assert any(file["path"] == installed.relative_to(vault).as_posix()
               for file in integration_status(vault)["files"])
    backup, = (vault / ".paperflow/backups").glob("form-flow-*")
    assert json.loads((backup / ".obsidian/plugins/form-flow/data.json").read_text(encoding="utf-8")) == original
    assert (backup / ".obsidian/app.json").read_bytes() == other_settings.read_bytes()


def test_preparation_rejects_script_folder_outside_vault(tmp_path: Path) -> None:
    vault = _vault(tmp_path)
    data = vault / ".obsidian/plugins/form-flow/data.json"
    data.write_text('{"scriptFolder":"../outside"}', encoding="utf-8")

    assert integration_status(vault)["configuration_error"]
    with pytest.raises(ValueError, match="Form Flow script"):
        install_or_upgrade(vault)

    assert not (tmp_path / "outside").exists()
    assert data.read_text(encoding="utf-8") == '{"scriptFolder":"../outside"}'


def test_upgrade_never_overwrites_user_modified_form(tmp_path: Path) -> None:
    vault = _vault(tmp_path)
    install_or_upgrade(vault)
    form = vault / "90 System/Forms/添加论文.cform"
    form.write_text('{"user_customized": true}', encoding="utf-8")

    result = install_or_upgrade(vault, mode="upgrade")

    assert form.read_text(encoding="utf-8") == '{"user_customized": true}'
    assert form.with_name(form.name + ".new").exists()
    action = next(item for item in result["actions"] if item["path"].endswith(".cform"))
    assert action["action"] == "merge-review"


def test_official_plugin_install_has_safe_manual_fallback(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr("shutil.which", lambda _name: None)
    result = try_install_official_plugin(tmp_path / "vault")
    assert result["installed"] is False
    assert "form-flow" in result["manual"]
