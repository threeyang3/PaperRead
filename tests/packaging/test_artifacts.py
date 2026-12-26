from __future__ import annotations

import hashlib
import json
import tarfile
import zipfile
from pathlib import Path

import pytest

from paperflow._version import __version__ as VERSION


ROOT = Path(__file__).parents[2]


def test_fixed_release_artifacts_and_checksums(release_dist: Path) -> None:
    required = {
        f"paperflow-{VERSION}-py3-none-any.whl",
        f"paperflow-{VERSION}.tar.gz",
        f"PaperFlow-Offline-Installer-{VERSION}.zip",
        f"PaperFlow-Server-{VERSION}.zip",
        f"PaperFlow-Template-Vault-{VERSION}.zip",
        f"PaperFlow-Obsidian-{VERSION}.zip",
        f"PaperFlow-Edge-Reader-{VERSION}.zip",
        f"PaperFlow-Zotero-{VERSION}.xpi",
        f"schemas-{VERSION}.zip",
        f"templates-{VERSION}.zip",
        "main.js",
        "manifest.json",
        "styles.css",
        "zotero-update.json",
        "SHA256SUMS",
        "migration-notes.md",
    }
    assert required <= {path.name for path in release_dist.iterdir() if path.is_file()}
    checksums = {}
    for line in (release_dist / "SHA256SUMS").read_text(encoding="utf-8").splitlines():
        digest, name = line.split("  ", 1)
        checksums[name] = digest
    assert set(checksums) == required - {"SHA256SUMS"}
    for name in required - {"SHA256SUMS"}:
        assert hashlib.sha256((release_dist / name).read_bytes()).hexdigest() == checksums[name]


def test_archives_have_product_resources_and_no_current_vault_data(release_dist: Path) -> None:
    wheel = release_dist / f"paperflow-{VERSION}-py3-none-any.whl"
    with zipfile.ZipFile(wheel) as archive:
        wheel_names = set(archive.namelist())
        assert "paperflow/cli.py" in wheel_names
        assert "paperflow/resources/prompts/readpaper-web-exchange-v5.md" in wheel_names
        assert "paperflow/resources/prompts/readpaper-web-exchange-v6.md" in wheel_names
        assert "paperflow/resources/prompts/readpaper-web-exchange-v7.md" in wheel_names
        assert "paperflow/resources/schemas/raw-paper.schema.json" in wheel_names
        assert "paperflow/resources/taxonomy/arxiv-query-profiles.yaml" in wheel_names
        assert "paperflow/resources/integrations/obsidian-form-flow/integration.json" in wheel_names
        assert (
            "paperflow/resources/integrations/obsidian-paperflow-automation/main.js" in wheel_names
        )
        assert (
            "paperflow/resources/integrations/obsidian-paperflow-automation/styles.css"
            in wheel_names
        )
        assert (
            "paperflow/resources/integrations/obsidian-pdf-plus/compatibility.json" in wheel_names
        )
    source = release_dist / f"paperflow-{VERSION}.tar.gz"
    with tarfile.open(source) as archive:
        source_names = archive.getnames()
    banned = [
        "/.paperflow/data/",
        "/.paperflow/state/",
        "/.paperflow/backups/",
        "/10 Papers/",
        "/40 Daily Briefs/",
        "/50 Inbox/",
        "/60 Annotations/",
        "/60 Reviews/",
        "/60 User Notes/",
        "/70 Community/",
        "/80 Attachments/",
        "/.obsidian/",
    ]
    assert not [name for name in source_names if any(value in name for value in banned)]


def test_offline_installer_contains_resources_and_no_user_data(release_dist: Path) -> None:
    offline = release_dist / f"PaperFlow-Offline-Installer-{VERSION}.zip"
    with zipfile.ZipFile(offline) as archive:
        names = archive.namelist()
    assert any(name.endswith("/install.ps1") for name in names)
    assert any(name.endswith("/uninstall.ps1") for name in names)
    assert any(name.endswith("/zotero-dev-profile.ps1") for name in names)
    assert any("/schemas/" in name for name in names)
    assert any("/templates/" in name for name in names)
    assert any("/prompts/paper-analysis-v3.md" in name for name in names)
    assert any("/taxonomy/arxiv-query-profiles.yaml" in name for name in names)
    assert any("/docs/" in name for name in names)
    assert not any(
        fragment in name
        for name in names
        for fragment in [".paperflow/data", "10 Papers", "80 Attachments", ".obsidian"]
    )


def test_template_vault_is_curated_and_contains_no_papers(release_dist: Path) -> None:
    template = release_dist / f"PaperFlow-Template-Vault-{VERSION}.zip"
    with zipfile.ZipFile(template) as archive:
        names = archive.namelist()
    assert any(name.endswith("/.paperflow/workspace.yaml") for name in names)
    assert any("/.obsidian/plugins/paperflow-automation/main.js" in name for name in names)
    assert any("/.obsidian/plugins/form-flow/data.json" in name for name in names)
    assert any("/90 System/Taxonomy/arxiv-query-profiles.yaml" in name for name in names)
    assert not any(
        fragment in name
        for name in names
        for fragment in ["10 Papers", "80 Attachments", ".paperflow/data", ".pdf"]
    )


