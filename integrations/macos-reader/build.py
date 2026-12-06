"""Build the local Mac reader agent using PaperFlow's installed Python."""
import argparse
import plistlib
import shutil
import subprocess
from pathlib import Path

SOURCE = Path(__file__).resolve().parent


def build(app: Path, python: Path) -> None:
    python = python.resolve(strict=True)
    if app.exists():
        raise FileExistsError(app)
    resources = app / "Contents/Resources"
    executable = app / "Contents/MacOS/Reader"
    executable.parent.mkdir(parents=True)
    resources.mkdir()
    shutil.copyfile(SOURCE.parent / "zotero-paperflow/src/mac_reader_client.py", resources / "mac_reader_client.py")
    info = {
        "CFBundleIdentifier": "io.github.threeyang3.paperflow.reader",
        "CFBundleName": "PaperFlow 阅读助手",
        "CFBundleDisplayName": "PaperFlow 阅读助手",
        "CFBundleExecutable": "Reader",
        "CFBundlePackageType": "APPL",
        "CFBundleVersion": "2",
        "CFBundleShortVersionString": "1.1",
        "LSUIElement": True,
        "PaperFlowPython": str(python),
    }
    (app / "Contents/Info.plist").write_bytes(plistlib.dumps(info))
    subprocess.run(["/usr/bin/xcrun", "swiftc", "-O", str(SOURCE / "main.swift"), "-o", str(executable)], check=True)
    subprocess.run(["/usr/bin/codesign", "--sign", "-", "--options", "runtime", str(app)], check=True)
    subprocess.run(["/usr/bin/codesign", "--verify", "--strict", str(app)], check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("app", type=Path)
    parser.add_argument("--python", required=True, type=Path)
    args = parser.parse_args()
    build(args.app, args.python)
