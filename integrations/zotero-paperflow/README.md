# PaperFlow for Zotero

这是 PaperFlow 的 Zotero 9+ 集成。它把 Zotero 条目、Collection 和 Reader 作为主要阅读
入口。GPT Pro 负责网页分析，本机 Core 负责归档书目、PDF 和分析回复。

- 通过 Zotero bootstrap、Notifier 和菜单 API 处理条目与阅读事件。GPT Pro 联动使用阅读侧栏控件和只读的本机插件历史。
- 不读取或修改 `zotero.sqlite`；
- 不复制、移动或删除 Zotero storage；
- 事件观察器默认等待 10 秒（可在 Zotero 偏好中用 `extensions.paperflow-zotero.eventDebounceMs` 调整）再将个人文库中新建或变更的书目与 PDF 同步到本机 Core。分类变更和附件稍后到达都可触发同步；
- 可从条目列表、条目面板和 PaperFlow 菜单查看状态或发起分析。

## 精读工作流（本地预览）

请配套使用同一开发版的 PaperFlow 插件和 Core。自动发送仅支持 macOS 日常安装的 ChatGPT 论文模式。启用 GPT Pro 网页连接，在个人文库打开 PDF，展开 GPT 侧栏并选 **PDF 全文**。原版 GPT Pro 和 Connector 可独立更新。其他平台、网站或组件不兼容时，请使用 **手动复制与导入**。

