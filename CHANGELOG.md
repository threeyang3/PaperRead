# Changelog

## 1.8.0 - 2026-12-26

- Core reports its build, capabilities, queue schema and worker status. The new local health check distinguishes catalog progress, archived PDFs, missing reading material and publication issues.
- ReadPaper can recheck a single paper without downloading it. A separate preview and repair command rebuilds local reading pages from verified snapshots, preserves user notes and backs up changed files. Historical analyses retain their provenance and receive no new scores.
- Zotero tracks archive revisions, checks existing mappings and attachment hashes, and offers a read-only audit of the selected paper. Its preferences show sync and GPT Pro capture status.
- The publication queue migrates to schema v2. Cloud-bound replies stay on the cloud publisher. Terminal failures require an explicit retry of the original authorized reply after review.
- The optional cloud worker and MCP publisher coordinate repository writes, reconcile uncertain Git responses and check publication receipts.
- Gemini can return analysis snippets with paper searches and excerpts with record listings. Separate previews cover new records, edits and restores. After explicit approval, a `pending` receipt means the record is saved and queued. Check `publication_status` for `published`, a commit and a link. The main endpoint retains its existing tool contract.
- The [desktop installer](https://github.com/threeyang3/PaperRead/releases/download/v1.8.0/PaperFlow-Offline-Installer-1.8.0.zip) and [optional server bundle](https://github.com/threeyang3/PaperRead/releases/download/v1.8.0/PaperFlow-Server-1.8.0.zip) ship separately. Verify downloads with [SHA256SUMS](https://github.com/threeyang3/PaperRead/releases/download/v1.8.0/SHA256SUMS).

## 1.7.6 - 2026-12-07

- On macOS, the Zotero GPT Pro PDF sidebar can start a dedicated ChatGPT conversation per paper and return to it when the reader switches back. PaperFlow checks the PDF, service and target conversation before sending. Completed replies are archived under the matching paper.
- The Mac installer prepares the Edge reader extension and registers its native messaging host. Load the installed extension once in Edge and enable ChatGPT paper mode in Zotero. GPT Pro and its connector continue to handle questions and replies.
- The Mac compatibility helper now uses the extension connection. Background tab routing no longer needs Apple Events automation permission. The release includes a separate Edge extension ZIP.

## 1.7.5 - 2026-12-06

- Enabling or resuming ReadPaper publication compares archived GPT Pro replies in the selected vault with the target repository’s latest `main`. Core fills gaps in the reading notes, discussion log and analysis index, including replies saved while publication was paused.
- A Core restart checks the remote again after historical publication has been enabled. Existing turn IDs are skipped, and a failed comparison retries automatically. Publication status remains readable during a background check.
- For vaults set up with the earlier new-replies-only policy, enable or resume publication once to include historical replies.

## 1.7.4 - 2026-12-06

- On macOS, the desktop installer starts a background supervisor for the selected vault. An upgrade can adopt an active Core. If Core exits unexpectedly, the supervisor starts the configured runtime and the open Zotero reader can archive replies already saved by GPT Pro.
- Recovered replies keep their original paper section and discussion entry. Vaults with ReadPaper publication enabled continue synchronizing each follow-up once. Stopping Core explicitly also stops supervision.
- On POSIX systems, a background Core starts in its own session so cleanup of the launcher's process group leaves it running.

## 1.7.3 - 2026-12-06

- Publish new Zotero GPT Pro follow-ups to ReadPaper after enabling publication once per Vault. Core creates or updates the paper by UID, writes the reading notes, discussion log and both indexes, and pushes to `main`. Network failures and concurrent updates are retried from the local queue.
- Public entries retain the paper source link and PDF version. The personal PDF, annotations and user notes stay in the Vault.

- Recover GPT Pro sidebar replies that finish after a later question or a Zotero restart. Keep each reply in its original discussion topic.
- Verify the local PDF when an older paper record lacks a checksum. Preserve the recorded version and route conflicting Zotero attachments to manual review.

- Update the release tooling dependency `filelock` to 4.3.3 in the Python 3.11, 3.12 and 3.13 lock files.

## 1.7.2 - 2026-12-05

- Archive new GPT Pro Reader web replies under the matching PDF in the Papers analysis and discussion log.
- Sync Zotero Connector saves and later PDF attachments across the personal library, including unfiled papers, to the local vault. Prepare a GPT Pro prompt for the selected paper inside Zotero and save the copied result from the same analysis panel.
- Create the Obsidian paper homepage as soon as Zotero imports the bibliography into a Vault. Add the local PDF link after upload verification and link the homepage to the paper’s annotation index.
- Add a macOS background verification launcher that keeps the Zotero Reader available while deferring its update elevation window for that launch.

## 1.7.1 - 2026-12-05

- Count active Zotero Reader annotations alongside Obsidian annotations in the paper index and in `paper inspect`. Rebuilding the index also refreshes papers with only Zotero annotations.
- Show the first-use Zotero plugin switch in the desktop installer’s completion message.

## 1.7.0 - 2026-12-04

- Preserve paper IDs across Zotero edits and ReadPaper imports. Zotero assigns a
  local UUID to manuscripts without an external identifier on first use.
- Provision private, checksum-verified Python and Git from the desktop launcher.
- Add a desktop installer that sets up Core, the Obsidian and Zotero plugins,
  and automatic ReadPaper archive sync for a selected Vault.
- Let either desktop client start the Vault's local Core. Zotero checks the
  active instance and uses its current session without asking for a token.

## 1.6.0 - 2026-12-03

- Automatically refresh the ReadPaper catalog and archived PDFs in a Vault.
  A paired Zotero client picks up new papers and versioned reading attachments.
- Import GPT Pro follow-ups into the matching analysis section and discussion
  log. Preserve earlier analyses and personal annotations across updates.


- Bundle the default arXiv query profile for new workspaces. Daily jobs respect
  the configured discovery switch and share one pipeline lock with Form Flow intake.
- Wait for a new ChatGPT Web response after each send. Record the provider as
  ready only after the response passes text and schema validation.
- Store the selected ChatGPT Web model label in versioned AI analysis records
  for both Vault-backed and standalone Zotero Core workflows.

- Link new Zotero imports to Vault-backed analyses and versioned PDFs. Preserve
  URL-based PaperFlow identities when importing back into Zotero so repeat
  imports reuse the same item, PDF and AI Markdown.
- Keep the requested AI profile and actual model in Core analysis and provenance.
  Expose the opt-in OpenAI-compatible backend in the Obsidian Control Center.
- Prepare the official Form Flow integration using its configured script folder
  and create the request folder during first use.

- Add Windows tray controls and `paperflow source schedule` for Core-owned
  subscriptions. The Obsidian Control Center shares the settings, and the saved
  pause state and interval survive Core restarts.
- Stop Core safely from the Windows tray and keep Feed Git subprocesses hidden
  when Core runs without a console.

- Resolve the Windows-only exclusive socket option inside its platform branch
  so Linux type checking passes while missing Windows support fails closed.

- Match Windows Core process roots exactly, including Unicode and spaces,
  before treating a PID as this Vault's service. Preserve first-run automation
  defaults even if its Obsidian wizard closes during initialization.
- Add all nine JavaScript integration suites to cross-platform CI and reconcile
  setup/scheduling guides with Core ownership and explicit runtime prerequisites.

- Stage and validate first-run resources before publishing the Workspace
  marker; roll back incomplete generated files while preserving intervening
  user edits. Verify authenticated Core connections at the actual session URL.
- Use a read-only Windows process query and exclusive Core port binding;
  reject unauthenticated "already running" states instead of starting duplicates.
- Keep Form Flow merge conflicts separate from managed file hashes, including
  older conflict states, so repeated preparation cannot overwrite custom forms.

- Add an Obsidian first-run wizard with a bounded local Core runtime probe,
  read-only initialization preview, confirmed local setup, configuration backup,
  conflict rejection, Core startup, pairing-token copy and Form Flow preparation.
  Existing workspaces are not reinitialized; new workspaces start with automation off.
- Close inherited output handles when starting Core on Windows, so the
  Obsidian launch command returns while Core continues running in the background.

- Project private Zotero Reader mirrors into the Obsidian annotation index;
  update on modification/deletion while preserving personal annotations and
  text outside the generated section. Escape Reader content before display.
- Keep CLI JSON stdout clean by using the supported PyMuPDF import; reveal
  reading panes explicitly, reuse existing panes, and bound PDF++ loading waits.

- Add personal-repository Community publication previews and explicitly
  confirmed owner-authenticated draft PR submission through GitHub REST;
  preserve immutable revisions, freeze approved bytes, resume identical
  branches, and reject stale digests, missing permissions or creator mismatch.
- Scan nested Community extensions, tags and anchor context for private
  properties, local paths, secrets and active content before publication.

- Add authenticated manual job retry and native Zotero settings job actions;
  retain failure history, normalize legacy arXiv identities and resolve retry
  inputs from current configuration rather than old machine paths or models.
- Render complete AI section content in Zotero Markdown, including research
  problem, contributions, method, experiment design, results, limitations and
  reproduction conditions; retain deterministic, non-overwriting projection.
- Preserve Feynman question identities and answers across reordering or empty
  analysis refreshes; allow adding an independent personal question with
  `zotero feynman ask` even when AI has supplied none.

- Add opt-in Core scheduling for daily discovery, Inbox requests and source
  sync, with Beijing catch-up, durable restart deduplication and Obsidian
  ownership coordination. Add current-user Windows windowless login startup
  with native task supervision and abnormal-exit retry.
- Probe Core ownership through bounded Node loopback HTTP instead of renderer
  fetch, avoiding Obsidian CORS rejection; verify the real desktop handshake.

- Launch Windows Core with CREATE_NO_WINDOW without the conflicting
  DETACHED_PROCESS flag, preventing the Python venv redirector from opening
  a persistent console. A real Windows subprocess check verifies no console.
- Separate active, Beijing-today failed, historical failed and undated failed
  Zotero jobs; include readable timestamps and paper identity in diagnostics.
- Require authenticated job access for the Control Center connection badge,
  add analysis/attachment recovery guidance and a native settings shortcut,
  and ignore refresh results after its window is closed.
- Fix Zotero settings handlers to use the native `getScope()` API; exercise
  every inline button handler to detect invalid sandbox API calls.
- Add a native Zotero settings pane and a Tools menu usable in an empty
  library; validate pairing through protected endpoints and avoid reporting
  a successful connection on public health alone.
- Correct Zotero preference writes to the global plugin namespace, preserve
  legacy settings on read, and clear endpoint-bound credentials when changing
  the Core URL.
- Read automation status from the current plugin runtime file, with legacy
  fallback and diagnostics, and support an explicit `status --vault`.
- Discover custom Zotero installations available on PATH.
- Detect standard Windows Obsidian installations outside PATH and prefer the
  console launcher for CLI health checks.
- Accept exact versioned PDF wikilinks with or without the `.pdf` extension,
  including page anchors and aliases, during Workspace v3 verification.
  Links to another version or a similarly prefixed filename remain invalid.

- Unified the supported paper CLI under `paperflow paper` with explicit
  `--vault` support and added a structured `paper inspect` status report.
- Fixed the normal import crash when no unmatched topic exists, ensured
  explicit topic hints are always evaluated, and preserved business manual-
  review state across rendering.
- Made Review creation idempotent and moved Form Flow notes into independent
  User Note artifacts before deduplication or AI execution. Request IDs make
  retries idempotent while new requests append without replacing existing
  prose; reanalysis, refresh, render, and duplicate import are covered against
  User Note/Review/Annotation loss.
- Added a deterministic offline Golden Workflow CI gate, retryable AI-failure
  checkpoints, local PDF/text reuse, a shared `PaperApplicationService`, and a
  default Taxonomy installed into fresh Workspaces.
- Preserved explicit Form Flow priority, favorite, reading-queue state, tags,
  topic hint, and later user-sidecar edits across AI failure and `paper analyze`
  retry without re-downloading or re-extracting the paper.
- Routed Form Flow imports through the same lightweight application service as
  the CLI, added shared request/result contracts, and refreshed duplicate user
  state immediately in the sidecar, Paper Hub, and compatibility JSON without
  repeating PDF, extraction, or AI work.

## 1.5.1 - 2026-08-02

- Closed SQLite connections explicitly in Doctor, acceptance and migration
  integrity checks, eliminating the remaining test-suite ResourceWarnings.
- Updated pinned GitHub Actions to their Node 24-compatible stable releases
  while retaining immutable full-commit references.

- Post-audit security hardening centralizes NFKC storage-component encoding,
  normalization-collision detection and resolved-root/symlink containment for
  Feed, Community and standalone subscription writes; dry-run validates the
  same boundary before any filesystem change.
- Removed the recursive same-name Offline Installer wrapper and added a real
  Windows install/`--version`/`--help`/uninstall smoke in a space-and-CJK path.
- Corrected Vault Core Community outbox layout, introduced honest
  `cancellation-requested`/`completed-after-cancel-request` states and
  cooperative cancellation boundaries, strengthened credential redaction and
  bounded binary/text automation logs.
- Enforced exact PDF-version fallback and duplicate-index rejection; Core PDF
  serving and upload validation now stream and hash without `read_bytes()` on
  PDF payloads.
- Added hashed transitive locks for Python 3.11-3.13 and a reusable
  cross-platform CI/Release gate. Tag releases are draft-first, environment
  protected, main-ancestry/version checked, and asset/SHA verified. This change
  does not create a tag or Release.

- 加固 Public Feed：只枚举 canonical Raw，使用公开正向白名单模型，隔离未知
  legacy 字段，先在干净 staging 中完成 schema/SHA/身份/隐私验证，并在同步时
  清理已停用或删除的管理文件而保留 Git 与用户文件。
- 新增统一版本化 PDF resolver；ChatGPT Web、PDF index 与关键哈希路径不再
  递归猜测文件名，并对路径、版本、PDF header、大小和 SHA-256 做一致校验。
- Core job 增加持久化状态、幂等、恢复、取消和诚实停止语义；Obsidian
  Automation 增加子进程超时、用户取消、卸载清理、Windows 进程树终止及脱敏
  完整日志。
- Windows 发布物更名为 `PaperFlow-Offline-Installer`，安装脚本检查 pipx/uv/pip
  并验证 console script；CI 增加干净环境安装、Ruff、Mypy、覆盖率、依赖审计和
  locked/latest-compatible 双轨。
- 新增 Workspace-aware Clock，时间戳接受任意带 offset/Z 的 RFC3339；Feed、
  每日简报与 Obsidian 调度使用 Workspace 时区。PDF 下载改为流式写入，视觉
  提取增加内容身份缓存和失败保留，Zotero item status 改用可重建派生索引。
- 重组项目文档：新增唯一的有序导航入口，将 1.4 文档、阶段性实现快照和已完成
  审计移入 `docs/archive`；合并重复的安全、Feed、模板集、社区发布和故障排查
  页面，并把当前 Zotero/Obsidian 双前端边界收敛到唯一主指南。
- 在隔离 Zotero 9.0.6 Profile 中以 π0.5（`arxiv:2504.16054`）完成
  Collection、条目、PDF/SHA-256、mapping、分析、Zotero AI Markdown、Obsidian
  主投影和 Reader 标注镜像的真实端到端验收；主 Profile 未用于写入测试。
- Core 连接改为一次性 session token 引导的本机设备配对；配对密钥仅保存在
  Zotero 本机偏好和 Core 的哈希状态中，Core 重启后可自动换取新 session，
  无需反复复制 token。
- 修复 Zotero 9 的异步条目枚举、Collection 事务要求、Annotation 直接属性读取、
  bootstrap 重载残留旧 API 构造器，以及导入/分析/AI Markdown 的作业衔接。
- 新增“同步选中论文标注”恢复入口，可从论文、PDF 或标注发现 Reader 标注并
  重新镜像；镜像只写 SYSTEM_MANAGED JSON，不生成新的旧式 Obsidian
  Annotation Note。
- Zotero 控制中心改为高频标签布局，增加从 Core 导入论文/PDF、自动/手动附加
  AI Markdown、订阅 Inbox 和更清晰的失败提示。
- 将 Zotero 的“导入并分析选中论文”补成完整主链：插件仅通过公开对象 API
  发送元数据和分块 PDF，loopback Core 校验偏移、PDF 魔数和 SHA-256 后才写入
  standalone canonical data；不读取 `zotero.sqlite`，不覆盖不同哈希的既有 PDF。
- DOI 条目也可以使用 PaperFlow canonical 文件名和本地 PDF 进行分析，避免把
  仅有 arXiv ID 的路径假定为所有论文的唯一布局。
- Doctor 将未开启 PDF 上传许可的 ChatGPT Web 视为可选能力；启用许可后仍会
  严格检查 Edge/Playwright，并把登录、验证码和模型探测状态明确报告给用户。

## 1.5.0 - 2026-07-21

- Added template bundle v6: queryable metadata stays in YAML while generated
  body duplication, empty boilerplate sections, and excessive blank lines are
  removed without changing preserved user notes.
- AI analysis snapshots now project recommendation, scores, and provenance into
  properties and omit Hub-only recommendation/provenance blocks from the body.
- Preferred version-pinned original arXiv HTML PNG figures, with strict host,
  content-type, size, and image validation plus caption-backed PDF crop fallback.
- Made private Annotation/Review selection project into the public Community
  contract, excluding local PDF paths and coordinates; normalized before hashing.
- Rendered verified Community subscriptions into visible read-only per-paper notes,
  and added regression coverage proving Markdown edits cannot alter Feed AI data.
- Unified AnnotationStore, the visible per-paper index, and the reading
  workspace on the configured Annotation root without a hard-coded year.
  Index rebuilds atomically refresh the visible note, preserve user content,
  and import user-authored legacy year-scaffold content without deleting the
  legacy file.
- Normalized HTML-escaped PDF++ links (`&amp;`) before parsing selection and
  color, and added the central `annotation ensure-index` command.
- Bumped the Automation integration resource contract to 10 for the updated
  reading-workspace/index handshake.
- Added the formal `paths-0002-readable-redirect-labels` migration: legacy
  ID-only paper paths now show the target title and an explicit open-note link;
  user-authored redirect text is held for manual review.
- Added entity navigation documentation clarifying the intentional separation
  of Topic, Method, and Dataset projections (including the two Diffusion Policy
  views) and their same-layer duplicate normalization.
- Added a loopback-only, GET-only Zotero Local API adapter plus reproducible
  migration plan/apply-result/verify/rollback commands. Plans include PDF
  source hashes and Collection membership but never write Zotero objects.
- Added standalone Core Data Root planning/initialization, while preserving the
  existing Vault `.paperflow` layout, and added guarded Zotero Item Tree columns,
  Item Pane status projection, and configurable Notifier debounce adapters (10 seconds by default).
- Added a Core-side Zotero Connector event state machine that waits for a regular
  item, stable PDF, configured Collection, and resolved identity before queuing
  analysis; repeated PDF hash/profile pairs become complete without re-analysis.
- Added an authenticated Zotero Core client with explicit loopback session pairing,
  public-API event publishing, manual analysis enqueue, subscription preview, and
  community publish preview menus; bearer tokens remain in Zotero local preferences.
- Added a SYSTEM_MANAGED Zotero annotation mirror for highlights, underlines, image
  annotations, comments, colors, tags, pages, positions, and deletion state; old
  Obsidian private annotations remain untouched.
- Added a guarded Core worker that consumes the full Workspace analysis/render pipeline
  under the existing lock and a standalone deterministic Mock AI Raw/Markdown path;
  unsupported external providers fail explicitly. Windows stop now removes stale
  session/token files after verified exit.
- Persisted Core analysis, render, and subscription jobs under `state/jobs`, added
  authenticated job/list endpoints, and made Zotero's status action show recent
  job states while recovering queued work after a Core restart.
- Completed standalone Core Provider dispatch for Claude, Codex, and ChatGPT Web with
  explicit configuration, staged inputs, UTF-8 validation, browser upload permission,
  and fail-closed handling for unavailable tools or required user takeover.
- Added standalone Feed/Community synchronization, `zotero sync-subscriptions`, and
  explicit `/community/publish` outbox generation; remote GitHub push remains opt-in
  and is never performed by the Core worker.
- Added reader-focused Zotero AI Markdown projections with compact frontmatter,
  explicit SYSTEM_MANAGED permission, content-hash conflict refusal, and a
  plugin-required attachment plan; Obsidian user outputs remain separate.
- Added reverse Topic/Method/Dataset indexes with explicit Chinese entity-type
  labels; `paperflow migrate entity-index` refreshes only the generated paper
  list section and preserves entity prose.
- Fixed manual imports and Feed subscription rendering to use the configured
  readable Paper Hub filename template instead of silently creating new
  ID-only Markdown files; updates keep the persisted note path. Generated
  Topic/Method pages now show same-label counterpart links when both views
  exist.
- Added a single `_version.py` application-version source and Workspace 3,
  Feed 2, Annotation 1, and Community 1 contracts.
- Made PDFs immutable and version-addressed, with SHA-256 indexes and explicit
  revision-preserving reanchor workflows.
- Added plugin-independent private Annotation and Review protocols with
  Markdown truth, rebuildable JSON, conflict refusal, selectors, and anchors.
- Added the official PDF++ integration with compatibility checks,
  non-overwriting configuration, `.new` candidates, native-link fallback, and
  direct-PDF-editing disabled by default.
- Added opt-in Community Contributions, privacy/copyright scanning, local
  outbox, dry-run GitHub PR planning, revisions/retractions, read-only
  subscription cache, separate notes, preferences, and ratings.
- Added Feed v2 capability negotiation and per-paper Community manifests while
  retaining v1 Raw/AI paths.
- Added the Obsidian reading workspace, five parallel feature entrances, and
  six corresponding Bases.
- Added Workspace v3 migration; old PDFs are copied to vN paths and never
  deleted.
- Made Workspace v3 re-render existing paper notes through the central
  compose/render path, preserve user fields/tags/notes, and verify migrated
  PDF links.
- Added a formal-backup-only Workspace v3 rollback that defaults to dry-run and
  never deletes paths absent from the backup.
- Recomputed Community contribution `content_sha256` during subscription
  ingestion and rejected tampered revisions before cache writes.
- Fixed Workspace v3 rendering when the rebuildable Derived layer still held a
  legacy `paper_pdf_path`; migration now atomically updates modeled Derived PDF
  source paths before composing notes while preserving visual PNG paths.
- Made `workspace-v3 --apply` safely repair an already-schema-3 partial
  migration using its existing formal backup, and return a non-zero CLI result
  with `status=verification-failed` whenever final verification is not clean.
- Bundled the reading-workspace implementation into the Automation plugin's
  `main.js`, removing its Electron-incompatible runtime dependency on
  `require("./reading-workspace")`.
- Fixed reading-workspace layout creation by anchoring the Review split to the
  PDF leaf, awaiting PDF reveal, and explicitly focusing the visible PDF leaf.
- Added a bilingual PDF annotation loop to the Automation plugin: command
  palette, ribbon, file-menu, reading-workspace and Control Center entries;
  optional feature-detected PDF++ selection capture; explicit manual fallback;
  and central CLI writes with automatic private-index refresh.
- Bumped the Automation integration resource contract to 9 so an existing
  1.5.0 installation safely stages the updated single-file plugin resources.
- Separated PDF++ four-integer selection coordinates from quoted text, retained
  versioned page/selection/color links, and kept Annotation schema v1 backward
  compatible without fabricating selectors from legacy free text.

## 1.4.0 - 2026-07-19

- Released the PaperFlow 1.4.0 implementation contract: Workspace schema 2,
  template v5, and `paper-analysis-v3`.
- Added strict UTF-8 quality gates, source/display title separation, immutable
  Raw captures, and repair-oriented Workspace health reporting.
- Added a consent-gated Playwright/Edge ChatGPT Web provider with dedicated
  external browser state, strongest-visible-model selection, staged PDF
  uploads, schema validation, and fail-closed user handoff.
- Unified every render path through Raw/AI/User/Derived composition so
  subscription refreshes retain existing figure embeds.
- Added adaptive visual selection, citation/semantic relationship separation,
  topic/method/dataset entity notes, and backlinks-friendly YAML projections.
- Separated plugin static settings from runtime state and added concurrent
  write/conflict refusal for Nutstore-compatible operation.
- Added formal Workspace v2 migration plus curated portable and template-Vault
  release artifacts.

- Added a unified Chinese guide for users and maintainers, covering setup,
  Obsidian-native operation, repository ownership, testing, packaging,
  publishing, upgrades, and recovery.
- Separated the MIT-licensed PaperRead application from the CC BY 4.0
  `ArXiv-data` public subscription Feed.
- Verified real Claude Code 2.1.206 analysis through Xiaomi `mimo-v2.5` on the
  π0, FAST, and π0.5 paper series.
- Made Claude structured output compatible with its JSON Schema parser while
  retaining full Draft 2020-12 validation after inference.
- Added adaptive caption-backed paper visuals with semantic coverage,
  deduplication, a configurable safety ceiling, grouped presentation, folded
  original captions, and direct links to the source PDF page.
- Tightened architecture classification and crop fallbacks after visual QA on
  Diffusion Policy, NIST IDB, TacForeSight, and RoboTTT PDFs.
- Added architecture-first Obsidian Cards views for the full paper library,
  tactile papers, and daily intake while retaining sortable table views; card
  metadata labels now follow the Chinese Obsidian locale.
- Made existing-paper AI analysis fully local-first: it reuses the stored
  metadata, extracted text, PDF, and visual manifest without querying arXiv or
  attempting to rewrite immutable Raw records.
- Rejected generic or bibliography-only GitHub and dataset links, and verified
  the official Octo and OpenVLA project, code, and dataset resources.
- Made public Feed text output LF-stable with generated `.gitattributes`, so
  checksums survive Windows `core.autocrlf` clones.
- Made CLI output tolerant of characters unsupported by legacy Windows console
  code pages without changing UTF-8 data on disk.
- Made migration verification distinguish local migrated Raw records from valid
  subscription-cache Raw records.
- Fixed generated paper-note boolean capability fields and avoided false
  Obsidian CLI Doctor failures on slower Windows application startup.

## 1.3.2 - 2026-07-18

- Added caption-backed PDF figure extraction with architecture-first semantic
  ranking, page-aware cropping, SHA256 manifests, and no fabricated diagrams.
- Added a bilingual visual guide to template bundle v3 while preserving
  original paper captions and the stable flat YAML schema.
- Added `paper visuals`, the backed-up `migrate visual-assets` workflow, and
  an Obsidian Control Center quick action for existing papers.
- Classified `layer_paths` correctly as Derived data so generated-paper
  refreshes never attempt to mutate immutable Raw records.

## 1.3.1 - 2026-07-18

- Added Chinese display labels for all 78 generated paper properties in
  Obsidian's native Properties panel when the application language is Chinese.
- Kept the stable English YAML keys unchanged for migrations, queries, Bases,
  public Feeds, and interoperability; focusing a property name reveals its
  underlying key.

## 1.3.0 - 2026-07-18

- Added Obsidian-native scheduled synchronization for all explicitly enabled
  Feed subscriptions.
- Added opt-in unattended Feed build/validate/privacy-scan/commit/push with a
  fixed origin and no-change suppression.
- Added real GitHub Release discovery, SHA256-verified staging, Workspace
  backup, runtime rollback, migration finalization, and confirmation-gated
  application of updates.
- Added a three-track automation orchestrator and complete source trust,
  disable, and removal controls to the bilingual Control Center.
- Fixed `update info` reporting a migration unconditionally and removed stale
  release-version pins from CI.

## 1.2.0 - 2026-07-18

- Redesigned the Obsidian Control Center around independent, user-oriented
  task entry points for collecting papers, analyzing imported papers, and
  configuring execution Agents; advanced publishing and maintenance tools are
  collapsed by default.
- Added a dedicated existing-paper analysis action and exposed Codex reasoning
  effort in both the CLI and Obsidian UI.
- Made the enforced Agent tool boundary visible: staged input only, Codex
  read-only sandbox, and Claude tools disabled.
- Added explicit Chinese/English UI tests and broader scheduler catch-up tests.
- PaperFlow Automation opens the Control Center automatically after Obsidian
  finishes loading the workspace, with an opt-out setting.
- Selected the MIT License for PaperFlow source code and CC BY 4.0 for this
  workspace's published Feed data.

## 1.1.0 - 2026-07-17

- Added the Obsidian-native PaperFlow Control Center for paper import,
  automation, AI profile configuration, diagnostics, migration previews,
  GitHub Feed subscriptions, synchronization, and controlled publishing.
- Added atomic non-interactive AI profile configuration for plugin clients.
- Added GitHub HTTPS URL validation, local Feed Git initialization/status,
  disabled Git hooks, and explicit confirmation for remote push.
- Excluded `.git` metadata from Feed checksums, privacy scans, diffs, and
  snapshots.
- Kept all external processes on a fixed command allowlist with `shell: false`;
  arbitrary shell commands are not supported.

## 1.0.0 - 2026-07-17

- separated the installable application from arbitrary per-user Workspaces;
- introduced independent Workspace, Raw, AI, User, Feed, template, and Form
  Flow version contracts;
- added reversible migrations, strict layered config, safe path templates,
  four-layer storage, AI provider profiles, Public Feed publishing/sync, and
  privacy scanning;
- productized Form Flow and Obsidian-only recurring automation;
- added wheel, sdist, Windows portable, checksums, CI workflows, installation
  scripts, examples, and first-user documentation;
- migrated the current Workspace without downloads, AI calls, or path moves.
