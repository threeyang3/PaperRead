from __future__ import annotations

import argparse
import hashlib
import os
import plistlib
import json
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from paperflow._version import __version__  # noqa: E402

VERSION = __version__
DIST = ROOT / "dist"
EXCLUDED_DIRS = {"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".git", "node_modules"}
EXCLUDED_SUFFIXES = {".pyc", ".pyo"}


def excluded_path(path: Path) -> bool:
    return (
        path.name == ".DS_Store"
        or any(part in EXCLUDED_DIRS for part in path.parts)
        or path.suffix.lower() in EXCLUDED_SUFFIXES
    )


def copy_ignore(_directory: str, names: list[str]) -> set[str]:
    return {name for name in names if excluded_path(Path(name))}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def zip_tree(output: Path, source: Path, prefix: str = "") -> None:
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(source.rglob("*")):
            if path.is_file() and not excluded_path(path.relative_to(source)):
                # ZIP/XPI entries must use POSIX separators even on Windows.
                # Passing a pathlib.Path directly produces backslashes on
                # Windows; Zotero's extension loader then cannot resolve the
                # manifest/bootstrap resources and reports the XPI as
                # incompatible.
                relative = path.relative_to(source).as_posix()
                clean_prefix = prefix.rstrip("/\\")
                arcname = f"{clean_prefix}/{relative}" if clean_prefix else relative
                if "/Contents/MacOS/" in relative or relative.startswith("launchers/") or relative == "Install-PaperFlow.sh":
                    info = zipfile.ZipInfo.from_file(path, arcname)
                    info.create_system = 3
                    info.external_attr = 0o100755 << 16
                    archive.writestr(info, path.read_bytes(), compress_type=zipfile.ZIP_DEFLATED)
                else:
                    archive.write(path, arcname)


def copy_selected(stage: Path, names: list[str]) -> None:
    for name in names:
        source = ROOT / name
        target = stage / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if source.is_dir():
            shutil.copytree(source, target, ignore=copy_ignore)
        else:
            shutil.copy2(source, target)


def audit_archive(path: Path, *, template_vault: bool = False) -> None:
    with zipfile.ZipFile(path) as archive:
        names = [name.replace("\\", "/") for name in archive.namelist()]
    banned = (
        "/10 Papers/",
        "/30 Reading Notes/",
        "/40 Daily Briefs/",
        "/50 Inbox/",
        "/60 Annotations/",
        "/60 Reviews/",
        "/60 User Notes/",
        "/70 Community/",
        "/80 Attachments/",
        "/.paperflow/data/",
        "/.paperflow/backups/",
        "/.paperflow/runtime/",
        "/.paperflow/logs/",
        "/.paperflow/cache/",
        "/.paperflow/state/",
        "/.git/",
        "/node_modules/",
    )
    forbidden = [
        name
        for name in names
        if any(fragment in f"/{name}" for fragment in banned)
        or any(f"/{directory}/" in f"/{name}/" for directory in EXCLUDED_DIRS)
        or name.lower().endswith((".pyc", ".pyo"))
        or name.lower().endswith((".pdf", ".sqlite", ".db", ".log", ".wal"))
    ]
    if not template_vault:
        forbidden.extend(name for name in names if "/.obsidian/" in f"/{name}")
    if forbidden:
        raise SystemExit(f"Release archive contains forbidden user data: {forbidden[:10]}")


def build_server_archive(output: Path, root: Path = ROOT) -> None:
    """Ship only explicitly reviewed text sources, never a live service directory."""
    manifest = (root / "scripts/server-files.txt").read_text(encoding="utf-8").splitlines()
    if not manifest or len(set(manifest)) != len(manifest):
        raise ValueError("Empty or duplicate server release entries")
    prefix = f"PaperFlow-Server-{VERSION}/"
    source = root.resolve()
    with zipfile.ZipFile(output, "x", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(prefix + "VERSION", VERSION + "\n")
        archive.writestr(
            prefix + "README.md",
            f"# PaperFlow Server {VERSION}\n\n"
            "[MCP 与 Gemini](mcp-server/README.md) · [云端任务](cloud-worker/README.md)"
            " · [系统架构](docs/architecture.md)\n\n"
            "本包仅含服务端源码、配置模板、依赖清单与测试。先备份授权库、记录、待发布队列及回执。"
            "在独立目录核对入口域名与部署差异，保留现有权限。请勿在源码目录存放密钥或个人文库。\n",
        )
        for name in manifest:
            relative = Path(name)
            allowed = name in {"LICENSE", "docs/architecture.md", "src/paperflow/cloud_turn.py"}
            if (
                not relative.parts
                or relative.is_absolute()
                or relative.as_posix() != name
                or "\\" in name
                or any(part.startswith(".") for part in relative.parts)
                or (not allowed and relative.parts[0] not in {"mcp-server", "cloud-worker"})
                or (not allowed and relative.suffix not in {
                    ".py", ".md", ".lock", ".caddy", ".timer", ".service", ".path", ".sh",
                })
            ):
                raise ValueError("Unexpected server release path")
            path = source / relative
            if not path.is_file() or path.resolve() != path:
                raise ValueError("Missing or linked server release file")
            # The release builder runs on Windows. Linux scripts need LF endings.
            archive.writestr(prefix + name, path.read_text(encoding="utf-8"))
    audit_archive(output)


def build_desktop_launchers(stage: Path) -> None:
    """Cross-compile self-contained entry points. End users need no compiler."""
    mac = stage / "Install PaperFlow.app/Contents/MacOS"
    targets = {
        ("windows", "amd64"): stage / "Install-PaperFlow.exe",
        ("darwin", "amd64"): mac / "install-amd64",
        ("darwin", "arm64"): mac / "install-arm64",
        ("linux", "amd64"): stage / "launchers/linux-amd64",
        ("linux", "arm64"): stage / "launchers/linux-arm64",
    }
    # Source checkouts can keep the release compiler alongside their venv tools.
    local_go = Path(sys.executable).parent / ("go.exe" if os.name == "nt" else "go")
    go = str(local_go) if local_go.is_file() else shutil.which("go")
    if not go:
        raise SystemExit("Building desktop release launchers requires Go 1.22+ on the build machine")
    for (system, arch), target in targets.items():
        target.parent.mkdir(parents=True, exist_ok=True)
        flags = "-s -w" + (" -H=windowsgui" if system == "windows" else "")
        subprocess.run([go, "build", "-trimpath", "-buildvcs=false", "-ldflags", flags, "-o", str(target), "."],
                       cwd=ROOT / "scripts/desktop/launcher", check=True,
                       env={**os.environ, "GOOS": system, "GOARCH": arch, "CGO_ENABLED": "0",
                            "GOTOOLCHAIN": "local", "GOWORK": "off", "GOPROXY": "off"})


def main() -> None:
    licence_files = [
        path
        for path in [ROOT / "LICENSE", ROOT / "LICENSE.md", ROOT / "LICENSE-TODO.md"]
        if path.exists()
    ]
    if not licence_files:
        raise SystemExit("Missing software licence or licence decision blocker")
    DIST.mkdir(exist_ok=True)
    for pattern in [
        "paperflow-*.whl",
        "paperflow-*.tar.gz",
        "paperflow-windows-x64-*.zip",
        "PaperFlow-portable-*.zip",
        "PaperFlow-Offline-Installer-*.zip",
        "PaperFlow-Template-Vault-*.zip",
        "PaperFlow-Server-*.zip",
        "PaperFlow-Obsidian-*.zip",
        "PaperFlow-Edge-Reader-*.zip",
        "schemas-*.zip",
        "templates-*.zip",
        "PaperFlow-Zotero-*.xpi",
        "main.js",
        "manifest.json",
        "styles.css",
    ]:
        for stale in DIST.glob(pattern):
            stale.unlink()
    subprocess.run(
        [
            sys.executable,
            "-m",
            "build",
            "--no-isolation",
            "--outdir",
            str(DIST),
        ],
        cwd=ROOT,
        check=True,
    )
    build_server_archive(DIST / f"PaperFlow-Server-{VERSION}.zip")
    offline_stage = DIST / f"PaperFlow-Offline-Installer-{VERSION}"
    if offline_stage.exists():
        shutil.rmtree(offline_stage)
    offline_stage.mkdir()
    copy_selected(
        offline_stage,
        [
            "scripts/install.ps1",
            "scripts/uninstall.ps1",
            "scripts/zotero-dev-profile.ps1",
            "schemas",
            "templates",
            "prompts",
            "taxonomy",
            "migrations",
            "integrations",
            "examples/minimal-config",
            "docs",
            "mcp-server/README.md",
            "cloud-worker/README.md",
            "README.md",
            "CHANGELOG.md",
            "LICENSE",
        ],
    )
    wheel = next(DIST.glob(f"paperflow-{VERSION}-*.whl"))
    shutil.copy2(wheel, offline_stage / wheel.name)
    shutil.copy2(ROOT / "scripts/install.ps1", offline_stage / "install.ps1")
    shutil.copy2(ROOT / "scripts/uninstall.ps1", offline_stage / "uninstall.ps1")
    # Release builds run on Windows, where Git may check out text as CRLF.
    (offline_stage / "install.sh").write_text(
        (ROOT / "scripts/install.sh").read_text(encoding="utf-8"), encoding="utf-8", newline="\n",
    )
    launcher = ROOT / "scripts/desktop"
    for source, target in [
        ("install-core.py", offline_stage / "install-core.py"),
        ("linux-launcher.sh", offline_stage / "Install-PaperFlow.sh"),
        ("macos-launcher.sh", offline_stage / "Install PaperFlow.app/Contents/MacOS/install"),
    ]:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text((launcher / source).read_text(encoding="utf-8"), encoding="utf-8", newline="\n")
    build_desktop_launchers(offline_stage)
    (offline_stage / "Install PaperFlow.app/Contents/Info.plist").write_bytes(plistlib.dumps({
        "CFBundleIdentifier": "org.paperflow.install", "CFBundleName": "Install PaperFlow",
        "CFBundlePackageType": "APPL", "CFBundleExecutable": "install", "CFBundleVersion": VERSION,
        "CFBundleShortVersionString": VERSION, "LSUIElement": True,
    }))
    (offline_stage / "OFFLINE-INSTALL.txt").write_text(
        "PaperFlow Offline Installer Bundle\n\n"
        "Extract the whole archive. On macOS double-click Install PaperFlow.app. On Windows "
        "double-click Install-PaperFlow.exe. Linux desktops can run Install-PaperFlow.sh. Select a vault folder to install Core, "
        "both client plugins and ReadPaper sync. The launcher downloads and verifies private copies of Python and Git. Start Zotero once first.\n"
        "After installation, reopen Zotero and enable PaperFlow for Zotero in Tools > Plugins on first use. "
        "The plugin connects to the selected vault automatically. No token is required.\n\n"
        "This archive contains the wheel, installers, documentation, templates, "
        "and integration resources. It is not a self-contained portable runtime; "
        "the manual command-line installation uses pipx, uv, or pip and then invokes the installed "
        "`paperflow` console script.\n\n"
        "PowerShell examples:\n"
        "  .\\install.ps1 -Method pipx\n"
        "  .\\install.ps1 -Method uv\n"
        "  .\\install.ps1 -Method pip\n\n"
        "macOS and Linux (Python 3.11+): sh install.sh pipx, sh install.sh uv, "
        "or sh install.sh pip in an activated virtual environment. Python and "
        "third-party dependencies must already be available or installable.\n\n"
        "The clients/ folder contains the matching Obsidian plugin ZIP and "
        "Zotero XPI and Edge reader extension ZIP. On macOS, load the unpacked extension once from "
        "~/Library/Application Support/PaperFlow/EdgeReader/extension and enable ChatGPT paper mode in Zotero. "
        f"Optional MCP and Gemini sources are in PaperFlow-Server-{VERSION}.zip. "
        "Installing the desktop clients does not start a public service.\n"
        "Before upgrading, read docs/stability-1.8.md and back up the Vault and Zotero data.\n"
        "For an existing Vault, follow docs/installation/move-workspace.md.\n\n"
        "After installation, run the installed `paperflow` console script "
        "directly. This bundle intentionally contains no same-name command "
        "wrapper.\n",
        encoding="utf-8",
    )
    (offline_stage / "VERSION").write_text(VERSION + "\n", encoding="utf-8")
    vault_stage = DIST / f"PaperFlow-Template-Vault-{VERSION}"
    if vault_stage.exists():
        shutil.rmtree(vault_stage)
    (vault_stage / ".paperflow").mkdir(parents=True)
    shutil.copy2(
        ROOT / "examples/minimal-config/workspace.yaml",
        vault_stage / ".paperflow/workspace.yaml",
    )
    shutil.copytree(ROOT / "templates", vault_stage / "90 System/Templates")
    shutil.copytree(ROOT / "taxonomy", vault_stage / "90 System/Taxonomy")
    shutil.copytree(
        ROOT / "integrations/obsidian-form-flow",
        vault_stage / "90 System/Forms/PaperFlow-Form-Flow-Bundle",
    )
    shutil.copytree(
        ROOT / "integrations/obsidian-pdf-plus",
        vault_stage / "90 System/Integrations/PDF++",
    )
    form_plugin = vault_stage / ".obsidian/plugins/form-flow"
    form_plugin.mkdir(parents=True)
    shutil.copy2(
        ROOT / "integrations/obsidian-form-flow/default-data.json",
        form_plugin / "data.json",
    )
    shutil.copytree(
        ROOT / "integrations/obsidian-paperflow-automation",
        vault_stage / ".obsidian/plugins/paperflow-automation",
        ignore=shutil.ignore_patterns("default-data.json", "integration.json"),
    )
    shutil.copy2(
        ROOT / "integrations/obsidian-paperflow-automation/default-data.json",
        vault_stage / ".obsidian/plugins/paperflow-automation/data.json",
    )
    (vault_stage / ".obsidian/community-plugins.json").write_text(
        json.dumps(["form-flow", "paperflow-automation"], indent=2) + "\n",
        encoding="utf-8",
    )
    template_vault = DIST / f"PaperFlow-Template-Vault-{VERSION}.zip"
    zip_tree(template_vault, vault_stage, vault_stage.name)
    audit_archive(template_vault, template_vault=True)
    shutil.rmtree(vault_stage)

    obsidian_source = ROOT / "integrations/obsidian-paperflow-automation"
    obsidian_plugin = DIST / f"PaperFlow-Obsidian-{VERSION}.zip"
    zip_tree(obsidian_plugin, obsidian_source, "paperflow-automation")
    audit_archive(obsidian_plugin)
    for name in ["main.js", "manifest.json", "styles.css"]:
        shutil.copy2(obsidian_source / name, DIST / name)

    zip_tree(DIST / f"schemas-{VERSION}.zip", ROOT / "schemas", "schemas")
    zip_tree(DIST / f"templates-{VERSION}.zip", ROOT / "templates", "templates")
    zotero_stage = DIST / f"PaperFlow-Zotero-{VERSION}"
    if zotero_stage.exists():
        shutil.rmtree(zotero_stage)
    shutil.copytree(ROOT / "integrations/zotero-paperflow", zotero_stage)
    zotero_plugin = DIST / f"PaperFlow-Zotero-{VERSION}.xpi"
    zip_tree(zotero_plugin, zotero_stage)
    audit_archive(zotero_plugin)
    shutil.rmtree(zotero_stage)
    clients = offline_stage / "clients"
    clients.mkdir()
    edge_reader = DIST / f"PaperFlow-Edge-Reader-{VERSION}.zip"
    zip_tree(edge_reader, ROOT / "integrations/edge-reader/extension")
    audit_archive(edge_reader)
    for plugin in (obsidian_plugin, zotero_plugin, edge_reader):
        shutil.copy2(plugin, clients / plugin.name)
    shutil.copy2(ROOT / "examples/minimal-config/workspace.yaml", offline_stage / "workspace-template.yaml")
    resources = offline_stage / "Install PaperFlow.app/Contents/Resources"
    resources.mkdir()
    for entry in ("VERSION", "install-core.py", "workspace-template.yaml", wheel.name):
        shutil.copy2(offline_stage / entry, resources / entry)
    shutil.copytree(clients, resources / "clients")
    shutil.copytree(offline_stage / "integrations/edge-reader", resources / "integrations/edge-reader")
    offline = DIST / f"PaperFlow-Offline-Installer-{VERSION}.zip"
    zip_tree(offline, offline_stage, offline_stage.name)
    audit_archive(offline)
    shutil.rmtree(offline_stage)
    # Zotero 9 requires applications.zotero.update_url in the plugin manifest.
    # Publish a standards-compatible update manifest alongside the XPI so the
    # URL is useful after a GitHub Release is created.
    update_manifest = DIST / "zotero-update.json"
    update_manifest.write_text(
        json.dumps(
            {
                "addons": {
                    "paperflow-zotero@threeyang": {
                        "updates": [
                            {
                                "version": VERSION,
                                "update_link": (
                                    "https://github.com/threeyang3/PaperRead/"
                                    f"releases/download/v{VERSION}/PaperFlow-Zotero-{VERSION}.xpi"
                                ),
                            }
                        ]
                    }
                }
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    notes = DIST / "migration-notes.md"
    notes.write_text(
        f"# PaperFlow {VERSION} migration notes\n\n"
        "## Upgrade from 1.7.x\n\n"
        "Back up your Vault, Zotero data and publication receipts. Pause new public writes and "
        "check outstanding deliveries. If self-hosting, update both publishers together. "
        "Stop the old Core and install matching desktop clients. Check the active Core and "
        "queue via `paperflow readpaper health --vault <Vault> --summary`. "
        "Keep the old publication settings disabled after the v2 queue migration. "
        f"[Upgrade and recovery](https://github.com/threeyang3/PaperRead/blob/v{VERSION}/docs/stability-1.8.md)\n\n"
        "## Legacy workspaces only (before schema 3)\n\n"
        "Run `paperflow migrate workspace-v3 --dry-run`, review the zero-network "
        "plan, then run `paperflow migrate workspace-v3 --apply` and "
        "`paperflow migrate verify-workspace-v3`.\n\n"
        "The migration backs up `.obsidian`, private data and every PDF; copies "
        "current PDFs to immutable version paths; creates PDF hash indexes; "
        "installs private Annotation/Review and read-only Community roots; and "
        "rebuilds all Bases without deleting legacy PDFs.\n",
        encoding="utf-8",
    )
    artifacts = sorted(
        path
        for path in DIST.iterdir()
        if path.is_file() and path.name != "SHA256SUMS"
    )
    (DIST / "SHA256SUMS").write_text(
        "".join(f"{sha256(path)}  {path.name}\n" for path in artifacts),
        encoding="utf-8",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Build PaperFlow release archives")
    parser.add_argument(
        "--output-dir", type=Path, help="Build in a new directory and leave dist/ untouched"
    )
    output_dir = parser.parse_args().output_dir
    if output_dir is not None:
        DIST = output_dir.resolve()
        # Never apply the release cleanup patterns to an existing custom directory.
        DIST.mkdir(parents=True, exist_ok=False)
    main()
