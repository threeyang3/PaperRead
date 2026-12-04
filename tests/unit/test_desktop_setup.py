from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from zipfile import ZipFile

import pytest

from paperflow import desktop_setup
from paperflow._version import __version__
from paperflow.obsidian.onboarding import check_core, initialize, setup_plan


def test_selects_zotero_install_default_and_rejects_ambiguity(tmp_path, monkeypatch):
    ini = tmp_path / "profiles.ini"
    for name in ("one", "two"):
        (tmp_path / name).mkdir()
    content = "[Profile0]\nPath=one\n[Profile1]\nPath=two\n"
    ini.write_text(content + "[Install123]\nDefault=two\n")
    monkeypatch.setattr(desktop_setup, "_profile_candidates", lambda: [ini])
    assert desktop_setup.default_profile() == tmp_path / "two"
    ini.write_text(content)
    with pytest.raises(ValueError, match="默认配置"):
        desktop_setup.default_profile()


def test_update_zotero_stages_matching_client_and_reuses_existing_binding(tmp_path):
    profile = tmp_path / "profile"
    ext = profile / "extensions" / (desktop_setup.PLUGIN_ID + ".xpi")
    ext.parent.mkdir(parents=True)
    ext.write_bytes(b"before upgrade")
    cache = profile / "addonStartup.json.lz4"
    cache.write_bytes(b"previous startup cache")
    client = tmp_path / "clients" / f"PaperFlow-Zotero-{__version__}.xpi"
    client.parent.mkdir()
    with ZipFile(client, "w") as z:
        z.writestr("manifest.json", json.dumps({"version": __version__, "applications": {
            "zotero": {"id": desktop_setup.PLUGIN_ID}}}))
    vault = tmp_path / "vault"
    desktop_setup.install_zotero(vault, tmp_path, profile)
    assert ext.read_bytes() == client.read_bytes()
    assert {p.read_bytes() for p in (profile / "paperflow-backups").iterdir()} == {
        b"before upgrade", b"previous startup cache"}
    assert not cache.exists()
    assert json.loads((profile / "paperflow-vault.json").read_bytes()) == {
        "version": 1, "vault": str(vault), "python": sys.executable}
    cache.write_bytes(b"regenerated")
    desktop_setup.install_zotero(vault, tmp_path, profile)
    assert cache.read_bytes() == b"regenerated"


def test_complete_distributed_template_preserves_existing_base(tmp_path):
    source = Path(__file__).resolve().parents[2] / "examples/minimal-config/workspace.yaml"
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    (bundle / "workspace-template.yaml").write_bytes(source.read_bytes())
    vault = tmp_path / "vault"
    settings = vault / ".paperflow/workspace.yaml"
    settings.parent.mkdir(parents=True)
    settings.write_bytes(source.read_bytes())
    from paperflow.obsidian.bases import definitions
    custom = vault / "00 Dashboard/Bases" / next(iter(definitions()))
    custom.parent.mkdir(parents=True)
    custom.write_text("views: [{type: table, name: Personal}]\n")
    desktop_setup.complete_template(vault, bundle, tmp_path)
    assert not setup_plan(vault)["errors"]
    assert custom.read_text().endswith("name: Personal}]\n")
    assert settings.read_bytes() == source.read_bytes()


def test_two_desktop_launchers_share_one_authenticated_session(tmp_path):
    vault = tmp_path / "Shared Vault"
    vault.mkdir()
    initialize(vault, setup_plan(vault)["digest"])
    args = [sys.executable, "-I", "-m", "paperflow.cli", "zotero", "service"]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    commands = [subprocess.Popen([*args, "start", "--vault", str(vault), "--auto-port"],
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=flags) for _ in range(2)]
    try:
        reports = []
        for cmd in commands:
            out, err = cmd.communicate(timeout=45)
            assert cmd.returncode == 0, err.decode(errors="replace")
            reports.append(json.loads(out))
        assert {r["status"] for r in reports} == {"started", "already-running"}
        assert {r["base_url"] for r in reports} == {check_core(vault)["base_url"]}
    finally:
        for cmd in commands:
            if cmd.poll() is None:
                cmd.kill()
                cmd.wait()
        subprocess.run([*args, "stop", "--vault", str(vault)], capture_output=True,
                       timeout=30, creationflags=flags)



def test_private_git_survives_empty_path_after_core_restart(tmp_path, monkeypatch):
    from paperflow.git_runtime import git_runtime

    runtime = tmp_path / "venv"
    runtime.mkdir()
    git_root = tmp_path / "private git"
    git = git_root / ("cmd/git.exe" if os.name == "nt" else "bin/git")
    git.parent.mkdir(parents=True)
    git.touch()
    (runtime / "paperflow-git.json").write_text(json.dumps(str(git_root)))
    monkeypatch.setattr(sys, "prefix", str(runtime))
    monkeypatch.setenv("PATH", "")
    executable, env = git_runtime()
    assert executable == str(git)
    assert env["PATH"].split(os.pathsep)[0] == str(git.parent)
    prefix = git_root / "ucrt64" if os.name == "nt" else git_root
    assert env["GIT_EXEC_PATH"] == str(prefix / "libexec/git-core")
    assert os.environ["PATH"] == ""