1. 在 **控制中心 → 工作台** 搜索、筛选已加载的条目。点标题查看分析，不会发起精读。打开目标 PDF 后，在 **分析 → 连接自检** 核对 Core、GPT Pro、阅读侧栏、全文模式、网页连接、当前 PDF、会话和归档监听。自检无法确认网页收到的全文范围。[工作台与自检](../../docs/web-analysis-exchange.md#从工作台开始)
2. 点 **GPT Pro 精读…** 并确认，GPT Pro 负责提供全文文本，原 PDF 需要自行附加。**分析** 显示本机进度。自动触发默认关闭，可在 **队列** 选择首次打开或收藏时精读并确认。已登记的附件下载完成或切回目标 PDF 后可继续核对。队列优先回收完成和取消历史，保留防重发记录。
3. 已发送的任务可点 **重新核对回复**，不会重发。网页已有回复时，复制完整 JSON，回到同篇论文点 **保存已复制的 GPT Pro 回复到 Vault**。匹配后解除本轮等待。需要新会话时可确认 **重新关联本篇…**，旧消息保留供人工核对。[等待和恢复](../../docs/web-analysis-exchange.md#等待和恢复)
4. **原文复核 → 全文引用覆盖** 展示 v3 报告中的章节证据和补问。表格优先核对方法与指标，归属不明时请查原表。可复制问题，或确认 **补充精读…**、**核对图表与公式…**，同一精读结果合计限 3 轮。回答按本版追问归档，启用自动发布后可能公开。[复核与补问](../../docs/web-analysis-exchange.md#原文复核开发版)
5. 同一 arXiv 条目标明更高版号后，打开新版 PDF 并确认切换。保留旧 PDF、精读与个人笔记。新版默认使用独立会话，未经版本核验的旧绑定不会自动采用。可在 **版本变化** 选择沿用已核对的上一版会话，或确认 **单独对比两版…**。后者会发送新版全文文本与两版原文摘录，每对版本另限 1 次。[版本切换与对比限制](../../docs/web-analysis-exchange.md#核对新版论文)

## 日常安装和连接（1.7.6）

1.7.6 图形安装器会把所选库登记到本机 Zotero 默认配置里。首次启用插件后即可自动启动并连接该库的 Core，无需填写令牌。每次连接受保护的接口前，插件会核对本次 Core 实例，并读取当前会话凭据。可在 **设置 → PaperFlow → 检查连接** 验证。

1.7.6 支持将 arXiv 论文直接保存到个人文库的任意分类或未分类。Core 收到书目后自动在 Papers 建立论文主页，PDF 校验完成后补上原文链接。要分析时，右键论文选择 **PaperFlow：使用 GPT Pro 分析…**，选网页服务并点击 **准备 GPT Pro 分析**。在已打开 PDF 的 GPT 侧栏上传附件、粘贴提示词并发送。在阅读侧栏也可以直接就当前 PDF 提问。开启联动后，PaperFlow 会从 GPT Pro 的附件会话自动归档新回复。浮动窗的回复可在分析面板手动导入。已有高光可用 **同步选中论文标注** 导入。[网页分析与追问](../../docs/web-analysis-exchange.md)

独立安装时，插件的“PaperFlow：查看状态”菜单先探测 loopback Core 的 `/health`，再访问受保护的 job 接口验证会话，不会把 Zotero 数据发送到公网。论文数据接口仍要求每次 Core 启动随机生成的 PaperFlow session token；首次连接还会建立一个本机设备配对。配对密钥只保存于 Zotero 本机偏好设置，Core 只在被忽略的本机 state 中保存其哈希。Core 重启后插件用设备配对自动换取新的 session token，不再要求用户反复复制粘贴。配对密钥和 session token都不写入插件源码或 Zotero 数据库。

在 PaperFlow Core 中先运行：

```text
paperflow zotero detect
paperflow zotero doctor
paperflow zotero service start --vault <vault>
paperflow zotero service token --vault <vault>
paperflow zotero service status --vault <vault>
```

首次连接：在 Zotero「设置 → PaperFlow」填写 Core 地址（默认 http://127.0.0.1:23140），粘贴 service token 输出的令牌，点击「连接并配对」，再点击「检查连接」。空资料库也可使用；「工具 → PaperFlow」提供设置、连接、状态、导入和控制中心入口，原有条目右键命令继续可用。设置页还可选择完整分析/快速初筛，并设置 1–300 秒的事件同步等待时间，保存后立即生效。模型由 Core 的 AI profile 管理。

令牌输入框不会回显已保存凭据，连接尝试后会清空。插件先访问受保护接口验证令牌，再建立设备配对；仅 `/health` 成功不被视为连接成功。偏好使用 `extensions.paperflow-zotero.*` 全局命名空间，兼容读取旧版误写的 Zotero 分支，并在保存时清理对应旧值。修改 Core 地址后旧端点的会话和配对信息会清空，需要重新配对。

session token 文件位于被忽略的 `.paperflow/runtime`，停止 Core 后自动删除；不要把 token 或配对密钥提交到 Git 或同步到其他设备。完成一次配对后，正常的 Core 重启无需再次手工连接。如需显式运行已配置的 Core AI profile，可在控制中心的 **更多 → 用 Core 后端分析选中论文** 排队。

“从 Core 导入论文及 PDF”只负责创建/复用条目、加入 `PaperFlow` Collection、校验并导入 PDF、同步 SHA-256 mapping，然后发布分析事件；AI Markdown 不是导入成功的前置条件。分析或复用渲染作业完成后，插件自动从 Core 的认证 `/zotero/markdown/<paper_uid>` 接口读取 UTF-8 结果，再通过 Zotero 公开的 `Zotero.Attachments.importFromFile()` 创建 Markdown 子附件，并重新同步 mapping。条目菜单中的“附加 AI Markdown”保留为人工恢复动作。Core 不写 Zotero 数据库、不接触 storage 路径。已有同哈希附件会复用；已有不同内容的 Markdown 附件不会被覆盖，而是生成新版本，用户可自行保留或删除。临时文件只位于系统临时目录，导入后立即清理。

使用 Obsidian 与 Zotero 的同一个 Workspace 时，在 Obsidian 导入 ReadPaper 网页分析后，选择 Zotero 中对应的父条目，打开控制中心的「分析 → 附加 AI Markdown」即可读取已有结果。「阅读 → 当前阅读工作区」显示 Core 记录的模型名。直接从 Zotero 发起分析并把目标设为 Zotero 或双端时，插件会在任务完成后自动附加 Markdown。只选 Obsidian 时，Core 将结果写入 Vault。

如果只使用 Zotero、不启用 Obsidian，可先建立独立 Core 数据根并启动服务：

```text
paperflow zotero data-root --data-root <core-data-root> --apply
paperflow zotero service start --data-root <core-data-root>
paperflow zotero service token --data-root <core-data-root>
```

standalone Core 使用 `data/`、`state/`、`runtime/` 等目录，不会创建或扫描 Obsidian Vault；
默认使用 Mock Provider，也可在 `config.yaml` 配置 Claude 或 Codex。网页分析由 Zotero 的 GPT Pro 在 Edge 完成。连接 Vault Core 后，可留在 Zotero，在控制中心的「分析」页点击「保存已复制的 GPT Pro 回复到 Vault」。此操作会核对当前 PDF 或所选论文。也可从 Obsidian 导入回复，从条目的 PaperFlow 菜单附加当前 AI Markdown。[网页分析使用方法](../../docs/web-analysis-exchange.md)

分析、渲染和订阅请求会写入 `state/jobs/*.json`。在“查看状态”菜单或认证的 `/jobs`、`/jobs/{job_id}` 可读取任务状态和失败原因。Core 重启会恢复仍为 `queued` 的任务。

standalone 订阅源写在 Core `config.yaml` 的 `subscriptions.sources` 中，例如：

```yaml
subscriptions:
  sources:
    - name: ArXiv-data
      url: https://github.com/threeyang3/ArXiv-data.git
      branch: main
      trust: metadata-and-ai
      capabilities: [raw, ai, community]
      auto_download_pdf: false
      auto_render_notes: true
```

Zotero 菜单的“同步订阅预览”只排队任务；Core 会把远端数据写入独立
`data/raw`、`data/ai` 和 `data/community` 缓存。社区发布必须先走
`/community/publish-plan`，再由用户明确确认 `/community/publish`；后者只生成
`data/community/outbox` 的不可变记录，返回 `network_changes: 0`，不会自动 push GitHub。

当订阅论文尚未关联 Zotero 条目时，Core 另外写入
`data/subscriptions/inbox/<paper-id>.json`。Zotero 中选择“查看订阅 Inbox”可查看待确认
记录；只有用户选择“确认导入订阅论文”后，插件才通过 Zotero 公共对象 API 创建或复用
条目、加入可配置的 `PaperFlow` Collection，并写入 mapping。该步骤默认只导入元数据，
不自动下载 PDF；`pending-confirmation`、`imported` 和 `dismissed` 决定会在后续同步中
保留，远端刷新不会覆盖用户决定。

Zotero Reader 的高亮、下划线、图片标注和评论以只读镜像形式保存到
standalone 的 `data/annotations/zotero/<paper_uid>/`（Vault 模式为
`.paperflow/data/annotations/zotero/<paper_uid>/`），镜像由 Core 统一写入并带有
`SYSTEM_MANAGED` 权限；不要手动编辑这些 JSON。删除的 Zotero 标注只标记 deleted，不会
删除旧 Obsidian 私有标注。

正常情况下 Notifier 会自动镜像 Reader 标注。若 Core 当时未运行、刚完成配对或需要
补同步，可选中论文、PDF 或标注并运行“PaperFlow：同步选中论文标注”。插件通过
`getAttachments()` 与 `getAnnotations()` 公开 API 发现标注，按 key 去重后重新发送；
不会创建新的旧式 Obsidian Annotation Note，也不会修改 Zotero 标注正文。

可以先用脱敏 fixture 生成映射计划（不会访问 Zotero 数据库）：

```text
paperflow zotero link --items-json examples/zotero/items.example.json --vault <vault>
paperflow zotero link --items-json examples/zotero/items.example.json --vault <vault> --apply
```

真实 Zotero Library 写入必须经过测试 Profile、migration plan、dry-run 和用户确认。

“同步身份与附件校验”菜单会把选中条目的公开 API 快照发送到已认证的 loopback Core，包含附件键、存储模式和可用 SHA-256，不包含本机路径。Core 校验通过后才写入 mapping；文件复制/链接仍由 Zotero 插件公开附件 API 执行。

发布构建会生成 `PaperFlow-Zotero-1.6.0.xpi`。XPI 使用 Zotero 9+ 的
`manifest.json`（不是 `install.rdf`），并且 ZIP 成员路径固定为 `/`。但是 Zotero 9
要求 applications.zotero.update_url、插件 ID 和兼容版本字段完整；缺少 update_url
时“从文件安装”会报告插件不兼容。当前 XPI 是未签名源码构建包，但在 Zotero 9.0.6
隔离 Profile 中已验证可被扫描并启用。Windows 下使用反斜杠打包还会导致 Zotero 将
资源解析失败，因此构建脚本已固定使用 POSIX 路径。

建议的 Zotero 9 安装流程：

1. 开发测试优先使用官方 Extension Proxy，而不是把源码复制进用户 Profile：
   `scripts\zotero-dev-profile.ps1 -Reset -Launch`。脚本只允许 Profile 位于
   `E:\PaperRead\var`，并将 `extensions\paperflow-zotero@threeyang` 指向本仓库
   的解包源码；它不会复制、删除或修改主 Profile。
2. 在隔离 Zotero 中打开“工具 → 插件”，确认插件 ID 为
   `paperflow-zotero@threeyang`，再运行 `paperflow zotero doctor`。
3. 生产安装可在 Zotero 的“工具 → 插件 → 从文件安装插件”中选择 XPI；若仍提示
   “不兼容”，先确认使用的是重新构建的包（包含 update_url）以及 Zotero 版本在
    strict_min_version/strict_max_version 范围内（当前支持 Zotero 9+，上限为 10.99.99）。不要编辑 extensions.json、关闭签名
   校验或复制 XPI 到主 Profile。
4. `scripts\zotero-e2e.ps1` 仍保留为人工 XPI/隔离 Profile 流程；它不会修改主
   Profile，并会把安装失败与插件运行时失败分开记录。

2026-07-28 已在隔离 Zotero 9.0.6 Profile 中以 π0.5 完成 Collection、条目、
PDF/SHA-256、mapping、分析、AI Markdown、Obsidian 投影和 Reader 标注镜像的真实
闭环。主 Profile 没有用于该写入验收。
