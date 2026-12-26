"""Generate the delivery queue exclusively from the public ReadPaper main tree."""

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile

import snapshot
from library import Library


def save(path: Path, value: dict, mode=0o640):
    data = json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        staging = Path(stream.name)
        try:
            stream.write(data)
            stream.flush()
            os.fchmod(stream.fileno(), mode)
            os.fsync(stream.fileno())
            stream.close()
            os.replace(staging, path)
        finally:
            staging.unlink(missing_ok=True)


def jobs(catalog: dict, analysis: dict, tree: dict) -> list[dict]:
    if tree.get("truncated") is not False:
        raise ValueError("Incomplete public tree")
    folders = {item["path"]: item["sha"] for item in tree["tree"] if item["type"] == "tree"}
    priority = {
        entry["paper_uid"]
        for entry in analysis["entries"]
        if any("<!-- paperflow-mcp-" in section["text"] for section in entry["sections"])
    }
    result = []
    for row in catalog["papers"]:
        folder, _, name = row["metadata_path"].rpartition("/")
        if (
            not folder.startswith("papers/")
            or name != "metadata.json"
            or not re.fullmatch(r"[0-9a-f]{40}", folders.get(folder, ""))
        ):
            raise ValueError("Missing public paper tree")
        # The directory includes metadata, reading notes, raw records and public PDF if any.
        token = hashlib.sha256(
            json.dumps([folders[folder], row], sort_keys=True).encode()
        ).hexdigest()
        result.append(
            dict(
                uid=row["paper_uid"],
                token=token,
                priority=row["paper_uid"] in priority,
                local_pdf=row["pdf_state"] == "link-only" and row["paper_uid"].startswith("arxiv:"),
            )
        )
    if len(result) > 2500 or len({r["uid"].casefold() for r in result}) != len(result):
        raise ValueError("Invalid catalog size or duplicate paper")
    return sorted(result, key=lambda r: not r["priority"])


def refresh(root: Path):
    target, catalog_path = root / "plan.json", root / "catalog.json"
    revision = snapshot._revision(live_main=True)
    prior = json.loads(target.read_bytes()) if target.exists() else {}
    if prior.get("revision") == revision and catalog_path.is_file():
        plan = prior
    else:
        prefix = f"/{snapshot.REPO}/{revision}"
        catalog = snapshot._get(snapshot.RAW, prefix + "/catalog.json", 4 * snapshot.MIB)
        analysis = snapshot._get(snapshot.RAW, prefix + "/analysis-index.json", 16 * snapshot.MIB)
        Library(catalog, analysis, revision)
        tree = snapshot._get(
            snapshot.API,
            f"/repos/{snapshot.REPO}/git/trees/{revision}?recursive=1",
            8 * snapshot.MIB,
        )
        plan = dict(schema=1, revision=revision, jobs=jobs(catalog, analysis, tree))
        save(catalog_path, catalog)
    plan["checked_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    save(target, plan)
    return plan


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    plan = refresh(cli.parse_args().root)
    print("Public revision", plan["revision"], "entries", len(plan["jobs"]))
