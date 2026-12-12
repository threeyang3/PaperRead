# Subscribing to Feeds

Add, inspect, trust, and sync a source with `paperflow source`. Trust modes are
`metadata-only`, `metadata-and-ai`, and `disabled`. Sync validates Feed/read
versions, checksums, paths, immutable records, and provenance before copying
data.

PaperFlow Automation can synchronize all explicitly enabled sources on an
Obsidian-native interval. The Control Center exposes trust, disable, removal,
one-source sync, and all-enabled-source sync controls. Subscription caches are
local-only and are excluded from later public Feed builds.

Missing PDFs can be downloaded only from the original source URL and are
validated for PDF header, expected hash, and size. Compatible analyses may be
reused. Local User Data is never overwritten, and all publisher analyses are
retained.

Subscriptions may request `raw`, `ai`, and `community` capabilities. Existing
configuration defaults to Raw/AI only. An explicit `capabilities: []` selects
no records. The current development build intersects the requested capabilities
with the source's advertised capabilities and the local trust setting.

| Trust | What a sync may import |
| --- | --- |
| `metadata-only` | Requested Raw metadata. Automatic PDF download, AI and Community imports are disabled. |
| `metadata-and-ai` | Requested Raw, AI and Community records. Automatic PDF download requires Raw and the download setting. |
| `disabled` | Nothing. |

These settings apply to subsequent imports. Previously saved records remain
on disk. A Vault note uses the analysis matching the original PDF hash. For
legacy metadata without a hash, the importer requires one source version
and one analysis source hash before it can select an analysis. If the target
Hub belongs to another paper, was created independently or holds a newer
revision, the importer leaves it in place. The Feed note does not reuse
locally derived PDF and figure paths from other versions.

Community revisions and retractions are
stored in a separate cache and rendered into `70 Community`; they never enter
personal Annotation/Review or AI.

Published Feed repositories include a generated `.gitattributes` and normalize
all checksummed text to LF. This is part of the checksum contract: a Feed must
still validate after a Windows clone with `core.autocrlf=true`.

ReadPaper is the shared archive for new analyses. Use `paperflow readpaper sync`
for its catalog. To read the historical CC BY 4.0 ArXiv-data Feed with an
existing client, use the commands below. [ReadPaper archive guide](readpaper.md)

```powershell
paperflow source add https://github.com/threeyang3/ArXiv-data.git --name arxiv-data
paperflow source inspect arxiv-data
paperflow source sync arxiv-data --dry-run
paperflow source sync arxiv-data
```

The `ArXiv-data` round-trip acceptance test published 29 Raw records and 29 AI
records, cloned the public GitHub repository with `core.autocrlf=true`, and
validated every checksum. The first remote sync created 58 subscription-cache
records, downloaded only the three newly missing PDFs, and rendered 29 notes.
A repeated sync created no records and reused all 58. Both runs reported zero
conflicts, zero User-data writes, and zero remote-code execution.
