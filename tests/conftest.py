"""Validate one fresh build per test session, or a specific release candidate."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption("--release-dist", type=Path, help="Check existing archives without rebuilding")


@pytest.fixture(scope="session")
def release_dist(pytestconfig: pytest.Config, tmp_path_factory: pytest.TempPathFactory) -> Path:
    selected = pytestconfig.getoption("--release-dist")
    if selected is not None:
        return selected.resolve()
    # The Windows release and documentation jobs build before invoking pytest.
    if os.environ.get("GITHUB_ACTIONS") == "true" and (ROOT / "dist/SHA256SUMS").is_file():
        return ROOT / "dist"
    target = tmp_path_factory.mktemp("paperflow-build") / "dist"
    subprocess.run(
        [sys.executable, str(ROOT / "scripts/build_release.py"), "--output-dir", str(target)],
        cwd=ROOT,
        check=True,
        timeout=300,
    )
    return target
