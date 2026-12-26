# Releasing

Desktop release builds require Go 1.22+ on the packaging machine to cross-compile the launchers. The Go build uses only the standard library. Platform downloads and SHA-256 digests are pinned in `scripts/desktop/launcher/assets.json`. Update pins against the upstream release assets. [Python distributions](https://github.com/astral-sh/python-build-standalone/releases) · [Portable Git distributions](https://github.com/desktop/dugite-native/releases)


## Release candidate checks

CI and tag-triggered Release call `.github/workflows/quality-gates.yml`. Routine CI selects jobs by path. **Release always requests the full gate**.
The release gate still covers Python 3.11–3.13 on Windows, Ubuntu and macOS,
locked/latest-compatible dependencies, all Python tests, thirteen Node integration
entries, Ruff, format, Mypy, coverage, pip-audit, Feed/migration contracts,
build, packaging, wheel install, initialized-workspace/Doctor smoke and the
real Windows Offline Installer smoke. Ubuntu/Python 3.13 is covered by the
quality/coverage job instead of a second identical full pytest job.

## CI frequency and scope

- Automatic validation runs once for a main push or PR; feature-branch pushes
  do not start a second copy. New commits cancel superseded validation only.
  Release has no cancellation group and still waits for all quality gates.
- Routine application, test, schema, template and prompt changes run Linux
  Python 3.13 full pytest/coverage, static checks, version checks, dependency
  audit and the thirteen Linux Node integration entries. The full pytest includes
  the golden workflow, Feed, migrations, compatibility and packaging tests.
- OS/path/storage integration, dependencies, installers/build tooling,
  workflows and unknown files additionally run the full compatibility matrix
  and Windows release build. Expensive Python jobs wait for the base quality
  gate. Scope rules and real multi-commit/rename/PR-range tests live in
  `.github/ci_scope.py` and `.github/test_ci_scope.py`.
- Documentation-only changes run a Linux package build/audit because docs,
  README and licence files are shipped in the sdist/install archives. They do
  not run unrelated cross-platform tests. Templates/prompts are product
  inputs, not documentation-only changes.
- `Build`, `Feed validation` and `Migration tests` are manual diagnostic
  workflows; their checks remain in automatic CI, without duplicate runs.
- **Before release**, require the final commit's full checks: use CI → Run
  workflow for manual verification when necessary. A version tag always runs
  the full reusable gates before publication, even for documentation-only
  changes. Never reuse a result from a different commit or skip a required
  gate to save minutes. Do not create a tag without release authorization.
- Validate locally and batch related changes before pushing. Dependencies are
  cached, but installs, audits and required checks still run. Do not repeatedly
  retry quota failures or deterministic test failures.

For pull requests affecting readers or installation, CI
passes the Windows-built ZIP to a macOS runner. It checks the bundle checksum,
installs the bundled wheel in a new environment, and opens one disposable Vault
with native Zotero and Obsidian. The client test uses a synthetic paper and a
fixed model so it can check that the model survives the handoff. The daily
Edge upload has its own [π0.5 acceptance record](audits/windows-full-workflow-2026-11-29.md#2026-11-30-日常库-edge-写回验收).

The tag workflow checks that the tag version matches Python, Obsidian and
Zotero manifests, and that the tag commit belongs to `main`. It then enters the
protected `production-release` Environment, creates a Draft Release, uploads
and verifies every file plus `SHA256SUMS`, and only then publishes the draft.
Configure the Environment required reviewer in GitHub repository settings.

Install from `requirements/release-py311.txt`, `release-py312.txt`, or
`release-py313.txt` with `--require-hashes`. Regenerate all three only through
`scripts/update_locks.ps1`, review the diff, run both dependency lanes, and run
pip-audit. The Offline Installer contains no `paperflow.cmd` shim: after
installation use the installed `paperflow` console script. It is an install
bundle, not a truly portable Python runtime.

Local packaging tests build the current sources once in a temporary directory.
They leave existing `dist/` files untouched. To verify a specific candidate
without rebuilding, pass `--release-dist=dist` to the packaging tests.
The Windows release and documentation jobs reuse their preceding build.

For a local release candidate, run the following checks.

```powershell
Get-ChildItem tests/integration/*.js | ForEach-Object {
    node $_.FullName
    if ($LASTEXITCODE -ne 0) { throw "Node integration failed" }
}
.\.venv\Scripts\python.exe scripts/check_versions.py
git diff --check
.\.venv\Scripts\python.exe scripts/build_release.py
.\.venv\Scripts\python.exe -m pytest tests --release-dist=dist
```

Verify every line of `dist/SHA256SUMS`, run Doctor and audit against a
disposable initialized Workspace, and confirm archive privacy tests exclude
Vault data. Passing these gates verifies the application source and release
artifacts; it does not claim that the separate real `ArxivLearn` Vault has
completed its Workspace v3 migration.

The release workflow creates a draft-first GitHub Release for
`vMAJOR.MINOR.PATCH` tags and publishes it only after asset verification.
PaperFlow source code is MIT licensed. A public
Feed must still declare its independent data licence; the current public data
repository uses CC BY 4.0. PyPI upload and remote publication require explicit
owner authorization.

Reader assets include

- `PaperFlow-Zotero-<version>.xpi` and `zotero-update.json`;
- `PaperFlow-Obsidian-<version>.zip`, containing the complete
  `paperflow-automation/` plugin directory;
- exact `main.js`, `manifest.json`, and `styles.css` assets for Obsidian
  release installers such as BRAT.

## Server package (since 1.8.0)

`PaperFlow-Server-<version>.zip` contains the optional MCP and cloud services.
Review `scripts/server-files.txt` when adding modules or tests. Package only
reviewed sources and deployment templates. The Windows builder normalizes
line endings for Linux. Check the extracted server bundle with Python 3.12,
using the locked MCP environment and a disposable working directory.

```sh
(cd mcp-server && PYTHONPATH=src python -B -m unittest discover -s tests)
PYTHONPATH=mcp-server/src:src/paperflow python -B -m unittest discover -s cloud-worker
```

An audited local clone of the public archive can be passed as
`READPAPER_TEST_DIR` to exercise both clients against a temporary Git remote.
Never supply live credentials. The desktop bundle includes the two service
guides for reference. Server deployment and authorization remain separate.

All of these files must appear in `dist/SHA256SUMS` and pass the packaging
audit before a tag is pushed.

PaperRead and ArXiv-data are released independently. A PaperRead tag publishes
software artifacts. An ArXiv-data push validates the Feed and builds the
`ArXiv-data-feed.zip` workflow artifact, but does not create or imply a
PaperRead software version.

Normal feature-branch commits and draft PR updates do not create a release.
Do not create a release tag until the owner separately authorizes the public
GitHub Release. Never stage `.paperflow`, PDFs, current Vault notes, backups,
logs, databases, Community outbox content, or subscription caches.
