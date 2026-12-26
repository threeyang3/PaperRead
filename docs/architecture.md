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

## 可选的公开资料后台任务

[云端工作进程](../cloud-worker/README.md) 独立检查 ReadPaper 的公开提交与 arXiv 版本，生成按论文区分的变更清单和每日发现报告。客户端通过现有 SSH 通道上报公开标识的处理状态。清单和本地版本不一致时只允许快进到同一提交。没有变化时跳过 Git 拉取和目录重建。若本地文件被手工移动，需检查本机映射，云端回执只表示此前交付成功。

Core 在本机按版本获取仅有链接的 arXiv PDF，检查可用的来源摘要，生成和保护本地阅读页。Zotero 关闭期间仍可归档，插件在下次运行时通过对象 API 校验条目、集合与附件。浏览器登录、阅读会话、私有标注和文库均保留在客户端。Core 端口仅限回环地址。

已在本机授权公开发布的 GPT Pro 追问由独立发布进程处理。仅投递绑定后、授权有效期内、属于公开论文的一轮问答。云端使用单独的工作副本，保留现有 MCP 的发布流程和授权。按问答编号与内容摘要核对回执，遇到主分支变化则重新核对或暂停。本机收到匹配的提交回执后才确认发布。未绑定的桌面继续沿用原有配置。
