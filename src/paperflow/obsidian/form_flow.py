from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import uuid
from datetime import datetime
from importlib.resources import as_file, files
from pathlib import Path, PurePosixPath
from typing import Any
from zoneinfo import ZoneInfo

from packaging.version import Version
from paperflow.models import ImportRequest
from paperflow.obsidian.frontmatter import read_note
from paperflow.security.paths import resolve_under
from paperflow.utils import atomic_json


BEIJING = ZoneInfo("Asia/Shanghai")


def request_path_is_safe(root: Path, path: Path) -> bool:
    allowed = (root / "50 Inbox/Paper Requests").resolve()
    try:
        path.resolve().relative_to(allowed)
        return path.suffix.lower() == ".md"
    except ValueError:
        return False


def parse_request(path: Path) -> tuple[ImportRequest, str]:
    frontmatter, body = read_note(path)
    request = ImportRequest.model_validate(frontmatter)
    marker = "## 用户备注"
    note = body.split(marker, 1)[1].strip() if marker in body else ""
    return request, note


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _bundle_root() -> Path:
    repository = Path(__file__).resolve().parents[3] / "integrations/obsidian-form-flow"
    if repository.exists():
        return repository
    resource = files("paperflow").joinpath("resources/integrations/obsidian-form-flow")
    with as_file(resource) as path:
        return Path(path)


def _metadata() -> tuple[Path, dict[str, Any]]:
    root = _bundle_root()
    return root, json.loads((root / "integration.json").read_text(encoding="utf-8"))


def _plugin_status(vault: Path, metadata: dict[str, Any]) -> dict[str, Any]:
    plugin = vault / ".obsidian/plugins" / metadata["plugin_id"] / "manifest.json"
    installed = plugin.exists()
    version = ""
    compatible = False
    if installed:
        value = json.loads(plugin.read_text(encoding="utf-8"))
        version = str(value.get("version", ""))
        compatible = Version(version) >= Version(metadata["minimum_plugin_version"])
    enabled_file = vault / ".obsidian/community-plugins.json"
    enabled = False
    if enabled_file.exists():
        enabled = metadata["plugin_id"] in json.loads(
            enabled_file.read_text(encoding="utf-8")
        )
    return {
        "installed": installed,
        "enabled": enabled,
        "version": version,
        "compatible": compatible,
    }


def _plugin_configuration(
    vault: Path, bundle: Path, metadata: dict[str, Any]
) -> tuple[Path, bytes | None, dict[str, Any] | None, dict[str, str]]:
    path = resolve_under(
        vault, ".obsidian", "plugins", metadata["plugin_id"], "data.json"
    )
    snapshot = path.read_bytes() if path.is_file() else None
    current = json.loads(snapshot) if snapshot is not None else {}
    if not isinstance(current, dict):
        raise ValueError("Expected a Form Flow settings object")
    defaults = json.loads((bundle / "default-data.json").read_text(encoding="utf-8"))
    settings = {**defaults, **current}
    integrations = settings["formIntegrations"]
    if not isinstance(integrations, dict):
        raise ValueError("Expected a Form Flow formIntegrations object")
    settings["formIntegrations"] = {**defaults["formIntegrations"], **integrations}

    destinations = dict(metadata["files"])
    original_script = PurePosixPath(destinations["scripts/paper-import-request.js"])
    script_folder = settings["scriptFolder"]
    if not isinstance(script_folder, str):
        raise ValueError("Expected a Vault-relative Form Flow script folder")
    folder_parts = PurePosixPath(script_folder.replace("\\", "/")).parts
    if not folder_parts:
        raise ValueError("Expected a Vault-relative Form Flow script folder")
    script = resolve_under(
        vault, *folder_parts, original_script.name, label="Form Flow script"
    )
    destinations["scripts/paper-import-request.js"] = script.relative_to(vault.resolve()).as_posix()
    return path, snapshot, settings if current != settings else None, destinations


def integration_status(vault: Path) -> dict[str, Any]:
    bundle, metadata = _metadata()
    plugin = _plugin_status(vault, metadata)
    destinations = metadata["files"]
    configured = False
    configuration_error = None
    if plugin["installed"]:
        try:
            _, _, changes, destinations = _plugin_configuration(
                vault, bundle, metadata
            )
            configured = changes is None
        except (OSError, ValueError) as exc:
            configuration_error = str(exc)
    files_status: list[dict[str, Any]] = []
    for source_name, destination_name in destinations.items():
        source = bundle / source_name
        destination = vault / destination_name
        files_status.append(
            {
                "path": destination_name,
                "exists": destination.exists(),
                "matches_bundle": destination.exists()
                and _sha256(destination) == _sha256(source),
                "bundle_sha256": _sha256(source),
                "installed_sha256": _sha256(destination)
                if destination.exists()
                else "",
                "conflict_file": destination.with_name(
                    destination.name + ".new"
                ).exists(),
            }
        )
    return {
        "integration": "form-flow",
        "integration_version": metadata["integration_version"],
        "plugin": plugin,
        "files": files_status,
        "configured": configured,
        "configuration_error": configuration_error,
        "healthy": plugin["installed"]
        and plugin["enabled"]
        and plugin["compatible"]
        and configured
        and all(item["matches_bundle"] for item in files_status),
    }


