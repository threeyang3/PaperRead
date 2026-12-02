"""Load the packaged Obsidian plugin on a hosted Mac and read the native Zotero fixture."""

import argparse
import hashlib
import json
import os
import plistlib
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from contextlib import contextmanager
from pathlib import Path

from zotero_native_e2e import EXPECTED_MODEL, PROFILE_MARKER, ROOT, ZOTERO_UID


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def install_plugin(archive, vault):
    plugin = vault / ".obsidian/plugins/paperflow-automation"
    plugin.mkdir(parents=True)
    with zipfile.ZipFile(archive) as package:
        for name in (
            "main.js",
            "manifest.json",
            "scheduler-core.js",
            "styles.css",
            "default-data.json",
        ):
            (plugin / name).write_bytes(package.read(f"paperflow-automation/{name}"))
    manifest = json.loads((plugin / "manifest.json").read_text(encoding="utf-8"))
    if manifest["id"] != "paperflow-automation":
        raise ValueError("The candidate ZIP contains an unexpected plugin")
    settings = json.loads((plugin / "default-data.json").read_text(encoding="utf-8"))
    settings.update(
        enabled=False,
        openControlCenterOnStartup=False,
        updateCheckEnabled=False,
        preferVaultPython=False,
        pythonExecutable=sys.executable,
    )
    write_json(plugin / "data.json", settings)
    return manifest["version"]


def stage_probe(vault, options):
    probe_id = "paperflow-native-smoke"
    probe = vault / ".obsidian/plugins" / probe_id
    probe.mkdir()
    write_json(
        probe / "manifest.json",
        {
            "id": probe_id,
            "name": "PaperFlow native smoke",
            "version": "1.0.0",
            "minAppVersion": "1.12.7",
            "author": "PaperFlow",
            "description": "Check one Zotero fixture in the hosted runner.",
            "isDesktopOnly": True,
        },
    )
    shutil.copyfile(Path(__file__).with_suffix(".js"), probe / "main.js")
    write_json(probe / "data.json", options)
    write_json(vault / ".obsidian/community-plugins.json", [])


@contextmanager
def running_desktop(executable, stage):
    with (stage / "desktop.log").open("ab") as log:
        desktop = subprocess.Popen([str(executable)], stdout=log, stderr=subprocess.STDOUT)
        try:
            yield desktop
        finally:
            if desktop.poll() is None:
                desktop.terminate()
                try:
                    desktop.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    desktop.kill()
                    desktop.wait()
            if sys.exc_info()[0] is not None:
                print(
                    (stage / "desktop.log").read_bytes()[-2400:].decode(errors="replace"),
                    file=sys.stderr,
                )


