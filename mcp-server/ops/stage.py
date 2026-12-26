"""Materialize only the reviewed source/templates for comparison, never install them."""

import argparse
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
MODULES = (
    "archive_edit",
    "library",
    "notes_store",
    "notes_tools",
    "oauth_clients",
    "owner_oauth",
    "publisher",
    "records",
    "server",
    "snapshot",
)
TEMPLATES = (
    "gemini.caddy",
    "records.caddy",
    "gemini.service",
    "write.service",
    "publish.service",
    "refresh.service",
    "refresh.timer",
    "published.path",
)


def hostname(value: str) -> str:
    value = value.lower()
    labels = value.split(".")
    if (
        len(value) > 253
        or len(labels) < 2
        or not labels[-1].isalpha()
        or not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in labels)
    ):
        raise ValueError("Use a DNS hostname without a scheme, path, port or wildcard")
    return value


def stage(output: Path, main: str, gemini: str, label: str) -> None:
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,62}", label):
        raise ValueError("Use a simple operator-facing server label")
    main, gemini = hostname(main), hostname(gemini)
    if main == gemini:
        raise ValueError("The two OAuth issuers need distinct hostnames")
    if output.resolve().is_relative_to(ROOT.parent):
        raise ValueError("Keep deployment files outside the repository")
    output.mkdir(mode=0o700)
    for directory, files in (
        ("src", [name + ".py" for name in MODULES]),
        ("ops", ["paperflow-" + name for name in TEMPLATES]),
    ):
        (output / directory).mkdir()
        for name in files:
            path = ROOT / directory / name
            if path.is_symlink() or not path.is_file():
                raise ValueError(f"Missing or linked source: {name}")
            text = path.read_text(encoding="utf-8")
            text = re.sub(
                r"(?:paperflow|gemini)\.example\.org",
                lambda match: main if match[0].startswith("paperflow") else gemini,
                text,
            )
            if name == "owner_oauth.py":
                text = text.replace("请在 mcp-host 上", f"请在 {label} 上")
            (output / directory / name).write_text(text, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="A new directory outside the checkout")
    parser.add_argument("--main", required=True, help="Primary issuer hostname")
    parser.add_argument("--gemini", required=True, help="Gemini issuer hostname")
    parser.add_argument("--label", default="mcp-host", help="Server name on the pairing page")
    args = parser.parse_args()
    stage(args.output, args.main, args.gemini, args.label)