def try_install_official_plugin(vault: Path) -> dict[str, Any]:
    """Ask Obsidian's own CLI to install the official community plugin."""
    executable = shutil.which("obsidian")
    if not executable:
        return {
            "installed": False,
            "reason": "Obsidian CLI not found",
            "manual": "Install community plugin id `form-flow` >= 0.0.8.",
        }
    result = subprocess.run(
        [
            executable,
            f"vault={vault.name}",
            "plugin:install",
            "id=form-flow",
            "enable",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )
    status = _plugin_status(vault, _metadata()[1])
    return {
        "installed": status["installed"] and status["enabled"],
        "returncode": result.returncode,
        "detail": (result.stdout or result.stderr).strip()[-1000:],
        "manual": (
            ""
            if status["installed"] and status["enabled"]
            else "Install community plugin id `form-flow` >= 0.0.8."
        ),
    }


def install_or_upgrade(vault: Path, *, mode: str = "install") -> dict[str, Any]:
    if mode not in {"install", "repair", "upgrade"}:
        raise ValueError(f"Unsupported integration operation: {mode}")
    bundle, metadata = _metadata()
    plugin = _plugin_status(vault, metadata)
    if not plugin["installed"]:
        raise RuntimeError(
            "Official Form Flow is not installed. Install plugin id `form-flow` "
            f">= {metadata['minimum_plugin_version']} first."
        )
    if not plugin["compatible"]:
        raise RuntimeError(
            f"Form Flow {plugin['version']} is too old; "
            f">= {metadata['minimum_plugin_version']} is required."
        )
    settings_path, original_settings, settings, destinations = _plugin_configuration(
        vault, bundle, metadata
    )
    state_path = vault / ".paperflow/state/integrations/form-flow.json"
    previous: dict[str, str] = {}
    if state_path.exists():
        old_state = json.loads(state_path.read_text(encoding="utf-8"))
        previous = dict(old_state.get("installed_hashes", {}))
        # Older states recorded the user's hash on merge-review. That hash is
        # not proof that the file is ours and must never authorize replacement.
        for action in old_state.get("actions", []):
            if action.get("action") == "merge-review":
                previous.pop(action.get("path"), None)
    backup = (
        vault
        / ".paperflow/backups"
        / f"form-flow-{datetime.now(BEIJING).strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:8]}"
    )
    installed_hashes: dict[str, str] = {}
    actions: list[dict[str, str]] = []
    for source_name, destination_name in destinations.items():
        source = bundle / source_name
        destination = vault / destination_name
        destination.parent.mkdir(parents=True, exist_ok=True)
        source_hash = _sha256(source)
        installed_hashes[destination_name] = source_hash
        if not destination.exists():
            shutil.copy2(source, destination)
            actions.append({"path": destination_name, "action": "installed"})
            continue
        current_hash = _sha256(destination)
        if current_hash == source_hash:
            actions.append({"path": destination_name, "action": "unchanged"})
            continue
        if previous.get(destination_name) == current_hash:
            backup_target = backup / destination_name
            backup_target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(destination, backup_target)
            temporary = destination.with_name(destination.name + ".tmp")
            shutil.copy2(source, temporary)
            temporary.replace(destination)
            actions.append({"path": destination_name, "action": "upgraded"})
            continue
        conflict = destination.with_name(destination.name + ".new")
        shutil.copy2(source, conflict)
        actions.append(
            {
                "path": destination_name,
                "action": "merge-review",
                "candidate": conflict.relative_to(vault).as_posix(),
            }
        )
    configuration_changed = settings is not None and not any(
        item["action"] == "merge-review" for item in actions
    )
    if configuration_changed:
        shutil.copytree(vault / ".obsidian", backup / ".obsidian", symlinks=True)
        actual_settings = settings_path.read_bytes() if settings_path.is_file() else None
        if actual_settings != original_settings:
            raise ValueError("Form Flow settings changed during setup; run preparation again")
        atomic_json(settings_path, settings)
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state = {
        "integration": "form-flow",
        "integration_version": metadata["integration_version"],
        "plugin_version": plugin["version"],
        "updated_at": datetime.now(BEIJING).isoformat(),
        "installed_hashes": installed_hashes,
        "actions": actions,
        "configuration_changed": configuration_changed,
        "reload_required": configuration_changed or any(
            item["path"] == destinations["scripts/paper-import-request.js"]
            and item["action"] in {"installed", "upgraded"}
            for item in actions
        ),
    }
    temporary_state = state_path.with_name(state_path.name + ".tmp")
    temporary_state.write_text(
        json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    temporary_state.replace(state_path)
    return state
