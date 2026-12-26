# Architecture and data layers

PaperFlow separates the installed application, per-user Workspace, Obsidian
Vault projections, Public Feed, and local User Data.

## Data layers

- **Raw**: immutable source/version snapshots containing factual metadata and
  source URLs, never AI scores or user state.
- **AI**: immutable append-only analyses keyed by paper content hash, provider,
  model, prompt version, schema version, and analysis profile.
- **User**: local sidecars plus `user_*` Obsidian properties. Existing note
  values and user tags are merged and never overwritten by Feed sync.
- **Derived**: Markdown notes, Bases, dashboards, briefs, indexes, and caches;
  these can be rebuilt only after merging User Data.
- **Community Contribution**: immutable, explicitly selected public snapshots.
- **Subscription Cache**: validated read-only remote revisions and retractions;
  it never writes User Annotation, Review, `user_*`, or AI.

User data separates paper state, Annotation, and Review. In Obsidian/PDF++
compatibility mode, Annotation Markdown is the editable truth and its JSON is
rebuildable. In Zotero primary mode, the Zotero Reader object is the editable
truth and Core stores only a SYSTEM_MANAGED mirror. Anchors bind to an
immutable PDF version/hash and retain revision history during reanchoring.

Caption-backed visual assets are also Derived. The extractor ranks
architecture/framework/overview/pipeline figures, renders bounded PDF page
regions to PNG, writes a checksummed per-paper manifest, and adaptively embeds
high-value figures in a category-balanced visual guide. Selection stops when
marginal value is low; 12 is a safety ceiling rather than a target.
Missing reliable captions produce no asset instead of a fabricated diagram.
Original captions and in-figure text are not translated.

Derived relationship indexes keep verified citations separate from semantic
similarity, record source/evidence/confidence, and project only Obsidian
wikilinks into the flat paper frontmatter. `compose_record()` is the sole
render input path and merges Raw, AI, User, and Derived layers.

Because Derived is applied after the aggregate compatibility record, path
migrations must update modeled rebuildable fields such as `paper_pdf_path`,
`pdf_path`, and `source_pdf_path` in the Derived record before rendering.
Workspace v3 performs those updates atomically. Visual asset `path` values
remain PNG paths and are never rewritten as PDF paths; visual manifest v1 binds
to the source PDF by SHA-256 rather than by a mutable path.

Schema and application versions are independent. Data newer than the installed
reader is rejected; older data requires an explicit migration.

PDFs are version-addressed at
`80 Attachments/Papers/<year>/<paper_id>/v<version>.pdf`; the Derived pdf-index
records every hash and the preferred current version.

## Zotero/Core boundary

Vault automation defaults to `obsidian.scheduler_owner: obsidian`. Selecting
`core` moves daily discovery, Inbox processing, and subscription sync to a
Core thread that checks every 20 seconds, without Obsidian IPC. Beijing dates,
durable job history and the existing plugin runtime markers prevent repeat
runs after restart. Failed daily attempts require explicit recovery; they do
not repeat on every tick. Manual Obsidian commands remain available and the
pipeline file lock prevents simultaneous writes. A live healthy Core claiming
ownership suppresses Obsidian automatic triggers; unavailable Core permits the
existing Obsidian fallback. Automatic Feed publication remains separate.

Windows `zotero service autostart --apply --vault <vault>` registers a
current-user login task using the active environment's `pythonw.exe`, limited
privileges, no execution time limit, and three retries after abnormal exits.
It runs `service serve` directly so Task Scheduler supervises the actual
service. `--remove` removes the login task; it does not stop a running Core.

Zotero is the primary bibliographic, PDF, and Reader-annotation owner.
PaperFlow's Zotero plugin uses only public object APIs to create or inspect
Collections, items, attachments, and annotations. It never opens or modifies
`zotero.sqlite`. PDF bytes cross only the authenticated loopback staging
protocol; Core verifies offset, PDF magic, size, and SHA-256 before canonical
storage or analysis.

Core owns immutable AI records, mappings, jobs, and SYSTEM_MANAGED annotation
mirror JSON. Obsidian receives the canonical AI projection; Zotero receives a
secondary Markdown attachment through `Zotero.Attachments.importFromFile()`.
Zotero Reader annotations remain the editable truth, while their Core JSON is
read-only and rebuildable. Legacy Obsidian Annotation Notes are preserved but
are not generated for new Zotero annotations.

