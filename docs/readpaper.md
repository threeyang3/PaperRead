# 在本机阅读 ReadPaper 档案

ReadPaper 是新公开分析的统一存放位置。它用 `paper_uid` 关联目录、原文、中文精读和历次讨论。PaperFlow 在本机读取这个目录，并将选定论文与 Obsidian 和 Zotero 关联。初次使用时，将档案检出到 Vault 之外的目录。[公共论文档案](https://github.com/threeyang3/ReadPaper)

```sh
git clone https://github.com/threeyang3/ReadPaper.git ReadPaper
```

PaperFlow 支持四种论文编号，包括 `arxiv:`、`doi:`、`url:` 和 `local:`。手稿可以只有题名。在 Zotero 建立书目条目后，PaperFlow 首次使用它时会自动编号。已绑定的编号可在条目「其他（Extra）」的 `PaperFlow UID` 行查看。归档时将完整值填入 ReadPaper 的 `metadata.json` 的 `id`；Obsidian 论文笔记属性和精读、讨论索引都用同一个 `paper_uid`。后来补齐 DOI 或上传新版 PDF 时继续沿用原编号。

## 自动同步到 Obsidian 和 Zotero

在 Obsidian 的 **PaperFlow 控制中心 → 分析已有论文 → ReadPaper 仓库与其他分析后端** 填入本机 ReadPaper 仓库目录，选择网页分析来源（默认 ChatGPT），点一次 **开启归档 PDF 和解读自动同步**。使用已跟踪上游分支的 Git checkout，让本 Vault 的 Core 保持运行。Zotero 使用连到同一 Core 的 PaperFlow 插件。使用下述 1.8 功能时，请安装同一构建的 Core 和两个插件。

- **从 ChatGPT 开始**。将讨论保存进 ReadPaper 对应论文的精读或讨论文件，再提交到仓库。也可以将 GPT Pro 的结构化回复直接导入 Vault。普通网页的私人对话需要先完成其中一种交接。
- **在 Obsidian 看**。Core 约每五分钟尝试快进本机 checkout，刷新 Dashboard 中的 ReadPaper 目录。有可验证 PDF 的论文自动加入 Paper Hub，已有精读、历史讨论与配图随档案更新。打开论文主页中的 **AI 分析** 可查看已经公开保存的 MCP 分析与讨论。
- **在 Zotero 看**。打开 **PaperFlow** 集合，展开论文看 PDF 和分析 Markdown。插件运行时约每分钟检查这些归档论文，包括刚导入 Vault 的追问。内容变化时新增一版 Markdown，旧附件上的个人编辑保留。关闭 Zotero 期间，Core 仍可更新 Vault，下次打开 Zotero 会补齐。
- **查看和暂停**。同一面板可查看上次检查、同步数量与错误，或暂停。断网时沿用本机已有档案，下次再试。checkout 有未提交内容时，只读取本机版本。版本或 PDF 哈希冲突会列在状态中供处理。

本机结构化分析使用开启时所选来源的 `notes/paperflow/<provider>.json`，并保留更新的本机分析。仓库中的普通 Markdown 精读和历史讨论以原样快照供阅读。通过 GPT Pro 协议导入的结构化追问还会进入对应分析章节。该同步负责从仓库读取。要从 Zotero 自动发布追问，可为这个 Vault 开启下面的发布设置。

控制中心使用精简回执，避免论文较多时截断同步结果。也可以在命令行
运行 `paperflow readpaper auto-sync status --vault "<Vault>" --summary` 查看总数和首个问题。
某篇论文更新失败时，计数仍包含它上次成功同步的版本。去掉 `--summary` 可查看每篇的
哈希和完整错误列表。`readpaper retry-writebacks` 也支持 `--summary`，仍会实际重试写回。
旧版命令行明确拒绝 `--summary` 时，控制中心会自动去掉这个参数重试一次。

Zotero 插件在自动关联新条目前会确认 Core 能检查重复绑定。如果提示升级，
请更新并重启当前 Vault 的 Core 后再重试。已有的正确关联可以继续使用。

### 检查与恢复单篇论文

在控制中心打开 **ReadPaper 仓库与其他分析后端**，先点 **检查本机文库与发布状态**。若有本机 PDF 但同步停滞，填入完整的 `paper_uid`，再点 **核验并恢复本篇同步**。这一步会重新导入可验证的本机资料并更新同步记录，不联网下载 PDF。原文缺失时可使用 **从档案加入这篇论文**。

在 Zotero 的 **设置 → PaperFlow → 归档与追问核验** 选 **只读核对这一篇**，检查当前附件、文库映射和分类。已有精读但缺少 AI 分析页时，先用 `research-archive` 预览，再决定是否重建。研究档案标出历史分析的出处，资料不全时保留原稿入口，不会自动调用模型或生成评分。[1.8 操作与回退指南](stability-1.8.md)

### 可选的服务器同步

配置[服务器后台任务](../cloud-worker/README.md)后，Core 定期通过本机 SSH 查询云端清单，只有公开提交变化时才更新工作副本。工作副本有未提交改动、清单过期或网络不可用时会停止本轮同步，保留已有资料。Dashboard 下的 **PaperFlow Discovery** 会显示新版和相关论文，供自行选择。修改此页后，Core 会保留你的修改并停止覆盖，需更新时先另存并移走该文件。

同步进度中的已处理数包括只更新索引和笔记的论文。请以实际 PDF 数和 Zotero 附件为准。已完成的项目不会在每次轮询时重新扫描，本地手工移动文件后请检查关联。

### 仅保留链接的论文

启用 ReadPaper 自动同步后，Core 会复用本机同一 UID、版本和哈希的 PDF。Vault 允许下载时，遇到 `link-only` 且含官方 arXiv PDF 链接的条目，Core 按论文编号和版本从 arXiv 下载原文。每轮最多新下载一篇，优先处理带 MCP 记录的论文，后续轮次继续补齐旧条目。公开仓库保持 `link-only`。本机目录会另列 **本机 PDF**，Zotero 插件从本机 Core 读取验证通过的文件。

下载遵守 Vault 的单文件限制，上限为 100 MiB。Core 不跟随跳转，会检查 PDF 结构、版本和可用的来源哈希。若来源未提供哈希，首次下载成功后固定本机校验值。关闭 Vault 的 `downloads.enabled` 可以停止获取新文件。非 arXiv 的外部链接不会触发自动下载。同一来源连续失败两次后暂停自动下载，核对来源后可用下方的 `add-paper` 单独重试。自动同步状态中的 `pending_pdfs` 列出待下载编号，`errors` 列出需要处理的条目。

### MCP 保存的分析与讨论

MCP 新建、修订或追加并成功发布后，Core 在下一轮拉取时按记录编号更新 AI 分析页中的 **ReadPaper · MCP 分析与讨论**。同一编号只显示当前版，独立讨论另列。可在 ReadPaper 的版本历史中查阅旧内容。PDF 仍在排队或来源不可用时，已发布的 MCP 笔记也能先到本机。已验证原文的条目还会向 Zotero 提供含分析和讨论正文的 Markdown。

通过 MCP 修改自动同步区内的文字。个人补充可写在区块外或 **我的笔记** 中。若直接编辑同步区，Core 会保留本机改动并报告冲突。本机结构化分析的状态与评分独立保存，MCP 记录不会触发新的 AI 分析或反向发布私人内容。

## 自动发布 Zotero GPT Pro 追问到阅览室

**已绑定服务器的论文库**沿用已有自动发布开关。启用后，新产生的获准公开问答由服务器发布到公开 ReadPaper，不需要给客户端添加 GitHub 写入凭据。已公开论文才可进入发布队列，未绑定前、授权前和暂停期间的未发布追问保留在本机供复核。断线后根据任务编号和摘要查询回执，避免重复发布。暂停不能撤回已被服务器接收的任务。若要讨论私密内容，请提前暂停自动发布。MCP 公开保存仍按原有预览和确认流程运行。

云端发布失败时先查 `paperflow readpaper publication status --vault "<Vault>"`。只有 `retryable` 列出的任务才支持确认后按原编号重试。MCP 保存的记录使用另一个查询入口 `publication_status`。[区分两类发布失败并核对回执](stability-1.8.md#公开发布失败时)

以下历史补发和本机推送说明适用于**未绑定服务器的本机模式**。

从 1.7.5 开始，首次开启或恢复自动发布时，Core 会在后台核对这个 Vault 中各篇论文、各 PDF 版本的 GPT Pro 历史问答，并读取目标仓库最新的 `main`。精读、讨论日志及对应索引都已收录的问答会按编号跳过，缺少的问答会自动补齐。Core 重启后也会重新核对。

Zotero 的 GPT Pro 归档新回复时，Core 会将这一轮的问题、回答、模型、日期和 PDF 版本信息排入发布队列。Core 运行时约每 20 秒处理队列。首次遇到论文时会按 UID 建立带来源链接的条目，之后沿用原条目，更新精读、讨论日志和索引。公开阅览室刷新即可看到。论文 PDF、高光和独立的个人笔记留在 Vault。

```sh
paperflow readpaper publication enable --vault "<Vault>" --repository "<ReadPaper checkout>"
paperflow readpaper publication status --vault "<Vault>"
paperflow readpaper publication pause --vault "<Vault>"
paperflow readpaper publication resume --vault "<Vault>"
```

目标仓库取自所选 checkout 的 `origin`，需要当前 Git 身份具备推送到 `main` 的权限。断网或推送冲突时，Core 会自动重试。暂停会保留待发任务。恢复时沿用已选仓库，并补发暂停期间归档的问答。`status` 中的 `history` 显示最近核对的提交、已齐全和待补的数量，`pending` 显示当前队列长度。先前版本按“仅发布新回复”开启的库，在下一次开启或恢复时纳入历史问答。

历史核对时，已验证的本地问答可重建同一编号的损坏队列条目。无法核对的条目
留在队列中供排查，其他有效条目可继续处理。生成的归档提交遵循目标仓库的常规 CI 规则。

## 按论文查找分析

根目录的 `catalog.json` 列出论文，`analysis-index.json`（`schema_version: 1`）列出分析资料。同一篇论文可以有多条记录。先按 `paper_uid` 查找，再按 `kind` 选择资料。`path` 是源文件在仓库中的相对路径，`sha256` 校验该文件。来源和内容字段包括 `provider`、`model`、`analyzed_at`、`source_version`、`pdf_sha256` 和 `sections`。

精读和讨论保留原 Markdown。历史 Feed 记录保留当时的分析与已记录的来源信息。网页 AI 回传还记录所分析 PDF 的哈希和版本。索引只收录来源能证明的模型、时间和全文证据。

现有 Feed 客户端仍可订阅 **ArXiv-data** 的历史数据。读取 ReadPaper 使用下文的 `readpaper` 命令。旧 Feed 发布器会按 Feed 格式替换整个 `papers/`。为保留档案中的精读笔记和获准分发的 PDF，请为旧发布器指定独立的 Feed 检出目录。[旧订阅的读取方式](subscribing-to-feeds.md)

## 打开已有精读和讨论

在 Obsidian 控制中心打开 **ReadPaper 仓库与其他分析后端**，选择本机 checkout 并打开目录。也可以运行下面的命令。

```text
paperflow readpaper sync --repository "<ReadPaper checkout>" --vault "<Vault>"
```

新目录位于 Vault 配置的 Dashboard 文件夹，文件名为 `ReadPaper.md`。每篇有精读、讨论和原文入口。有归档 PDF 时，PaperFlow 核验文件头与目录中的 SHA-256，再提供本地 PDF 链接。已有相同 UID 的本机论文会出现 Paper Hub 链接。有些条目仅保存来源链接或摘要阅读记录，目录按档案声明单独展示 PDF 状态和解读范围。

Git 更新 checkout 后重新同步即可刷新目录。在另一台电脑重新选择该机的 checkout 可以重建本地链接。若编辑过生成的目录，先将个人版本另存，PaperFlow 会保留已有编辑。

## 将归档 PDF 加入阅读库

例如档案中的 Active 6D Pose Estimation 收录了可校验的 arXiv v2 原文。选择它的 UID 并点击 **从档案加入这篇论文**，或运行下面的命令。

```text
paperflow readpaper add-paper arxiv:2503.03726 --repository "<ReadPaper checkout>" --vault "<Vault>"
```

PaperFlow 使用已有 PDF 建立本机论文和 Paper Hub，保留来源的版本与哈希。重复选取同一版本可复用现有论文。Zotero 可通过 PaperFlow 的 Core 导入命令打开该 UID，继续阅读和标注。`link-only` 条目有官方 arXiv PDF 链接时，也能用同一命令立即下载到本机。没有可验证来源时，仍可从目录查阅笔记。

## 消费网页分析

本地 Edge 网页由 Zotero 的 GPT Pro 调用。日常在 Obsidian 点 **导入已复制的 GPT Pro 回复** 或选择 JSON 文件，论文和来源自动识别。归档和共享结果时，目标论文目录下的 `notes/paperflow/<provider>.json` 存放标准回传。阅读端选择同一论文和提供方，点 **导入本篇仓库分析**。PaperFlow 会校验协议、UID、版本、PDF 哈希和模型，再更新本机的当前分析。Zotero 可从同一条目的 PaperFlow 菜单附加当前 AI Markdown。旧档案里的精读和讨论可继续阅读，无须转换。[生产者提示词、三种网页来源与结果协议](web-analysis-exchange.md)

本机同步过目录或加入过归档论文后，以后导入网页首轮分析时也会自动匹配该档案中的同版本 PDF 和精读。加入归档论文时，PaperFlow 同时复制该论文已收录的 Markdown 精读、历史讨论及配图，并离线提取 PDF 原图。已有论文可再次使用 **从档案加入这篇论文** 补齐这些阅读材料。在 Paper Hub 的 **精读与讨论** 打开资料。后续问答可通过同一个 GPT Pro 回复导入按钮补到当前分析；要同时更新本机 ReadPaper 精读和讨论日志，使用单独的回写按钮。[追问导入与本机回写](web-analysis-exchange.md#图文精读和后续追问)