def test_obsidian_release_contains_installable_plugin_assets(release_dist: Path) -> None:
    source = ROOT / "integrations/obsidian-paperflow-automation"
    plugin = release_dist / f"PaperFlow-Obsidian-{VERSION}.zip"
    assert plugin.is_file()
    with zipfile.ZipFile(plugin) as archive:
        names = set(archive.namelist())
        manifest = json.loads(archive.read("paperflow-automation/manifest.json"))
    required = {
        "paperflow-automation/main.js",
        "paperflow-automation/manifest.json",
        "paperflow-automation/styles.css",
        "paperflow-automation/scheduler-core.js",
        "paperflow-automation/reading-workspace.js",
        "paperflow-automation/default-data.json",
        "paperflow-automation/README.md",
    }
    assert required <= names
    assert manifest["id"] == "paperflow-automation"
    assert manifest["version"] == VERSION
    assert not any(
        name.endswith(("data.json", ".pdf", ".db", ".sqlite", ".log"))
        for name in names
        if not name.endswith("default-data.json")
    )
    for name in ["main.js", "manifest.json", "styles.css"]:
        assert (release_dist / name).read_bytes() == (source / name).read_bytes()


def test_zotero_xpi_is_valid_source_package(release_dist: Path) -> None:
    plugin = release_dist / f"PaperFlow-Zotero-{VERSION}.xpi"
    assert plugin.is_file()
    with zipfile.ZipFile(plugin) as archive:
        names = set(archive.namelist())
        manifest = json.loads(archive.read("manifest.json"))
        for script in (ROOT / "integrations/zotero-paperflow/src").glob("*.js"):
            assert archive.read(f"src/{script.name}") == script.read_bytes()
    # XPI/ZIP member names are always POSIX paths.  A Windows pathlib.Path
    # passed to ZipFile.write() would produce backslashes and Zotero 9 would
    # fail to resolve the root manifest, reporting the plugin as incompatible.
    assert all("\\" not in name for name in names)
    assert manifest["version"] == VERSION
    assert manifest["applications"]["zotero"]["id"] == "paperflow-zotero@threeyang"
    assert manifest["applications"]["zotero"]["update_url"].startswith(
        "https://github.com/threeyang3/PaperRead/"
    )
    assert manifest["applications"]["zotero"]["strict_min_version"] == "9.0"
    assert manifest["applications"]["zotero"]["strict_max_version"] == "10.99.99"
    assert "bootstrap.js" in names and "prefs.js" in names and "src/zotero-api.js" in names
    assert "install.rdf" not in names
    assert not any(
        "zotero.sqlite" in name or name.lower().endswith((".pdf", ".db")) for name in names
    )
    # The XPI is intentionally unsigned for this local build. Zotero 9's
    # official build accepts ordinary third-party extension installs when the
    # manifest is complete; the Extension Proxy remains the safer development
    # path because it avoids copying code into a user profile.
    assert not any(name.startswith("META-INF/") for name in names)
    update_manifest = release_dist / "zotero-update.json"
    assert update_manifest.is_file()
    update = json.loads(update_manifest.read_text(encoding="utf-8"))
    record = update["addons"]["paperflow-zotero@threeyang"]["updates"][0]
    assert record["version"] == VERSION
    assert record["update_link"].endswith(f"PaperFlow-Zotero-{VERSION}.xpi")


@pytest.mark.parametrize("folder", ["60 User Notes", ".paperflow/backups"])
def test_release_archive_rejects_personal_notes(tmp_path: Path, folder: str) -> None:
    from scripts.build_release import audit_archive

    archive = tmp_path / "private.zip"
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.writestr(f"Template/{folder}/paper.md", "must stay local")
    with pytest.raises(SystemExit, match="forbidden user data"):
        audit_archive(archive, template_vault=True)


def test_zotero_dev_profile_uses_confined_extension_proxy() -> None:
    script = (ROOT / "scripts/zotero-dev-profile.ps1").read_text(encoding="utf-8")
    assert "integrations\\zotero-paperflow" in script
    assert "paperflow-zotero@threeyang" in script
    assert "ProfilePath 必须位于 PaperRead\\var 下" in script
    assert "Remove-Item -LiteralPath $profile -Recurse -Force" in script
    assert "extensions\\.lastApp(BuildId|Version)" in script


def test_zotero_e2e_profile_confines_data_root_to_var(tmp_path: Path) -> None:
    from scripts.zotero_native_e2e import prepare_profile, prepare_zotero

    with pytest.raises(ValueError, match="below the checkout"):
        prepare_profile(tmp_path, tmp_path / "profile-elsewhere", reset=False)
    profile = prepare_profile(tmp_path, None, reset=False)
    assert profile.is_relative_to(tmp_path.resolve() / "var")
    data = prepare_zotero(profile)
    assert data == profile / "zotero-data" and data.is_dir()
    prefs = (profile / "user.js").read_text(encoding="utf-8")
    assert f'user_pref("extensions.zotero.dataDir", {json.dumps(str(data))});' in prefs
    assert 'user_pref("extensions.zotero.useDataDir", true);' in prefs


