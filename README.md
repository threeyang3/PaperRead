# PaperFlow

PaperFlow connects Zotero's PDF reader to an Obsidian Vault through a local Core.
You can read and annotate in Zotero, keep a private notebook in Obsidian, and
reuse analyses already produced in a browser or saved in a ReadPaper archive.

## 1.8.0 稳定性更新

在 Obsidian 检查文库和发布队列，在 Zotero 逐篇核对 PDF、分类和分析附件。PaperFlow 可以把已有精读和讨论整理到同一份研究档案，无需重新调用模型。

| 使用场景 | 1.8.0 下载 | 包含内容 |
|---|---|---|
| 在电脑上读论文、做标注或连接已有服务 | [PaperFlow-Offline-Installer-1.8.0.zip](https://github.com/threeyang3/PaperRead/releases/download/v1.8.0/PaperFlow-Offline-Installer-1.8.0.zip) | 桌面安装器、Core、Obsidian 与 Zotero 插件 |
| 自行部署网页 AI 入口或云端任务 | [PaperFlow-Server-1.8.0.zip](https://github.com/threeyang3/PaperRead/releases/download/v1.8.0/PaperFlow-Server-1.8.0.zip) | MCP 服务端、云端任务、共享协议和部署说明 |

从[正式发布页](https://github.com/threeyang3/PaperRead/releases/tag/v1.8.0)下载所需文件，按 [SHA256SUMS](https://github.com/threeyang3/PaperRead/releases/download/v1.8.0/SHA256SUMS) 核对校验值。桌面安装器不会部署服务器。已有库请先备份文库和发布队列，再按[升级与回退步骤](docs/stability-1.8.md)操作。

**Gemini MCP** 支持在搜索时附上精读片段，查询归档时按需返回正文摘要。新建、修改和恢复记录分别预览。明确确认公开发布后，`pending` 表示记录已保存并排队，需等到 `published` 且有提交号和链接才能确认已公开。[授权与回执](docs/stability-1.8.md#网页-ai-与公开记录)

## 本机阅读与换机

- **PaperFlow 支持选目录安装。** 解压后双击安装器，选好 Obsidian 论文库，安装器会自动准备专用 Python 和 Git，安装 Core 和两个 PaperFlow 插件、初始化仓库并开启 ReadPaper 同步。首次重新打开 Zotero 后，在 **工具 → 插件** 中打开 **PaperFlow for Zotero** 开关，即可自动连接所选库，无需复制令牌。[图形安装与首次打开](docs/getting-started.md)
- macOS 上的 Core 意外退出后会自动恢复。Zotero 保持打开，GPT Pro 在断线期间收到的回复会补入论文章节和讨论日志。开启自动发布的库会继续同步到 ReadPaper。[断线恢复](docs/installation/macos.md#已安装论文库的断线恢复)
- 首次安装或换机时，从同一构建安装 Core、Obsidian 插件和 Zotero 插件。已有库保留原论文、PDF、分析和私人笔记，在新电脑运行安装器并选择已有库即可连接两个客户端。[Windows](docs/installation/windows.md) · [macOS](docs/installation/macos.md) · [Linux](docs/installation/linux.md) · [搬迁已有库](docs/installation/move-workspace.md)
- 在 Obsidian 控制中心的 **分析已有论文** 复制当前论文的提示词，通过 Zotero 的 GPT Pro 在 Edge 分析，再点 **导入已复制的 GPT Pro 回复**。已有结果也可直接选 JSON 文件。展开 **ReadPaper 仓库与其他分析后端** 可开启归档 PDF 和解读自动同步，之后在 Obsidian 的 Paper Hub 和 Zotero 的 PaperFlow 集合查看更新。[ReadPaper 目录与论文](docs/readpaper.md) · [GPT Pro 设置与日常用法](docs/web-analysis-exchange.md)
- **Mac 上的 ChatGPT 可以按论文续聊。** 在 Zotero 的 GPT Pro 侧栏提问，PaperFlow 阅读助手会在日常 Edge 的后台打开这篇论文的对话，确认连接后发送。切回时继续原对话。[首次启用阅读助手](docs/web-analysis-exchange.md#mac-按论文切换-chatgpt-对话)

- **可为每个论文库开启 GPT Pro 追问自动发布。** Zotero 的新回复会自动更新精读、讨论日志和索引。本机发布模式会在开启或恢复时补发缺少的历史问答。绑定服务器后，仅处理符合当前公开授权的问答。[自动发布设置](docs/readpaper.md#自动发布-zotero-gpt-pro-追问到阅览室)
- **可选服务器同步。** 服务器检查公开资料更新、生成每日发现清单，并接收已授权的公开追问。本机负责离线阅读、私有 PDF、文库与标注。[部署与数据范围](https://github.com/threeyang3/PaperRead/blob/v1.8.0/cloud-worker/README.md) · [使用说明](docs/readpaper.md)
- 新的公开论文分析统一写入 **ReadPaper**。在档案根目录按 `paper_uid` 查 `analysis-index.json`，可以找到精读笔记、历史 Feed 分析和网页 AI 结果。日常使用可以关闭 Feed 订阅和发布。[公共论文档案](https://github.com/threeyang3/ReadPaper)

The application and each Vault are separate:

- the installable application lives in `src/paperflow`;
- every Vault has its own `.paperflow/workspace.yaml`;
- Raw and AI records are immutable/versioned;
- User Data remains local and is never published;
- Markdown, Bases, dashboards, briefs, PDF indexes, and read-only Community
  Notes are derived projections.
- private Annotations and Reviews remain local User data;
- Community Contributions are immutable opt-in public snapshots and
  subscription caches never become User or AI data.

PaperRead distributes the MIT-licensed application. ReadPaper is the public
archive for new analyses and retains each source's attribution and licence.
Existing Feed clients can still subscribe to the historical CC BY 4.0
ArXiv-data snapshot. [Repository guide](docs/repository-separation.md)

[PaperFlow MCP 服务端](https://github.com/threeyang3/PaperRead/blob/v1.8.0/mcp-server/README.md) 与桌面客户端在本仓库分别维护。参阅[服务器与本机的分工](docs/architecture.md#服务器与本机的分工)。

## Install and initialize

Extract the desktop installer and select your Obsidian vault. It sets up Python,
Git, Core and both client plugins. The first installation needs internet access.
[PaperFlow 1.8.0 release](https://github.com/threeyang3/PaperRead/releases/tag/v1.8.0) · [Setup guide](docs/getting-started.md)

If you installed the Core CLI manually, you can initialize a vault and check a first paper.

```powershell
paperflow init --vault "D:\Notes\Research"
paperflow doctor --vault "D:\Notes\Research"
paperflow paper add "https://arxiv.org/abs/2504.16054" --vault "D:\Notes\Research"
paperflow paper inspect "arxiv:2504.16054" --vault "D:\Notes\Research"
```

Manual paper entry uses the Form Flow plugin (`form-flow`) 0.0.8 or newer.

Core can own background scheduling independently of Obsidian. On Windows,
`paperflow zotero service autostart` manages a current-user login task; legacy
`schedule` commands still only inspect or remove old pipeline tasks. The
Obsidian scheduler is retained for compatibility and yields to a verified Core
owner. See [automation](docs/automation.md).

Chinese Obsidian locales receive Chinese UI labels, dashboards, prompts, and
generated explanation sections where practical. Original paper titles,
abstracts, quotations, citations, and extracted text are not mechanically
translated.

PaperFlow Automation includes an Obsidian-native Control Center. It
opens automatically after the Obsidian workspace is ready (this can be
disabled in the plugin settings). Its first view is an extensible research task
workspace: collecting and discovering papers, browsing the library, continuing
the reading or reproduction queues, reviewing daily intake, analyzing imported
papers, and configuring an Agent are independent entry points. Feed
synchronization, publishing, migration, and maintenance are grouped under
Advanced tools. Open a generated paper note and run **PaperFlow: Open paper
reading workspace** to arrange the versioned PDF, private annotations, private
review, and read-only Community Note. PDF++ is recommended; native Obsidian
page links remain the fallback. These are independent capabilities.
The layout uses four distinct leaves: PDF and Review are explicitly anchored in
the main split, while Annotation and Community occupy separate right-sidebar
leaves; completion waits for and focuses the PDF leaf.
The installed plugin entry point is self-contained: `main.js` has no relative
runtime module dependency, so Obsidian Electron can load it independently of
the renderer's current working directory or CommonJS resolution base.
Use **PaperFlow: Create annotation from current PDF / selection** from the
command palette, ribbon, file menu, or Control Center. PDF++ 0.40.31 can supply
its selection-link syntax through a feature-detected command/clipboard adapter;
otherwise the modal uses a native page link and explicit text input. All saves
go through the PaperFlow CLI, private Annotation schema, conflict guard, and
index rebuild. The reading workspace asks the central CLI for the configured
per-paper index path instead of assuming a year-based folder; legacy index
files are retained and user-authored text is imported without duplication.
Direct PDF editing remains disabled.

## Zotero 主阅读前端

PaperFlow 把 Zotero 作为论文管理和 PDF 阅读的主要前端，Obsidian PDF 功能保留为兼容模式。
可直接从 arXiv 保存到 Zotero 个人文库，可保留在未分类或放入任意分类。Core 自动建立论文主页，PDF 到齐后补上原文链接。打开当前 PDF，在 Zotero 的 GPT Pro 阅读侧栏提问；新网页回复会自动进入 Papers 的对应章节和讨论日志。需要完整结构化分析时，右键论文选择 **PaperFlow：使用 GPT Pro 分析…** 准备提示词。[网页分析步骤](docs/web-analysis-exchange.md)

**本地开发版**可以在 Zotero 选择 **GPT Pro 精读…**，确认后通过 macOS 的 ChatGPT 论文模式精读当前 PDF。也可在 **控制中心 → 队列** 开启首次打开或新收藏时自动精读，默认关闭。GPT Pro 提供全文文本，需查看原始图表时可手动附上 PDF。精读后可在 Zotero 或 Obsidian 查看正文、核对疑点。原版 GPT Pro 可继续独立更新。[开发版操作与状态说明](docs/web-analysis-exchange.md#本地开发版的快速精读)

在 **控制中心 → 分析** 查看精读进度、跳到 PDF 对照图表，或复制针对图表和公式的补充问题。若同一条目标明更高的 arXiv 版本，打开新版 PDF，选择 **核对新版** 并确认，可保留旧版并对照方法、结果与结论的原文摘录。版本切换本身不会发送论文。

开发版的 **控制中心 → 工作台** 可按待精读、待复核、有新版和最近追问等状态筛选论文。在 **分析** 页可先做 **连接自检**，再按 **全文引用覆盖** 逐项核对方法、结果、局限、附录和图表。补充精读需要逐轮确认，同一份精读结果最多尝试三轮。新版默认使用独立会话，也可明确选择沿用上一版会话或单独对比两版。[工作台和精读指南](docs/web-analysis-exchange.md#从工作台开始)

命令行也可以检查本机连接。

```text
paperflow zotero detect --vault <vault>
paperflow zotero status --vault <vault>
paperflow zotero doctor --vault <vault>
```

检测会读取活动 Profile 和 `prefs.js` 来识别自定义 data directory，只探测
`127.0.0.1` Local API，绝不直接读写 `zotero.sqlite`。Zotero 插件位于
`integrations/zotero-paperflow`；选中论文后会通过公开对象 API 导出元数据并把
PDF 分块发送到已认证的 Core staging，Core 校验 SHA-256 后才写入 canonical data。

2026-07-28 已在隔离 Zotero 9.0.6 Profile 中用 π0.5
（`arxiv:2504.16054`）完成真实闭环：创建/复用 `PaperFlow` Collection、创建条目、
导入并校验 PDF、生成 mapping、分析或复用既有 AI、附加 Markdown、生成 Obsidian
主投影，并把 Zotero Reader 高亮/评论镜像到 Core。首次用随机 session token 配对后，
插件会用本机设备密钥自动续期；Core 重启不再要求反复复制 token。主 Profile 没有被
用于该写入验收。

Core 的 loopback 服务和安全身份映射也可先行使用：

```text
paperflow zotero service start --vault <vault>
paperflow zotero service status --vault <vault>
paperflow zotero link --items-json <zotero-export.json> --vault <vault>
```

服务只绑定 `127.0.0.1`；身份匹配优先使用精确 arXiv/DOI，只有标题的候选不会静默合并。
There is no arbitrary shell input; remote push has a separate confirmation and
repeats validation and privacy scanning.

Imported PDFs now produce a caption-backed visual guide in each paper note.
For arXiv papers, PaperFlow first tries the version-pinned HTML reading page
and downloads the original single-image figure; unavailable or composite
figures safely fall back to PDF cropping.
Architecture, framework, overview, and pipeline figures are prioritized; the
original figure text and captions are not translated. Template v6 selects a
variable number of traceable figures by quality, semantic coverage, and
duplication, with 12 only as a safety ceiling. Captions collapse by default and every image records
its HTML/PDF provenance and links to its original PDF page. Existing papers can be updated from the Control
Center with **Extract paper figures** or with `paperflow paper visuals --all`.
The derived PNGs and manifests stay local and are excluded from Public Feeds.

Paper Workspace artifacts are separated by ownership: `10 Papers` is the
stable Paper Hub, `20 AI Analyses` contains generated analysis snapshots, and
`60 User Notes` contains prose that PaperFlow never regenerates. Existing
`USER_NOTES_START/END` blocks can be migrated with a backup and dry-run:
`paperflow migrate user-notes --dry-run` followed by `--apply`. Display titles
(`paper_display_title`/`paper_short_title`) are derived from the source title;
Paper Hub filenames use a readable short-title fragment followed by the arXiv ID
(for example `π₀.₅-2504.16054.md`). The ID remains the stable identity and is
preserved in YAML/aliases. Existing ID-only Vaults can be migrated with
`paperflow migrate readable-paper-paths` followed by
`paperflow migrate readable-paper-paths --apply`. Built-in and custom Template
Sets are managed with `paperflow templates list|copy|use|validate|preview`.
Topic, Method, and Dataset entities are separate graph types; generated labels
are slug-normalized within each type. Legacy duplicates can be inspected and
merged with `paperflow migrate entities` and `paperflow migrate entities --apply`.
The old ID-only Markdown files are compatibility redirect entries, not duplicate
paper notes; `paperflow migrate redirect-labels --apply` decorates them with the
target title and a clear link, while preserving user-authored redirect content
for manual review.
Templates receive a versioned Paper View Model and run inside a Jinja sandbox.
See [docs/paper-workspace-artifacts.md](docs/paper-workspace-artifacts.md).

Every new paper import idempotently creates its independent User Note. Form
Flow text is written directly to that artifact rather than injected through a
localized Markdown heading. `paperflow review create` likewise returns the
existing Review without changing its bytes or `review_id`. Reanalysis,
refresh, and rendering rebuild system projections but do not recreate User
Notes, Reviews, Annotations, or `user_*` fields.

Three Obsidian-native automation tracks can independently synchronize enabled
Feed subscriptions, run opt-in safety-gated publishing on a data-source host,
and discover/SHA256-stage stable PaperFlow releases. Applying an update remains
confirmation-gated and includes Workspace backup, runtime rollback, migration,
and plugin resource finalization. See
[docs/automation.md](docs/automation.md).

The tested capability, portability, packaging, and reproduction status is
recorded in [docs/verification-matrix.md](docs/verification-matrix.md).

## Core commands

```text
paperflow init
paperflow doctor
paperflow status
paperflow config ...
paperflow ai ...
paperflow paths ...
paperflow migrate ...
paperflow integration ...
paperflow annotation ...
paperflow review ...
paperflow community ...
paperflow paper ...
paperflow discover
paperflow daily
paperflow inbox
paperflow source ...
paperflow publish ...
paperflow workspace ...
paperflow update ...
```

The supported paper surface is `paperflow paper add|analyze|refresh|render|inspect`;
each command accepts `--vault`, including when the current directory is outside
the Vault. Legacy top-level `add`, `analyze`, `refresh`, and `render` names remain
hidden compatibility aliases and call the same application service.

## Safe migration

Before migrating an existing schema-2 Vault to PaperFlow 1.5:

```powershell
paperflow migrate workspace-v3 --dry-run
paperflow migrate workspace-v3 --apply
paperflow migrate verify-workspace-v3
paperflow migrate rollback-workspace-v3 --dry-run
paperflow migrate history
```

Workspace v3 copies PDFs into immutable vN paths, re-renders existing notes
through the central compose/render path, and verifies PDF hashes plus note
links while preserving `user_*`, user tags and bounded user notes. Its explicit
rollback is dry-run by default, restores only checksummed formal-backup files,
and does not delete later user-created paths. Legacy files are preserved.

The same `workspace-v3 --apply` command is deliberately re-runnable on schema
3. It repairs a partial 1.5 migration by atomically updating rebuildable
Derived PDF path fields before re-rendering; Raw, AI, User and visual PNG paths
are not changed. A failed final verification reports
`status=verification-failed` and exits non-zero while retaining the formal
backup.

## Public Feed safety

`paperflow publish build` only creates a local, deterministic Feed.
`paperflow publish scan` blocks user fields, user-note markers, local paths,
credentials, logs, SQLite files, and PDFs. PDF policy is link-only by default.
Build and Git push are intentionally separate.

Feed v2 keeps v1 Raw/AI paths and adds optional Community records. Community
publishing is disabled by default. Quotes are capped at 500 characters; active
content, images and PDFs are rejected. Subscribers recompute the publisher's
canonical `content_sha256` and reject altered revisions before cache writes.
`community publish submit-pr` remains a local dry-run until separately approved.

PaperFlow source code is available under the MIT License. Each public Feed
declares its own data licence; this workspace publishes Feed data under
CC BY 4.0 and retains source-paper attribution and licence metadata.

## Documentation

Start with the ordered [documentation map](docs/README.md). The main current
documents are:

1. [Getting started](docs/getting-started.md)
2. [用户与维护者指南](docs/维护者与用户指南.md)
3. [Zotero 9+ integration](integrations/zotero-paperflow/README.md) or
   [Obsidian integration](docs/obsidian-integration.md)
4. [Troubleshooting](docs/troubleshooting.md)
5. [Verification matrix](docs/verification-matrix.md)

Old-version guides and completed design audits are kept under
[`docs/archive`](docs/archive/README.md) for historical reference only.
