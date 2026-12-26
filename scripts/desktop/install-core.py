"""Install the Core wheel using the interpreter and Git prepared by the desktop launcher."""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from zipfile import ZipFile
from pathlib import Path


def run(args, *, cwd):
    env = dict(os.environ, PIP_DISABLE_PIP_VERSION_CHECK="1", PIP_NO_INPUT="1", PYTHONUTF8="1")
    subprocess.run(args, stdin=subprocess.DEVNULL,
                   cwd=cwd, env=env, check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def matches_wheel(candidate, wheel):
    """Do not reuse a patched runtime just because its interpreter still exists."""
    packages = list(candidate.glob("lib/python*/site-packages/paperflow"))
    if os.name == "nt":
        packages = [candidate / "Lib/site-packages/paperflow"]
    if len(packages) != 1 or not packages[0].is_dir():
        return False
    root = packages[0]
    with ZipFile(wheel) as archive:
        paths = {p for p in archive.namelist() if p.startswith("paperflow/") and p.endswith(".py")}
        actual = {"paperflow/" + p.relative_to(root).as_posix() for p in root.rglob("*.py")}
        return bool(paths) and actual == paths and all(
            (root.parent / p).read_bytes() == archive.read(p) for p in paths
        )


def install(vault, bundle, data, git_root):
    version = (bundle / "VERSION").read_text().strip()
    wheel, = bundle.glob(f"paperflow-{version}-*.whl")
    runtimes = data / "runtimes"
    runtimes.mkdir(parents=True, exist_ok=True)
    identity = hashlib.sha256(wheel.read_bytes())
    for path in (sys.executable, git_root):
        identity.update(b"\0" + os.fsencode(path))
    fingerprint = identity.hexdigest()
    pointer = runtimes / (fingerprint + ".json")
    executable = Path("Scripts/python.exe" if os.name == "nt" else "bin/python")
    runtime = None
    if pointer.exists():
        recorded = json.loads(pointer.read_text(encoding="utf-8"))
        candidate = runtimes / Path(recorded).name
        if (candidate / executable).is_file() and matches_wheel(candidate, wheel):
            runtime = candidate
    if runtime is None:
        runtime = Path(tempfile.mkdtemp(prefix=f"core-{version}-", dir=runtimes))
        try:
            # Use the selected interpreter with isolated imports, including when the
            # archive was extracted next to unrelated user files.
            run([sys.executable, "-I", "-m", "venv", str(runtime)], cwd=data)
            run([str(runtime / executable), "-I", "-m", "pip", "install", str(wheel)], cwd=data)
            # Both clients later start this interpreter directly with a fresh environment.
            (runtime / "paperflow-git.json").write_text(json.dumps(str(git_root)), encoding="utf-8")
            with tempfile.NamedTemporaryFile("w", dir=runtimes, delete=False, encoding="utf-8") as f:
                json.dump(runtime.name, f)
            os.replace(f.name, pointer)
        except Exception:
            shutil.rmtree(runtime, ignore_errors=True)
            raise
    run([str(runtime / executable), "-I", "-m", "paperflow.desktop_setup", "--vault", str(vault),
         "--bundle", str(bundle), "--app-data", str(data)], cwd=data)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for name in ("vault", "data", "git-root"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    install(args.vault, Path(__file__).resolve().parent, args.data, args.git_root)