def test_native_probe_reuses_extension_and_requires_a_fresh_report(tmp_path, monkeypatch):
    from scripts import zotero_native_e2e as native

    profile = native.prepare_profile(tmp_path, None, reset=False)
    native.prepare_zotero(profile)
    extension = profile / "extensions" / f"{native.PROBE_ID}.xpi"
    phases = []

    class FakeZotero:
        def __init__(self, command, **kwargs):
            assert "-headless" in command and str(profile) in command

        def wait(self, timeout):
            options = json.loads((profile / "probe-options.json").read_bytes())
            phases.append(options["phase"])
            if len(phases) < 3:
                Path(options["report"]).write_text('{"ok":true}', encoding="utf-8")
            return 0

    monkeypatch.setattr(native.subprocess, "Popen", FakeZotero)
    executable = tmp_path / "zotero-fixture"
    native.run_zotero(executable, profile, {"phase": "workflow"}, 1)
    initial = extension.read_bytes()
    monkeypatch.setattr(native, "install_probe", lambda *_: pytest.fail("probe reinstalled"))
    native.run_zotero(executable, profile, {"phase": "renewal"}, 1)
    assert phases == ["workflow", "renewal"] and extension.read_bytes() == initial
    with pytest.raises(RuntimeError, match="exited"):
        native.run_zotero(executable, profile, {"phase": "renewal"}, 1)


def test_server_archive_is_complete_and_separate(release_dist: Path) -> None:
    manifest = (ROOT / "scripts/server-files.txt").read_text(encoding="utf-8").splitlines()
    prefix = f"PaperFlow-Server-{VERSION}/"
    with zipfile.ZipFile(release_dist / f"PaperFlow-Server-{VERSION}.zip") as archive:
        expected = {prefix + rel for rel in [*manifest, "VERSION", "README.md"]}
        assert set(archive.namelist()) == expected and len(archive.namelist()) == len(expected)
        assert archive.read(prefix + "VERSION").decode().strip() == VERSION
        assert {
            "mcp-server/src/server.py",
            "mcp-server/src/notes_tools.py",
            "mcp-server/src/records.py",
            "mcp-server/requirements.lock",
            "mcp-server/tests/test_gemini_roundtrip.py",
            "mcp-server/ops/stage.py",
            "cloud-worker/ops/pf-journal-check.service",
            "cloud-worker/ops/prepare.sh",
            "cloud-worker/turns.py",
            "src/paperflow/cloud_turn.py",
            "LICENSE",
        } <= set(manifest)
        for rel in manifest:
            assert archive.read(prefix + rel) == (ROOT / rel).read_text(encoding="utf-8").encode()
        assert b"preview_record_restore" in archive.read(prefix + "mcp-server/src/notes_tools.py")
        assert b"include_analysis" in archive.read(prefix + "mcp-server/src/server.py")
    with zipfile.ZipFile(release_dist / f"PaperFlow-Offline-Installer-{VERSION}.zip") as desktop:
        root = f"PaperFlow-Offline-Installer-{VERSION}/"
        assert {n for n in desktop.namelist() if n.startswith((root + "mcp-server/", root + "cloud-worker/"))} == {
            root + "mcp-server/README.md", root + "cloud-worker/README.md",
        }


def test_server_zip_ignores_local_state_and_rejects_redirects(tmp_path: Path) -> None:
    from scripts.build_release import build_server_archive

    (tmp_path / "scripts").mkdir()
    manifest = tmp_path / "scripts/server-files.txt"
    files = tmp_path / "mcp-server"
    files.mkdir()
    (files / "README.md").write_bytes(b"example\r\n")
    for name in (".env", "oauth.sqlite3", "preview.json", "local.py"):
        (files / name).write_bytes(b"excluded fixture")
    manifest.write_text("mcp-server/README.md\n", encoding="utf-8")
    build_server_archive(tmp_path / "safe.zip", tmp_path)
    with zipfile.ZipFile(tmp_path / "safe.zip") as archive:
        assert len(archive.namelist()) == 3
        assert archive.read(f"PaperFlow-Server-{VERSION}/mcp-server/README.md") == b"example\n"
    for i, name in enumerate(("mcp-server/../outside.py", "mcp-server/.env", "mcp-server/oauth.sqlite3")):
        manifest.write_text(name, encoding="utf-8")
        with pytest.raises(ValueError, match="Unexpected server release path"):
            build_server_archive(tmp_path / f"invalid{i}.zip", tmp_path)
    try:
        (files / "redirect.py").symlink_to(files / "local.py")
    except OSError:
        return  # Creating a symlink needs extra privileges on some Windows machines.
    manifest.write_text("mcp-server/redirect.py", encoding="utf-8")
    with pytest.raises(ValueError, match="linked server"):
        build_server_archive(tmp_path / "linked.zip", tmp_path)