The loopback API uses short-lived bearer sessions. One valid session can
create a device pairing: Zotero stores the device secret locally and Core
stores only its hash. Later Core restarts issue a fresh session through that
pairing, so long-lived bearer tokens are neither embedded in the plugin nor
committed to a Workspace.

The plugin registers its native settings pane through `PreferencePanes` and
adds a Tools menu per main window, so configuration never depends on a selected
item. Settings handlers access the script sandbox through the native
`Zotero_Preferences.getScope(paneID)` API; a small bootstrap bridge
owns shared connection state and refreshes cached event settings on save.
Fully qualified plugin preferences use Zotero's global preference branch,
with recovery of earlier mistakenly prefixed settings. Changing the Core URL
discards credentials bound to the previous endpoint.

## Application service and retry boundary

The formal `paperflow paper add|analyze|refresh|render|inspect` commands and
Form Flow requests enter through `PaperApplicationService`. `AddPaperRequest`
separates adapter input from persisted schemas, while `OperationResult` gives
CLI and request adapters the same status, stage, paper identity, artifacts,
warnings, and retryability vocabulary. The service resolves the explicit
Vault, owns the Workspace lock, and delegates to the existing import/render
pipeline; hidden top-level compatibility aliases call the same service and do
not maintain a second workflow.

When an existing paper receives explicit Form Flow user intent, immutable
system work remains deduplicated. The service merges the intent with current
user state and immediately refreshes the User sidecar, Paper Hub frontmatter,
compatibility JSON, and SQLite projection. It does not download the PDF,
extract text, or invoke AI again, and it does not rewrite User Note, Review, or
Annotation artifacts.

PDF download and text extraction complete before AI analysis. If AI fails,
PaperFlow records a retryable aggregate checkpoint containing the canonical
PDF/text paths, hashes, status, and error. `paper analyze` resumes from those
local assets instead of downloading or extracting again. `paper inspect`
reports this state together with Raw, AI, Hub, User Note, Review, Annotation,
manual-review, and latest-job evidence.

## Localized presentation layer

Generated-paper YAML keys are a stable interoperability contract and remain in
English. PaperFlow Automation adds a locale-sensitive presentation layer over
Obsidian's native Properties panel: Chinese locales see Chinese labels, while
English locales and focused property-name inputs expose the canonical keys.
This layer changes no note content, schema, query, Base, or Feed data.

## 服务器与本机的分工

[PaperFlow MCP](../mcp-server/README.md) 和本机 Core 独立运行。公开读写不依赖 Mac 在线。

| 位置 | 工作 | 数据边界 |
| --- | --- | --- |
| 服务器 | 公开索引检索、OAuth、获准的分析与讨论更新、排队发布、更新快照 | 只有独立发布账户使用 ReadPaper 写入密钥 |
| ReadPaper | 按论文编号组织公开元数据、可公开的文件与公开记录 | 不把只有访问链接的 PDF 自动提交到 GitHub |
| 本机 Core | 更新工作副本、校验原文、处理本地文件、生成 AI 分析页和 Markdown、维护个人映射 | 只监听回环地址，保留设备配对、本机路径和用户修改 |
| Zotero 与 Obsidian | 写入个人文库、读取标注、渲染阅读界面及本地笔记 | Zotero 通过插件对象 API 修改文库。不同内容的附件保留版本 |

进一步减轻客户端任务时，可以先把公共元数据发现、版本检查和变更清单生成放到服务器。清单仅含公开的论文编号、来源、版本、提交与哈希。客户端上线后主动拉取，校验来源与版本，再补齐本地文件。已归档的 PDF 仍可离线阅读。Zotero 关闭时，Core 可以继续归档，插件等下次启动后写入。

本机 GPT Pro 阅读会话和个人 Vault 的操作依赖本机授权。若以后将已开启的追问发布任务交给服务器，应先统一两个发布流程的记录格式、授权范围和去重标识。先在隔离数据上核对结果，再将同一记录切换到一个发布者，避免两端重复推送。不要上传浏览器会话或将 Core 端口暴露到公网。
