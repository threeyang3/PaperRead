# Repository separation

Use ReadPaper for public paper analyses and PaperRead for the application.

| Repository | Purpose | License | Update trigger |
| --- | --- | --- | --- |
| `threeyang3/PaperRead` | Python application, schemas, migrations, templates, Obsidian integrations, tests and releases | MIT | reviewed software changes |
| `threeyang3/ReadPaper` | Current paper catalog and analysis index, reading notes, archived Feed records and scoped web results | Preserve the licence and attribution of each source | Add the source and regenerate the indexes |
| `threeyang3/ArXiv-data` | Historical Raw metadata, AI analyses, Feed manifests and checksums for existing subscribers | CC BY 4.0 | Historical snapshot |

The split prevents a routine paper refresh from creating a software release and
prevents application source changes from altering the subscribed data history.
It also gives each artifact an accurate license and a stable URL.

## Writing new analyses

Write new public analyses to ReadPaper. Its root `analysis-index.json` associates
each source file and its SHA-256 with a paper UID. Keep Markdown notes, original
Feed provenance and web result envelopes in their documented formats. Run
`python scripts/build_catalog.py --write` followed by
`python scripts/build_catalog.py --check` in the data checkout, then commit the
source and its updated indexes together. [Archive guide](readpaper.md)

Use a dedicated checkout for the legacy Feed publisher. It replaces its
managed `papers/` tree during a build. Running it against ReadPaper's
`main` could remove the archive's notes and PDFs.

## Historical subscription data

`ArXiv-data` may contain only:

- normalized source metadata;
- schema-valid AI analysis with complete provenance;
- feed manifests, schemas and checksums;
- explicitly selected, licensed and canonical-hash-verified Community
  contribution revisions when that capability is intentionally enabled;
- repository documentation and validation automation.

It must not contain PDFs, extracted full text, rendered notes, User records,
credentials, local paths, logs, databases, caches or executable content supplied
by a publisher.

PaperFlow enforces this boundary with `publish build`, `publish validate` and
`publish scan` before any commit or push. Subscribers clone the repository as
data, validate it, recompute Community `content_sha256`, and never execute
repository content. PaperRead feature branches and PRs contain application
code only; they must not carry a real Vault outbox or user contribution.

## Branches and automation

PaperRead runs
cross-platform tests, build, migration and Feed-compatibility checks; tagged
software releases remain a separate owner-authorized action. ArXiv-data runs
its own validate-and-package workflow on pushes and pull requests. That
workflow installs the validator from PaperRead `main`, validates all records
and checksums, runs the public-data scan, and uploads a portable Feed ZIP.

Existing clients can read the historical Feed at the same address.

```text
https://github.com/threeyang3/ArXiv-data.git
```

The PaperFlow 1.5 source and simulated migration tests can be complete while
the real `ArxivLearn` Vault is still on Workspace schema 2. That Vault's
dry-run, apply, link verification, Doctor and audit belong to the separate
Vault project and are never performed by pushing PaperRead.
