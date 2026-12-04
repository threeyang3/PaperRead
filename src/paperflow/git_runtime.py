"""Locate the Git selected for a desktop Core, including after a client restart."""
from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path


def git_runtime() -> tuple[str | None, dict[str, str]]:
    env = dict(os.environ)
    receipt = Path(sys.prefix) / "paperflow-git.json"
    if not receipt.is_file():
        return shutil.which("git"), env
    root = Path(json.loads(receipt.read_bytes()))
    if not root.is_absolute():
        raise ValueError("Invalid desktop Git installation path")
    if os.name == "nt":
        # The packaged Windows launcher and MinGit use x64, also under emulation.
        executable = root / "cmd/git.exe"
        prefix = root / "ucrt64"
        dirs = [root / "cmd", prefix / "bin", root / "usr/bin"]
    else:
        executable = root / "bin/git"
        prefix = root
        dirs = [root / "bin"]
        env.setdefault("GIT_CONFIG_SYSTEM", str(root / "etc/gitconfig"))
        env["GIT_TEMPLATE_DIR"] = str(root / "share/git-core/templates")
        if sys.platform == "linux":
            env["PREFIX"] = str(root)
            env.setdefault("GIT_SSL_CAINFO", str(root / "ssl/cacert.pem"))
    if not executable.is_file():
        raise FileNotFoundError("PaperFlow 专用 Git 缺失，请重新打开图形安装器。")
    env["GIT_EXEC_PATH"] = str(prefix / "libexec/git-core")
    env["PATH"] = os.pathsep.join([*(str(p) for p in dirs), env.get("PATH", "")])
    return str(executable), env
