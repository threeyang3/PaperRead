# PaperFlow 1.8 稳定性指南

[PaperFlow 1.8.0](https://github.com/threeyang3/PaperRead/releases/tag/v1.8.0) 提供[桌面安装包](https://github.com/threeyang3/PaperRead/releases/download/v1.8.0/PaperFlow-Offline-Installer-1.8.0.zip)和[可选服务器包](https://github.com/threeyang3/PaperRead/releases/download/v1.8.0/PaperFlow-Server-1.8.0.zip)。下载后按 [SHA256SUMS](https://github.com/threeyang3/PaperRead/releases/download/v1.8.0/SHA256SUMS) [校验文件](getting-started.md#download-paperflow)。只使用桌面客户端或已有 MCP 服务时，选择桌面安装包即可。

命令中的 `<Vault>` 代表本机论文库根目录，`<UID>` 代表论文属性中的完整 `paper_uid`。

## 升级前后

1. 暂停新的公开写入，检查在途任务及其回执。备份整个 Vault（含隐藏的 `.paperflow`）、Zotero 数据目录、旧版安装文件和配置。备份留在受保护的位置。客户端暂停发布后，服务器仍可能完成已接收的任务。
2. 使用云端发布时，先按[服务器升级顺序](https://github.com/threeyang3/PaperRead/blob/v1.8.0/cloud-worker/README.md#18-升级顺序)备份并更新两个发布进程。它们使用同一把仓库锁。公开目录变化可触发 MCP 快照刷新，后台对账会检查修订、待发布文件和回执。无需向桌面端复制发布密钥。
3. 停止旧 Core，从同一构建更新 Core、Obsidian 和 Zotero 插件，重新连接原 Vault。Core 会停用旧发布队列并迁移到 v2。若出现迁移冲突，请保留两份状态和备份，避免手动合并或重启旧发布器。
4. 检查下方摘要。若 `core` 为 `offline`，检查本库的 Core 是否启动。若为 `upgrade-required`，核对 `expected_build` 和 `running_build`，并检查队列格式和功能是否兼容。恢复发布前确认原有授权范围，尤其留意本机模式的[历史补发](readpaper.md#自动发布-zotero-gpt-pro-追问到阅览室)。

## 先做只读检查

在 Obsidian 控制中心的 **ReadPaper 仓库与其他分析后端** 点击 **检查本机文库与发布状态**，或使用命令行。

```sh
paperflow readpaper health --vault "<Vault>" --summary
paperflow readpaper health --vault "<Vault>" --paper-uid "<UID>"
```

`processed` 统计云端已处理的目录项，`archived` 统计有本机归档记录的论文。用 `issues` 和 `first_issue` 查看异常，去掉 `--summary` 可逐篇查看。检查范围是同步记录、等待下载和暂停的论文。此命令核对本机文件、映射、Core 和发布队列，不直接读取 Zotero 数据库。详细输出可能包含本机路径和论文编号，分享前请脱敏。

在 Zotero 文库选中一篇论文，打开 **设置 → PaperFlow → 归档与追问核验**，点击 **只读核对这一篇**。也可输入完整 UID。插件会核对原文、分类、条目映射、当前 PDF 和 Markdown 附件。日常同步根据资料版本决定是否重新生成 Markdown，内容变化时保留旧版。遇到已编辑、缺失或重复的附件，先确认附件已下载，并对照原条目和个人修改。请勿通过删除条目或清空回执来触发重建。

## 恢复单篇同步

遇到 `paused` 或 `waiting`，先确认 ReadPaper 自动同步已开启，工作副本正确。云端绑定还要求本机工作副本干净且与已核验的提交一致。选 **核验并恢复本篇同步** 或运行以下命令。

```sh
paperflow readpaper recheck "<UID>" --vault "<Vault>"
```

此操作会从本机资料重新导入并核验 PDF，成功后更新同步记录并解除该篇的暂停。若缺少可用原文，检查来源和下载设置，再用[从档案加入这篇论文](readpaper.md#将归档-pdf-加入阅读库)请求下载。下一轮同步后再次检查状态。

## 补齐研究档案

若 `reading-page` 或 `figure-link` 报错，先预览本机已有资料。缺失的原稿或图片文件需要从原档案或备份恢复。

```sh
paperflow readpaper research-archive --vault "<Vault>" --paper-uid "<UID>"
```

确认 `changed` 和 `conflicts` 符合预期后，再写入本机。

```sh
paperflow readpaper research-archive --vault "<Vault>" --paper-uid "<UID>" --apply
```

省略 `--paper-uid "<UID>"` 可处理全库，建议先做全库预览。工具检查 PDF 哈希和快照，补充主页导航、可用配图和阅读页，保留有来源的历史分析或资料入口。它不会生成新的结构化分析、调用模型或公开资料。存在冲突的论文需单独复核，其他论文仍可处理。保存结果中的 `backup` 相对路径，完成后重复预览，检查是否仍有变化或冲突。

## 网页 AI 与公开记录

Gemini 可在检索论文时一并返回分析片段，或在查询本人归档时按需返回正文摘要。查看全文时，使用相同记录编号和修订号续读。主入口沿用原有的 `prepare_record` 预览工具。

1. 用 Gemini 新建分析或讨论时选 `preview_new_record`，追加或替换选 `preview_record_edit`，恢复旧版选 `preview_record_restore`。先核对预览的论文、正文及版本。预览有效期为 10 分钟。
2. 明确同意将内容公开到 GitHub 的 ReadPaper 仓库后，才在原入口用这份预览的 `plan_id` 调用 `publish_record`。Git 会保留历史版本。请勿提交私人 PDF、标注、笔记或凭据。
3. Gemini 立即返回状态。`saved=true` 且 `status=pending` 表示已保存并排队。记下 `note_id` 和 `revision`，稍后用 `publication_status` 查询。只有收到 `published` 和对应的提交号、链接，才能确认已公开。网页未返回时先查历史记录，避免重复提交。

网页 MCP 的确认流程与[桌面 GPT Pro 追问自动发布](readpaper.md#自动发布-zotero-gpt-pro-追问到阅览室)分别授权。处理私人资料前，请检查当前库是否已开启自动发布。

## 公开发布失败时

**桌面 GPT Pro 追问** 先查本机队列。

```sh
paperflow readpaper publication status --vault "<Vault>"
```

`pending` 包含待复核任务。`review` 表示需要人工核对，`invalid` 为损坏或无法识别的记录数。云端最终失败的任务列在 `retryable` 中。先按原任务核对问答、授权范围及远端提交。仅在确认仍应公开、云端发布已启用且原文未变时，才按原编号重试。

```sh
paperflow readpaper retry-turn "<任务编号>" --vault "<Vault>" --confirm-public
```

`queued` 表示已排队。核对 `published` 和提交号后再确认公开成功。云端绑定中断时，已绑定的发布任务不会自动切回本机 Git 推送。

**网页 MCP 记录** 使用已授权入口的 `publication_status` 查询原记录编号和修订号。网页超时或显示 `pending` 时先查回执，避免重复新建。仅在确认失败、核对当前版本并明确授权后使用 `retry_publication`。[MCP 发布与查询](https://github.com/threeyang3/PaperRead/blob/v1.8.0/mcp-server/README.md#从查询到发布)

## 回退

- **仅撤销资料页修复**　停止写入，保留现状，按 `backup` 中的相对路径逐一比较并恢复旧文件。新建页没有旧副本，移走前检查后续编辑和 MCP 记录。
- **回退程序**　暂停同步和发布，核对两端队列及回执，保存升级后的新增数据。旧版无法识别 v2 队列，存在未决任务时先保留新版处理。确认队列清空后，再恢复同一时期的 Core、插件和配置备份，在副本中验证并合并新增资料。回退本机程序不会撤销已有公开提交。
