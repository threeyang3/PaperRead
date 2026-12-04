# Data model

Raw schema 1 stores immutable source/version facts. AI schema 1 stores
append-only analyses and complete provenance. User schema 1 stores local
reading state and tags. Derived data can be rebuilt only after merging User
Data.

Every versioned record includes `schema_version`, `paper_uid`, and
`extensions`. Unknown legacy fields are placed in `extensions` and survive
round trips. Feed schema 2 retains v1 Raw/AI paths and adds opt-in Community
Contributions, per-paper manifests, profiles, and retractions. Feed v1 remains
readable as a source without community capability.

## Paper identity

The `paper_uid` joins the paper, its private annotations, analyses and discussions.
Existing arXiv IDs omit version suffixes. DOI IDs use normalized lowercase DOIs.
Core assigns `url:<16 hex digits>` to papers imported from a generic source URL,
using the first 16 hexadecimal digits of the SHA-256 of its normalized URL.

In the 1.7.0 preview, the Zotero plugin assigns `local:<UUID>` on first use
when a bibliographic item has no recognized identity. A title alone is enough.
The plugin stores the chosen UID in the editable item's Extra field and retains it
when a DOI or arXiv ID is added later. A loose PDF must first have a bibliographic
parent. A read-only library cannot persist a new binding in Extra.
Copy the same UID into ReadPaper's `metadata.json` as `id` when archiving the
paper. Two independent registrations of a manuscript can have different UIDs.

Annotation schema 1 and Review schema 1 are private User protocols. Community
schema 1 is separate and never reuses private JSON directly. Zotero Reader
annotations do not use Annotation schema 1 as their editable store; Core
projects them into separate SYSTEM_MANAGED mirror JSON keyed by paper UID and
Zotero annotation key.

Visual assets are Derived data nested under `extraction.visual_assets` in the
legacy projection and in the Derived record. Each PDF has an adjacent
`<paper-id>.assets/manifest.json` conforming to
`visual-assets.schema.json`. The manifest records only reproducible figure
provenance: PDF hash, figure number, source page, original caption, relative
path, dimensions, classification, score, and image hash. It does not change
Raw, AI, or User schemas and is never part of a Public Feed.

Paper-note schema 2 adds formally migrated flat projections:
`paper_title_display`, entity links, verified local citations, unresolved
citation IDs, and semantic related-paper links. Relationship indexes remain
Derived and retain relationship type, evidence, confidence, and generator
version. `paper_title` remains the unmodified source title.

Each Annotation has one preferred anchor revision plus preserved historical
anchors. Anchors contain PDF version/hash/page, FragmentSelector, optional
TextQuote/TextPosition selectors and rect, and selected-text hash.
