from __future__ import annotations

import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

from paperflow._version import __version__ as VERSION


ROOT = Path(__file__).parents[2]


def test_offline_bundle_does_not_claim_true_portability(release_dist: Path) -> None:
    offline = release_dist / f"PaperFlow-Offline-Installer-{VERSION}.zip"
    assert offline.is_file()
    assert not (release_dist / f"PaperFlow-portable-{VERSION}.zip").exists()
    with zipfile.ZipFile(offline) as archive:
        names = archive.namelist()
        prefix = f"PaperFlow-Offline-Installer-{VERSION}/"
        readme = archive.read(prefix + "OFFLINE-INSTALL.txt").decode("utf-8")
        resources = prefix + "Install PaperFlow.app/Contents/Resources/"
        executable = archive.getinfo(prefix + "Install PaperFlow.app/Contents/MacOS/install")
        assert executable.external_attr >> 16 & 0o111
        assert archive.read(prefix + "Install-PaperFlow.exe")[:2] == b"MZ"
        for entry in (
            "Install-PaperFlow.sh",
            "launchers/linux-arm64",
            "launchers/linux-amd64",
            "Install PaperFlow.app/Contents/MacOS/install-arm64",
            "Install PaperFlow.app/Contents/MacOS/install-amd64",
        ):
            assert archive.getinfo(prefix + entry).external_attr >> 16 & 0o111
        for name in (
            "install-core.py",
            "VERSION",
            "workspace-template.yaml",
            "integrations/edge-reader/install.py",
            "integrations/edge-reader/native_host.py",
            "integrations/edge-reader/extension/manifest.json",
            "integrations/edge-reader/extension/background.js",
            f"clients/PaperFlow-Edge-Reader-{VERSION}.zip",
            f"paperflow-{VERSION}-py3-none-any.whl",
            f"clients/PaperFlow-Zotero-{VERSION}.xpi",
            f"clients/PaperFlow-Obsidian-{VERSION}.zip",
        ):
            assert archive.read(resources + name) == archive.read(prefix + name)
        assert prefix + "install.ps1" in names
        assert prefix + "uninstall.ps1" in names
        shell = archive.read(prefix + "install.sh")
        assert shell == (ROOT / "scripts/install.sh").read_text(encoding="utf-8").encode()
        assert b"\r" not in shell
        for client in (
            f"PaperFlow-Obsidian-{VERSION}.zip",
            f"PaperFlow-Zotero-{VERSION}.xpi",
            f"PaperFlow-Edge-Reader-{VERSION}.zip",
        ):
            assert (
                archive.read(prefix + "clients/" + client) == (release_dist / client).read_bytes()
            )
        assert prefix + "docs/installation/move-workspace.md" in names
        assert prefix + "paperflow.cmd" not in names
    assert "not a self-contained portable runtime" in readme
    assert "no same-name command wrapper" in readme
    assert any(name.endswith(f"paperflow-{VERSION}-py3-none-any.whl") for name in names)


def test_install_script_checks_selected_tool_and_verifies_console_script() -> None:
    script = (ROOT / "scripts/install.ps1").read_text(encoding="utf-8")
    assert "Get-Command pipx -ErrorAction SilentlyContinue" in script
    assert "Get-Command uv -ErrorAction SilentlyContinue" in script
    assert "Get-Command paperflow -ErrorAction SilentlyContinue" in script
    assert "& $paperflow.Source --version" in script
    assert "& $paperflow.Source --help" in script
    assert "PaperFlow installed" not in script.split("Get-Command paperflow")[0]


def test_uninstall_does_not_delete_vault() -> None:
    script = (ROOT / "scripts/uninstall.ps1").read_text(encoding="utf-8")
    assert "Remove-Item" not in script
    assert "paperflow" in script


def test_offline_installer_executes_console_script_outside_bundle(
    tmp_path: Path,
    release_dist: Path,
) -> None:
    windows = sys.platform == "win32"
    archive_path = release_dist / f"PaperFlow-Offline-Installer-{VERSION}.zip"
    extraction = tmp_path / "包含 中文 and spaces"
    with zipfile.ZipFile(archive_path) as archive:
        archive.extractall(extraction)
    bundle = extraction / f"PaperFlow-Offline-Installer-{VERSION}"
    environment = tmp_path / "isolated runtime"
    subprocess.run(
        [sys.executable, "-m", "venv", "--system-site-packages", str(environment)],
        check=True,
        timeout=120,
    )
    scripts = environment / ("Scripts" if windows else "bin")
    env = dict(os.environ)
    env["PATH"] = str(scripts) + os.pathsep + env.get("PATH", "")
    env.pop("PYTHONPATH", None)
    if windows:
        shell = shutil.which("pwsh") or shutil.which("powershell")
        assert shell
        install = [shell, "-NoProfile", "-File", str(bundle / "install.ps1"), "-Method", "pip"]
    else:
        install = ["sh", str(bundle / "install.sh"), "pip"]
    subprocess.run(
        install,
        cwd=tmp_path,
        env=env,
        check=True,
        timeout=180,
    )
    for argument in ("--version", "--help"):
        result = subprocess.run(
            [str(scripts / ("paperflow.exe" if windows else "paperflow")), argument],
            cwd=tmp_path,
            env=env,
            capture_output=True,
            timeout=20,
        )
        assert result.returncode == 0, result.stderr
        if argument == "--version":
            assert VERSION.encode() in result.stdout
    vault = tmp_path / "do-not-delete-vault"
    config = tmp_path / "isolated.yaml"
    config.write_text("obsidian:\n  install_form_flow: false\n", encoding="utf-8")
    for args in (["init", "--non-interactive", "--config", str(config)], ["validate"]):
        result = subprocess.run(
            [
                str(scripts / ("paperflow.exe" if windows else "paperflow")),
                *args,
                "--vault",
                str(vault),
            ],
            cwd=tmp_path,
            env=env,
            capture_output=True,
            timeout=60,
        )
        assert result.returncode == 0, result.stdout + result.stderr
    marker = vault / "user-note.md"
    marker.write_text("private", encoding="utf-8")
    uninstall = (
        [shell, "-NoProfile", "-File", str(bundle / "uninstall.ps1"), "-Method", "pip"]
        if windows
        else [str(scripts / "python"), "-m", "pip", "uninstall", "-y", "paperflow"]
    )
    subprocess.run(
        uninstall,
        cwd=tmp_path,
        env=env,
        check=True,
        timeout=120,
    )
    assert marker.read_text(encoding="utf-8") == "private"
