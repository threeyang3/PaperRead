"""Install this user's Mac native messaging host and unpacked PaperFlow extension."""
import argparse
import base64
import hashlib
import json
import os
import shlex
import tempfile
from pathlib import Path

SOURCE = Path(__file__).resolve().parent


def write(path: Path, data: bytes, mode=0o600):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        temp.write(data)
    os.chmod(temp.name, mode)
    os.replace(temp.name, path)


def install(python: Path) -> Path:
    python = python.resolve(strict=True)
    base = Path.home() / "Library/Application Support"
    root = base / "PaperFlow/EdgeReader"
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    ext = root / "extension"
    for src in (SOURCE / "extension").iterdir():
        if src.is_file():
            write(ext / src.name, src.read_bytes())
    public_key = base64.b64decode(json.loads((ext / "manifest.json").read_bytes())["key"])
    extension_id = hashlib.sha256(public_key).hexdigest()[:32].translate(str.maketrans("0123456789abcdef", "abcdefghijklmnop"))
    worker = root / "native_host.py"
    write(worker, (SOURCE / "native_host.py").read_bytes())
    launcher = root / "reader-host"
    write(launcher, ("#!/bin/sh\nexec " + shlex.join([str(python), "-I", str(worker)]) + ' "$@"\n').encode(), 0o700)
    name = "io.github.threeyang3.paperflow.reader"
    write(base / "Microsoft Edge/NativeMessagingHosts" / (name + ".json"), json.dumps({
        "name": name, "description": "PaperFlow Reader tab routing", "path": str(launcher),
        "type": "stdio", "allowed_origins": [f"chrome-extension://{extension_id}/"],
    }, indent=2).encode())
    return ext


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--python", type=Path, required=True)
    print(install(parser.parse_args().python))
