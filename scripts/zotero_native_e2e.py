"""Run the native Zotero and Core workflow in a disposable test profile."""

from __future__ import annotations

import argparse
import errno
import hashlib
import json
import logging
import os
import random
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from time import monotonic, sleep
from zipfile import ZIP_DEFLATED, ZipFile

import pymupdf

from paperflow._version import __version__
from paperflow.application import PaperApplicationService
from paperflow.obsidian.frontmatter import read_note
from paperflow.utils import sha256_file
from paperflow.workspace import init_workspace, install_workspace_resources, load_workspace_settings
from paperflow.workspace_v3 import verify_workspace_v3
from paperflow.zotero.core_service import PaperFlowCoreService, read_pairing_token


ROOT = Path(__file__).resolve().parents[1]
ADDON_ID = "paperflow-zotero@threeyang"
PROBE_ID = "paperflow-native-e2e@localhost"
PROFILE_MARKER = ".paperflow-native-e2e"
ZOTERO_UID = "arxiv:2601.99999"
REVERSE_URL = "https://example.invalid/paperflow-native-fixture.pdf"
REVERSE_UID = "url:" + hashlib.sha256(REVERSE_URL.encode()).hexdigest()[:16]
EXPECTED_MODEL = "deterministic-v1"


def prepare_profile(root: Path, location: Path | None, reset: bool) -> Path:
    area = root.resolve() / "var"
    if area.resolve() != area:
        raise ValueError("the test var directory must stay inside the checkout")
    area.mkdir(exist_ok=True)
    if location is None:
        profile = Path(tempfile.mkdtemp(prefix="zotero-native-e2e-", dir=area))
    else:
        profile = location.resolve()
        if profile == area or not profile.is_relative_to(area):
            raise ValueError("the test profile must be below the checkout's var directory")
        if profile.exists() and any(profile.iterdir()):
            if not reset or not (profile / PROFILE_MARKER).is_file():
                raise ValueError(
                    "choose an empty test profile or pass --reset for a created profile"
                )
            if any(os.path.lexists(profile / name) for name in ("parent.lock", ".parentlock", "lock")):
                raise ValueError("a profile lock file is present; choose a fresh test profile")
            if any(
                item.is_symlink()
                or getattr(item.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                for item in profile.rglob("*")
            ):
                raise ValueError("choose a fresh test profile instead of resetting linked files")
            shutil.rmtree(profile)
        profile.mkdir(parents=True, exist_ok=True)
    (profile / PROFILE_MARKER).touch()
    return profile


def prepare_zotero(profile: Path) -> Path:
    data = profile / "zotero-data"
    data.mkdir()
    (profile / "extensions").mkdir()
    preferences = {
        "extensions.autoDisableScopes": 0,
        "extensions.enabledScopes": 1,
        "extensions.startupScanScopes": 1,
        "app.update.disabledForTesting": True,
        "app.update.auto": False,
        "extensions.update.enabled": False,
        "extensions.getAddons.discovery.api_url": "data:,",
        "extensions.zotero.dataDir": str(data),
        "extensions.zotero.useDataDir": True,
        "extensions.zotero.firstRun2": False,
        "extensions.zotero.firstRunGuidance": False,
        "extensions.zotero.firstRun.skipFirefoxProfileAccessCheck": True,
        "extensions.zotero.automaticScraperUpdates": False,
        "extensions.zotero.sync.autoSync": False,
        "browser.shell.checkDefaultBrowser": False,
        "browser.sessionstore.resume_from_crash": False,
        "network.proxy.type": 1,
        "network.proxy.http": "127.0.0.1",
        "network.proxy.http_port": 1,
        "network.proxy.ssl": "127.0.0.1",
        "network.proxy.ssl_port": 1,
        "network.proxy.no_proxies_on": "localhost, 127.0.0.1",
    }
    (profile / "user.js").write_text(
        "".join(
            f"user_pref({json.dumps(key)}, {json.dumps(value)});\n"
            for key, value in preferences.items()
        ),
        encoding="utf-8",
    )
    return data


def zotero_executable(requested: Path | None) -> Path:
    if requested is not None:
        return requested.resolve(strict=True)
    installed = shutil.which("zotero.exe" if os.name == "nt" else "zotero")
    if installed:
        return Path(installed)
    if sys.platform == "darwin":
        for base in (Path("/Applications"), Path.home() / "Applications"):
            target = base / "Zotero.app/Contents/MacOS/zotero"
            if target.is_file():
                return target
    elif os.name == "nt":
        for base in filter(None, (os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA"))):
            for relative in ("Zotero/zotero.exe", "Programs/Zotero/zotero.exe"):
                target = Path(base) / relative
                if target.is_file():
                    return target
    raise FileNotFoundError("Zotero is not on PATH; pass --zotero with the executable path")


def make_pdf(path: Path) -> None:
    with pymupdf.open() as document:
        page = document.new_page()
        page.insert_text((70, 96), "Synthetic evidence sentence for the PaperFlow native test.")
        document.save(path)


def seed_reverse_import(core: PaperFlowCoreService, pdf: Path) -> None:
    core.import_paper(
        {
            "paper_uid": REVERSE_UID,
            "paper_source": "url",
            "paper_title": "PaperFlow URL fixture",
            "paper_year": 2026,
            "paper_abs_url": REVERSE_URL,
            "paper_pdf_url": REVERSE_URL,
        }
    )
    data = pdf.read_bytes()
    core.stage_pdf_chunk(
        REVERSE_UID,
        data,
        offset="0",
        total=str(len(data)),
        filename=pdf.name,
        expected_sha256=sha256_file(pdf),
    )
    queued = core.enqueue_job("analysis", {"paper_uid": REVERSE_UID, "target": "both"})
    deadline = monotonic() + 30
    while monotonic() < deadline:
        job = core.job(queued["job_id"])
        if job["status"] == "completed":
            return
        if job["status"] not in {"queued", "running"}:
            raise RuntimeError(f"Core fixture analysis {job['status']}: {job.get('error')}")
        sleep(0.1)
    raise RuntimeError("Core fixture analysis did not complete")


def install_probe(profile: Path, options_path: Path) -> None:
    source = Path(__file__).with_name("zotero_native_probe.js").read_text(encoding="utf-8")
    manifest = {
        "manifest_version": 2,
        "name": "PaperFlow Native Workflow Test",
        "version": "1.0.0",
        "applications": {
            "zotero": {
                "id": PROBE_ID,
                "strict_min_version": "9.0",
                "strict_max_version": "*",
                "update_url": "https://example.invalid/updates.json",
            }
        },
    }
    with ZipFile(profile / "extensions" / f"{PROBE_ID}.xpi", "w", ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", json.dumps(manifest))
        archive.writestr("bootstrap.js", f"const optionsPath = {json.dumps(str(options_path))};\n{source}")


def run_zotero(executable: Path, profile: Path, options: dict, timeout: int) -> dict:
    report = profile / f"{options['phase']}.json"
    report.unlink(missing_ok=True)
    # Keep the extension identical across restarts. Gecko can cache the
    # first bootstrap script when an XPI is replaced with the same version.
    options_path = profile / "probe-options.json"
    options_path.write_text(json.dumps({**options, "report": str(report)}), encoding="utf-8")
    if options["phase"] == "workflow":
        install_probe(profile, options_path)
    command = [str(executable), "-headless", "-no-remote", "-new-instance", "-profile", str(profile)]
    env = {**os.environ, "MOZ_NO_REMOTE": "1"}
    if sys.platform == "darwin":
        # Defer update elevation UI while retaining the hidden main window
        # needed by Zotero's Reader and plugin lifecycle.
        env["MOZ_APP_SILENT_START"] = "1"
        command.extend(["-chrome", "chrome://zotero/content/zoteroPane.xhtml"])
    with (profile / f"{options['phase']}.log").open("wb") as log:
        process = subprocess.Popen(
            command,
            stdout=log,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            env=env,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        try:
            code = process.wait(timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=10)
            outcome = "no report"
            if report.is_file():
                try:
                    result = json.loads(report.read_text(encoding="utf-8"))
                    outcome = "checks passed but exit stalled" if result.get("ok") else "checks failed"
                except (OSError, ValueError, AttributeError):
                    outcome = "invalid report"
            raise RuntimeError(f"Zotero {options['phase']} timed out ({outcome}). See {log.name}") from exc
    if code or not report.is_file():
        raise RuntimeError(f"Zotero exited with status {code}; see {log.name}")
    result = json.loads(report.read_text(encoding="utf-8"))
    if not result.get("ok"):
        raise RuntimeError(f"Zotero workflow failed: {result.get('error')}; see {report}")
    return result


def start_fixture_core(vault: Path) -> PaperFlowCoreService:
    # Windows can assign a Gecko-restricted port such as 5061 when binding to port 0.
    for port in random.sample(range(49152, 65536), 10):
        core = PaperFlowCoreService(vault, port=port)
        try:
            core.start()
        except OSError as exc:
            if core.httpd is None and (
                exc.errno == errno.EADDRINUSE or getattr(exc, "winerror", None) in (10013, 10048)
            ):
                continue
            core.stop()
            raise
        return core
    raise RuntimeError("No private-range loopback port was available for the Zotero test")


def run_workflow(executable: Path, xpi: Path, profile: Path, data: Path, timeout: int) -> dict:
    vault = profile / "vault"
    vault.mkdir()
    init_workspace(
        vault,
        overrides={
            "obsidian": {"enable_daily_automation": False, "scheduler_owner": "obsidian"},
            "ai": {"profiles": {"full_analysis": {"provider": "mock", "fallback_profile": ""}}},
        },
    )
    install_workspace_resources(vault, load_workspace_settings(vault)[1])
    pdf = profile / "workflow.pdf"
    make_pdf(pdf)
    digest = sha256_file(pdf)
    core = start_fixture_core(vault)
    try:
        seed_reverse_import(core, pdf)
        options = {
            "xpi": str(xpi),
            "addonId": ADDON_ID,
            "data": str(data),
            "vault": str(vault),
            "pdf": str(pdf),
            "zoteroUid": ZOTERO_UID,
            "reverseUid": REVERSE_UID,
            "core": core.url,
            "token": str(vault / ".paperflow/runtime/zotero-core-session.token"),
            "annotationDir": str(
                vault / ".paperflow/data/annotations/zotero" / ZOTERO_UID.replace(":", "-")
            ),
            "sha256": digest,
            "model": EXPECTED_MODEL,
        }
        first = run_zotero(executable, profile, {**options, "phase": "workflow"}, timeout)
        if sha256_file(profile / "extensions" / f"{ADDON_ID}.xpi") != sha256_file(xpi):
            raise RuntimeError("the installed XPI does not match the candidate package")
        if any(core.paper_pdf(uid).sha256 != digest for uid in (ZOTERO_UID, REVERSE_UID)):
            raise RuntimeError("the canonical PDF differs from the original fixture")
        service = PaperApplicationService(vault)
        for uid in (ZOTERO_UID, REVERSE_UID):
            paper = service.inspect(uid)
            for relative in (paper["paper_hub"]["path"], paper["ai"]["markdown_path"]):
                frontmatter, _ = read_note(vault / relative)
                if frontmatter.get("paper_uid") != uid or frontmatter.get("ai_analysis_model") != EXPECTED_MODEL:
                    raise RuntimeError(f"Obsidian projection has the wrong UID or model: {relative}")
        report = verify_workspace_v3(vault)
        if not report["ok"]:
            raise RuntimeError(f"Workspace verification failed: {report}")
        port = core.port
        token = read_pairing_token(vault)
        core.stop()
        core = PaperFlowCoreService(vault, port=port)
        core.start()
        if token == read_pairing_token(vault):
            raise RuntimeError("Core did not rotate its session token")
        second = run_zotero(
            executable, profile,
            {**options, "phase": "renewal", "pairingHash": first.pop("pairingHash")},
            timeout,
        )
        return {
            "workflow": first,
            "renewal": second,
            "pdf_sha256": digest,
            "workspace_verified": True,
        }
    finally:
        core.stop()
        logging.shutdown()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile-path", type=Path)
    parser.add_argument("--zotero", type=Path)
    parser.add_argument(
        "--xpi", type=Path, default=ROOT / "dist" / f"PaperFlow-Zotero-{__version__}.xpi"
    )
    parser.add_argument("--reset", action="store_true")
    parser.add_argument("--launch", action="store_true")
    parser.add_argument("--wait-seconds", type=int, default=180)
    args = parser.parse_args()
    executable = zotero_executable(args.zotero)
    xpi = args.xpi.resolve(strict=True)
    with ZipFile(xpi) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        if manifest.get("applications", {}).get("zotero", {}).get("id") != ADDON_ID:
            raise ValueError("the XPI is not a PaperFlow Zotero package")
    profile = prepare_profile(ROOT, args.profile_path, args.reset)
    data = prepare_zotero(profile)
    print(
        json.dumps({"profile": str(profile), "zotero": str(executable), "xpi": str(xpi)}),
        flush=True,
    )
    if args.launch:
        print(
            json.dumps(run_workflow(executable, xpi, profile, data, args.wait_seconds)), flush=True
        )


if __name__ == "__main__":
    main()
