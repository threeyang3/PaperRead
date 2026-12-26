"""Install the two desktop integrations for a user-selected local Vault."""

from __future__ import annotations

import argparse
import configparser
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path
from zipfile import ZipFile

from paperflow._version import __version__
from paperflow.locking import FileLock
from paperflow.obsidian.onboarding import check_core, initialize, setup_plan
from paperflow.readpaper_sync import _git, configure, status
from paperflow.security.paths import resolve_under
from paperflow.utils import atomic_json, atomic_write
from paperflow.workspace import init_workspace, install_workspace_resources, load_workspace_settings
from paperflow.zotero.core_service import read_session
from paperflow.zotero.environment import _profile_candidates, _read_profiles

ARCHIVE_URL = "https://github.com/threeyang3/ReadPaper.git"
PLUGIN_ID = "paperflow-zotero@threeyang"


def default_profile() -> Path:
    candidates, defaults, installs = set(), set(), set()
    for ini in _profile_candidates():
        parser = configparser.RawConfigParser()
        parser.read(ini, encoding="utf-8")
        for record in _read_profiles(ini):
            if record["profile_exists"]:
                profile = Path(record["profile_path"]).resolve()
                candidates.add(profile)
                if record["default"]:
                    defaults.add(profile)
        for section in parser.sections():
            if section.startswith("Install") and parser.has_option(section, "Default"):
                installs.add((ini.parent / parser.get(section, "Default")).resolve())
    choices = (installs & candidates) or defaults or candidates
    if len(choices) != 1:
        raise ValueError("未找到唯一的 Zotero 默认配置。请在 Zotero 创建或选定默认配置后重试。")
    return choices.pop()


def readpaper_checkout(vault: Path, app_data: Path) -> Path:
    state = status(vault)
    if state.get("repository"):
        configured = Path(state["repository"])
        if configured.is_dir() and (configured / ".git").exists() and (configured / "catalog.json").is_file():
            return configured.resolve()
    remembered = vault / ".paperflow/runtime/readpaper-checkout.json"
    candidates = []
    if remembered.is_file():
        candidates.append(Path(json.loads(remembered.read_bytes())["repository"]))
    candidates.extend([vault.parent / "ReadPaper", app_data / "ReadPaper"])
    for candidate in candidates:
        if candidate.resolve() == vault or not (candidate / ".git").exists():
            continue
        try:
            origin = _git(candidate, "config", "--get", "remote.origin.url")
        except ValueError:
            continue
        if origin.removesuffix(".git") == ARCHIVE_URL.removesuffix(".git"):
            return candidate.resolve()
    destination = app_data / "ReadPaper"
    if destination.exists():
        raise ValueError(f"缓存目录已被其他文件占用：{destination}")
    with tempfile.TemporaryDirectory(dir=app_data) as temp:
        _git(Path(temp), "clone", "--depth", "1", "--no-tags", ARCHIVE_URL, "checkout", timeout=300)
        (Path(temp) / "checkout").rename(destination)
    return destination


def install_obsidian(vault: Path, bundle: Path, checkout: Path) -> None:
    plugin = resolve_under(vault, ".obsidian", "plugins", "paperflow-automation")
    registry = resolve_under(vault, ".obsidian", "community-plugins.json")
    settings = resolve_under(plugin, "data.json")
    previous = json.loads(settings.read_bytes()) if settings.is_file() else None
    config = dict(previous or {})
    if previous is None:
        config.update(enabled=False, openControlCenterOnStartup=False)
    config.update(pythonExecutable=sys.executable, preferVaultPython=False)
    config["controlCenter"] = {**config.get("controlCenter", {}), "readpaperRepository": str(checkout)}
    enabled = json.loads(registry.read_bytes()) if registry.is_file() else []
    if not isinstance(enabled, list):
        raise ValueError("Obsidian 插件列表格式无效")
    changes = {}
    with ZipFile(bundle / "clients" / f"PaperFlow-Obsidian-{__version__}.zip") as archive:
        for name in ("main.js", "scheduler-core.js", "styles.css", "manifest.json"):
            target = resolve_under(plugin, name)
            data = archive.read("paperflow-automation/" + name)
            if not target.is_file() or target.read_bytes() != data:
                changes[target] = data
    if not changes and config == previous and "paperflow-automation" in enabled:
        return
    obsidian = vault / ".obsidian"
    if obsidian.is_dir():
        backup = resolve_under(vault, ".paperflow", "backups", f"desktop-{uuid.uuid4().hex}", ".obsidian")
        shutil.copytree(obsidian, backup, symlinks=True)
    for target, data in changes.items():
        atomic_write(target, data)
    if previous != config:
        atomic_json(settings, config)
    if "paperflow-automation" not in enabled:
        atomic_json(registry, [*enabled, "paperflow-automation"])