def run(app, profile, archive, stage, config):
    with (app / "Contents/Info.plist").open("rb") as plist:
        info = plistlib.load(plist)
    binaries = app / "Contents/MacOS"
    cli = binaries / "obsidian-cli"
    executable = binaries / info["CFBundleExecutable"]
    if not cli.is_file() or not executable.is_file():
        raise ValueError("The desktop bundle must include the official Obsidian CLI")
    vault = stage / "PaperFlow 阅读 Vault"
    shutil.copytree(profile / "vault", vault, ignore=shutil.ignore_patterns(".obsidian"))
    vault_id = secrets.token_hex(8)
    write_json(
        config / "obsidian.json",
        {
            "cli": True,
            "vaults": {vault_id: {"path": str(vault), "ts": int(time.time() * 1000), "open": True}},
        },
    )
    report = stage / "probe-report.json"

    def command(*args, timeout=30):
        result = subprocess.run(
            [str(cli), f"vault={vault_id}", *args], timeout=timeout, capture_output=True, text=True
        )
        output = (result.stdout + result.stderr).strip()
        if result.returncode or any(line.startswith("Error:") for line in output.splitlines()):
            raise RuntimeError(f"Obsidian {args[0]} failed: {output[-1200:]}")
        return output

    def wait_for_cli(desktop, args, expected_line):
        deadline = time.monotonic() + 65
        last = "waiting for Obsidian CLI"
        while time.monotonic() < deadline and desktop.poll() is None:
            try:
                last = command(*args, timeout=8)
                if expected_line in last.splitlines():
                    return
            except (RuntimeError, subprocess.TimeoutExpired) as error:
                last = str(error)
            time.sleep(1)
        raise RuntimeError(f"Obsidian {args} never returned {expected_line!r}: {last[-1200:]}")

    def trust_fixture(desktop):
        wait_for_cli(desktop, ["vault", "info=path"], str(vault))
        command("plugins:restrict", "off")
        wait_for_cli(desktop, ["plugins:restrict"], "off")

    # Register the empty plugin directory as trusted for this single test vault.
    with running_desktop(executable, stage) as desktop:
        trust_fixture(desktop)
    version = install_plugin(archive, vault)
    stage_probe(
        vault,
        {
            "vault": str(vault),
            "report": str(report),
            "uid": ZOTERO_UID,
            "model": EXPECTED_MODEL,
            "version": version,
            "pdf_sha256": hashlib.sha256((profile / "workflow.pdf").read_bytes()).hexdigest(),
        },
    )
    # Obsidian discovers both manifests during a fresh process startup.
    with running_desktop(executable, stage) as desktop:
        trust_fixture(desktop)
        for plugin_id, expected_version in (
            ("paperflow-automation", version),
            ("paperflow-native-smoke", "1.0.0"),
        ):
            wait_for_cli(desktop, ["plugin", f"id={plugin_id}"], f"version\t{expected_version}")
            command("plugin:enable", f"id={plugin_id}", "filter=community")
        deadline = time.monotonic() + 120
        evidence = {"phase": "waiting for the native probe plugin to load"}
        while time.monotonic() < deadline and desktop.poll() is None:
            if report.exists():
                evidence = json.loads(report.read_text(encoding="utf-8"))
                if "ok" in evidence:
                    break
            time.sleep(0.5)
        if not evidence.get("ok"):
            detail = evidence.get("error", "no completed native result")
            raise RuntimeError(f"Obsidian failed at {evidence['phase']}: {detail}")
        evidence.update(
            desktop_version=info["CFBundleShortVersionString"],
            plugin_zip_sha256=hashlib.sha256(archive.read_bytes()).hexdigest(),
        )
        write_json(profile / "obsidian-native-report.json", evidence)
        return evidence


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app", required=True, type=Path)
    parser.add_argument("--plugin-zip", required=True, type=Path)
    parser.add_argument("--profile-path", required=True, type=Path)
    args = parser.parse_args()
    if sys.platform != "darwin" or os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted":
        parser.error("native smoke requires a dedicated GitHub-hosted macOS desktop")
    subprocess.run(
        ["launchctl", "print", f"gui/{os.getuid()}"], check=True, stdout=subprocess.DEVNULL
    )
    profile = args.profile_path.resolve()
    if not profile.is_relative_to(ROOT / "var") or not (profile / PROFILE_MARKER).is_file():
        parser.error("use the isolated profile produced by zotero_native_e2e.py")
    # The official CLI looks for its desktop socket in the default user configuration.
    # Link an exclusively allocated profile there only on an unused runner account.
    config_link = Path.home() / "Library/Application Support/obsidian"
    with tempfile.TemporaryDirectory(prefix="paperflow-obsidian-") as directory:
        stage = Path(directory).resolve()
        config = stage / "app-config"
        config.mkdir()
        config_link.symlink_to(config, target_is_directory=True)
        try:
            evidence = run(args.app.resolve(), profile, args.plugin_zip, stage, config)
            print(json.dumps(evidence, ensure_ascii=False, indent=2))
        finally:
            config_link.unlink()


if __name__ == "__main__":
    main()