def install_zotero(vault: Path, bundle: Path, profile: Path) -> None:
    archive = bundle / "clients" / f"PaperFlow-Zotero-{__version__}.xpi"
    with ZipFile(archive) as package:
        manifest = json.loads(package.read("manifest.json"))
    if manifest["applications"]["zotero"]["id"] != PLUGIN_ID or manifest["version"] != __version__:
        raise ValueError("Zotero 插件与安装包不匹配。")
    dest = resolve_under(profile, "extensions", PLUGIN_ID + ".xpi")
    proxy = dest.parent / PLUGIN_ID
    if proxy.exists():
        raise ValueError("Zotero 配置已有 PaperFlow 开发插件，请先在插件管理器移除开发版本。")
    content = archive.read_bytes()
    if not dest.exists() or dest.read_bytes() != content:
        if dest.is_file():
            backup = resolve_under(profile, "paperflow-backups", hashlib.sha256(dest.read_bytes()).hexdigest() + ".xpi")
            if not backup.exists():
                atomic_write(backup, dest.read_bytes())
        atomic_write(dest, content)
        # Zotero normally skips scanning installed profiles on an unchanged app
        # build. Regenerate its startup cache on the next launch; Zotero still
        # applies its own sideload approval and enabled/disabled state.
        cache = resolve_under(profile, "addonStartup.json.lz4")
        if cache.is_file():
            cached = cache.read_bytes()
            backup = resolve_under(profile, "paperflow-backups",
                                   f"addonStartup-{hashlib.sha256(cached).hexdigest()}.json.lz4")
            backup.parent.mkdir(parents=True, exist_ok=True)
            cache.replace(backup)
    binding = {"version": 1, "vault": str(vault), "python": sys.executable}
    path = resolve_under(profile, "paperflow-vault.json")
    atomic_json(path, binding)


def complete_template(vault: Path, bundle: Path, app_data: Path) -> None:
    """Fill missing files in a distributed starter vault without replacing edits."""
    marker = resolve_under(vault, ".paperflow", "workspace.yaml")
    template = bundle / "workspace-template.yaml"
    if not template.is_file() or marker.read_bytes() != template.read_bytes():
        return
    with tempfile.TemporaryDirectory(dir=app_data) as folder:
        stage = Path(folder)
        init_workspace(stage, config_file=template)
        _, settings = load_workspace_settings(stage)
        install_workspace_resources(stage, settings)
        for source in sorted(stage.rglob("*")):
            relative = source.relative_to(stage)
            if relative.parts[0] == ".obsidian":
                continue
            target = resolve_under(vault, *relative.parts)
            if source.is_dir():
                target.mkdir(exist_ok=True)
            elif not target.exists():
                with target.open("xb") as output, source.open("rb") as input_file:
                    shutil.copyfileobj(input_file, output)


def setup(vault: Path, bundle: Path, app_data: Path) -> dict:
    vault, bundle, app_data = vault.resolve(), bundle.resolve(), app_data.resolve()
    if (vault == Path.home() or vault.parent == vault or vault.is_relative_to(app_data)
            or app_data.is_relative_to(vault) or vault.is_relative_to(bundle)
            or bundle.is_relative_to(vault) or (vault / "catalog.json").is_file()
            or (vault / "src/paperflow").is_dir()):
        raise ValueError("请选择单独的 Obsidian 论文库目录。")
    profile = default_profile()
    if vault.is_relative_to(profile) or profile.is_relative_to(vault):
        raise ValueError("请将论文库与 Zotero 配置目录分开。")
    app_data.mkdir(parents=True, exist_ok=True)
    with FileLock(app_data / "desktop-setup.lock"):
        plan = setup_plan(vault)
        if plan["status"] == "ready" and plan.get("errors"):
            complete_template(vault, bundle, app_data)
            plan = setup_plan(vault)
        if plan.get("errors") or plan.get("conflicts"):
            raise ValueError("论文库需要处理：" + "、".join(plan.get("errors") or plan["conflicts"]))
        checkout = readpaper_checkout(vault, app_data)
        if plan["status"] == "new":
            initialize(vault, plan["digest"])
        # Keep an older running Core from claiming the new publication queue.
        from paperflow.readpaper_publication import migrate_publication
        from paperflow.build_info import compatible, runtime_identity
        migrate_publication(vault)
        install_obsidian(vault, bundle, checkout)
        state = status(vault)
        if not state.get("enabled") or Path(state["repository"]) != checkout:
            configure(vault, checkout, state.get("provider", "chatgpt-web"), enabled=True)
        subprocess.run([sys.executable, "-I", "-m", "paperflow.cli", "zotero", "service", "start",
                        "--vault", str(vault), "--auto-port", *(["--managed"] if sys.platform == "darwin" else [])],
                       check=True, timeout=45)
        running = check_core(vault)
        restart_core = not compatible(running) or not (read_session(vault) or {}).get("instance_id")
        if sys.platform == "darwin":
            subprocess.run([sys.executable, "-I", str(bundle / "integrations/edge-reader/install.py"),
                            "--python", sys.executable], check=True, timeout=30)
        install_zotero(vault, bundle, profile)
        atomic_json(vault / ".paperflow/runtime/desktop-install.json", {"version": 1, "restart_core": restart_core,
            **runtime_identity(), "running_build": running.get("build_id")})
    return {"vault": str(vault), "repository": str(checkout), "core": "upgrade-on-restart" if restart_core else "connected",
            "zotero": "prepared-for-startup"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for arg in ("vault", "bundle", "app-data"):
        parser.add_argument("--" + arg, required=True, type=Path)
    opts = parser.parse_args()
    print(json.dumps(setup(opts.vault, opts.bundle, opts.app_data), ensure_ascii=False))
