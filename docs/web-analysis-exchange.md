# 在 Zotero GPT Pro 分析，在 PaperFlow 阅读

GPT Pro 指 Zotero 的 Awesome GPT 插件。在日常流程中，GPT Pro 负责调用本机 Edge 中的 ChatGPT、DeepSeek 或 Gemini；PaperFlow 根据本地 PDF 准备提示词，再校验并导入结构化回复。

## 先确认要得到什么

| 目标 | 在 Zotero 中操作 | 如何确认完成 |
| --- | --- | --- |
| 围绕当前 PDF 追问 | 在阅读器右侧的 GPT 面板输入问题。开启 ChatGPT 论文模式时，发送前才会选择这篇论文的对话 | 论文主页出现「后续讨论」，对应版本的日志有本轮问答。追问也能生成 AI 分析页 |
| 获得整篇精读 | 开发版选择「准备 GPT Pro 精读」，1.7.6 选择「使用 GPT Pro 分析…」。在 GPT 面板上传同一份 PDF、粘贴并发送 | 分析状态为 `complete`，可查看问题、贡献、方法、实验、结果、局限六节。只有追问时，页面可能仅有个别章节 |

向 ReadPaper 自动发布追问是单独的库级设置。开启后，个人文库阅读侧栏的合格问答会进入公开仓库，恢复时也可能补发历史记录。私人内容请写入独立用户笔记。整篇分析的本地导入不会通过追问队列自动发布。详见[发布设置](readpaper.md#自动发布-zotero-gpt-pro-追问到阅览室)。

## 本地开发版的快速精读

以下入口与状态需要使用同一开发版的 Zotero 插件和 Core。已安装的 1.7.6 继续使用下方[日常分析](#日常分析)步骤。

1. 在个人文库单选论文或指定的 PDF 附件，右键选择 **PaperFlow：准备 GPT Pro 精读**。也可以点条目区的 **准备 GPT Pro 精读**。有多份 PDF 时先选中目标附件。在阅读器内以当前打开的 PDF 为准。
2. 插件会核对条目关联和 PDF、打开阅读器并复制提示词。成功后面板收起，左下角显示下一步。开启 ChatGPT 论文模式时固定选择 ChatGPT。其他情况下优先采用 GPT Pro 最近报告的匹配连接，其次采用上次成功复制的服务，最后使用 ChatGPT。可在 **控制中心 → 分析** 手动指定网站。
3. 在右侧 GPT 确认连接的网站，上传当前 PDF，看到附件卡片后粘贴并发送。准备操作只生成提示词，不会上传文件、代发消息或覆盖对话草稿。
4. 完整回复通过校验后，在 **控制中心 → 分析** 查看归档反馈。在默认中文工作区打开论文主页，点 **打开精读** 或 **查看追问**。若没有自动归档，可复制单个完整 JSON，再点 **保存已复制的 GPT Pro 回复到 Vault**。

| 显示位置 | 如何解读 |
| --- | --- |
| 库中 PDF | 反映本地文件、大小、文件头和版本信息。准备和导入时另行核对完整哈希。 |
| 整篇精读 | 「已生成提示词」未确认网页已发送。「分析中」表示 Core 有运行中的分析任务。「仅有追问」表示已有讨论，仍可补做整篇分析。 |
| 本版追问 | 仅统计当前论文、版本和 PDF 哈希对应的问答。完整精读完成后仍保留追问。 |
| ReadPaper | 显示全库自动公开设置、本篇跨版本的待发条数与失败信息。成功提示仅代表最近留存的匹配回执，队列为空不能证明全文或全部追问已发布。 |

遇到关联冲突，先核对文库、论文和附件。程序保留已有绑定。复制失败时可在当前面板重试。若仍有待确认的回复，请先完成保存或取消，再准备下一篇。

## 日常在阅读侧栏追问（1.7.6）

在个人文库打开论文 PDF，点阅读器右侧的 **GPT**。连接目标网页后，在 GPT Pro 中给当前论文提问；新会话可选 **PDF 全文** 作为上下文，或先用 GPT Pro 上传当前 PDF。普通中文问题即可。

当 GPT Pro 在本地保存一轮完整网页回复，PaperFlow 会按阅读器附件和 PDF 版本归档。从 Papers 论文主页点 **AI 分析** 可读到对应章节，点 **后续讨论** 可看到带日期和服务来源的问答。Core 暂时离线时会重试，切换论文时仍按原附件归档。自动归档从本地启用时开始；GPT Pro 浮动窗的全局会话和文库侧栏仍可使用手动导入。

macOS 上，阅读窗口隐藏时也能提交问题并自动归档。自动化复测可用仓库随附的后台启动脚本，在保留阅读窗口的同时推迟本次启动的更新提权弹窗。日常在阅读器里提问无须运行脚本。[后台复测与窗口记录](audits/macos-zotero-connector-entry-2026-12-05.md#后台启动与更新窗口)

### Mac 按论文切换 ChatGPT 对话

PaperFlow 在原版 GPT Pro 的阅读侧栏工作。首次提问从 ChatGPT 首页开聊，再次打开同一篇论文时回到它的专属对话。若 Edge 有普通窗口但没开 ChatGPT，PaperFlow 会尝试在后台打开页面，等 GPT Pro 的浏览器扩展确认连上指定页面后才发送。连接器需要开启自动连接并允许访问 ChatGPT。对话地址保存在本机。

**PaperFlow 1.7.6** 使用独立的 **PaperFlow 阅读助手** Edge 扩展。它只在已有普通窗口中打开后台标签、定位 ChatGPT 对话并向 Zotero 回报地址。GPT Pro 继续负责 PDF 上下文、发送问题和接收回复。Mac 上的兼容助手也通过这个扩展定位标签，无需授予它控制 Edge 的 macOS 自动化权限。

首次设置时，在日常 Edge 的 **扩展 → 管理扩展 → 加载解压缩的扩展** 中，选择安装器准备的 `~/Library/Application Support/PaperFlow/EdgeReader/extension` 目录。Zotero 启用配套的 PaperFlow 插件后，从 **工具 → PaperFlow → 启用 ChatGPT 论文模式** 开启。菜单显示 **关闭 ChatGPT 论文模式** 表示已经开启。

发送前，PaperFlow 会同时核对当前 PDF、草稿、GPT Pro 报告的服务和地址，以及 Edge 标签实际所在的网址。如果 GPT Pro 正连接 Gemini，原版连接器可能继续使用 Gemini，侧栏会等待 45 秒，超时后保留草稿。要主动切换服务，可以使用原版连接器的 **连接** 按钮。要继续在 Gemini 提问，可以关闭 ChatGPT 论文模式。确认目标后，PaperFlow 调用该侧栏的发送按钮，收到 GPT Pro 的任务或提问记录后才等待回复。如果连接器为新问题返回同一 PDF 已保存的原答，PaperFlow 会暂缓归档。本机已用两篇论文完成网页、GPT Pro 历史、实验章节和讨论日志的对照。[本机验收记录](audits/macos-reader-thread-routing-2026-12-06.md)

## 首次连接 Edge

1. 在 Zotero 设置的 **GPT Pro → Connector** 启用 Connector，选择 **浏览器扩展**，点击 **打开扩展文件夹**。
2. 在使用这些网站的同一 Edge 配置中打开 **扩展 → 管理扩展**，开启 **开发人员模式**，点击 **加载解压缩的扩展**，选择刚才的目录。扩展名是 **Zotero GPT Connector**。已安装时可直接打开扩展，按需启用对应网站并点连接。
3. 在 Zotero 查看 Connector 的状态。显示 **已连接** 后，在 GPT Pro 使用对应网页服务。内置站点可以在扩展弹窗中开启 **自动连接**。同时打开多个网站时，已有标签页会占用连接。切换到目标 Edge 标签页，点工具栏的 **Zotero GPT Connector → 连接** 即可。

## 日常分析

1. **从 Zotero 开始（1.7.6）**。在 arXiv 点 Zotero Connector，将论文保存到个人文库，放在未分类或任意分类都可以。已有论文也可以直接在阅读侧栏发起追问。书目到达后 Papers 即生成主页，PDF 下载到本机并通过校验后，主页会出现原文链接。
2. 右键该论文，选择 **PaperFlow：使用 GPT Pro 分析…**。选择 GPT Pro 已连接的 ChatGPT、DeepSeek 或 Gemini，再点 **准备 GPT Pro 分析**。PaperFlow 打开对应的 Zotero PDF 并复制提示词。若 PDF 仍在下载，完成后重试即可。在 Reader 中也可以从 **工具 → PaperFlow → 打开控制中心 → 分析** 进入。
3. 在该 PDF 的右侧 **GPT** 侧栏点 **上传附件**。确认网页出现 PDF 文件卡片后，在侧栏粘贴提示词并发送。提示词已包含论文标识、版本、PDF 哈希和回复格式。阅读侧栏收到完整结构化回复后，PaperFlow 会核验并自动更新分析页。如果模型只返回普通笔记，可在同一会话要求模型按提示词重新返回完整 JSON。
4. 仍在使用 1.7.1 或需要手动导入时，复制 JSON 代码块或完整回复，在 Zotero 打开 **PaperFlow 控制中心 → 分析 → 保存已复制的 GPT Pro 回复到 Vault**。也可以在 Obsidian 使用 **导入已复制的 GPT Pro 回复**。已有 JSON 文件可点 **导入 JSON 文件**。已开启 ReadPaper 自动同步的归档论文，Zotero 会后台补上新版 Markdown。其他论文可从对应条目的 PaperFlow 菜单附加当前 AI Markdown。[启用自动同步](readpaper.md#自动同步到-obsidian-和-zotero)

已从 Obsidian 开始阅读、或仍在使用 1.7.1 时，也可在 Obsidian 控制中心的 **分析已有论文** 中选择网页服务并点击 **复制当前论文的 GPT Pro 提示词**，再从上面的第 3 步继续。

Vault 暂时忙碌时，Zotero 会在约三秒内自动重试三次。仍忙碌或 Core 离线时，可在当前面板点击 **重试这份回复**。面板保留当次复制的内容，换过剪贴板也能继续。取消或退出 Zotero 会丢弃这份临时副本。

当前开发版可从带说明文字的回复中识别唯一的 PaperFlow JSON 代码块。若首轮分析缺少有效结果，或同一条回复出现多个结果，原答会留在 GPT Pro，避免将整份提示词当作普通追问公开。可复制其中一份正确结果手动导入。1.7.6 安装版建议让模型只返回一个 JSON 代码块，省略前后说明。

开发版的控制中心优先打开当前阅读器中的 PDF。在文库中请单选书目或对应 PDF。上一轮会话归属未通过核对时，该论文仍需核对。连接器空闲后可继续阅读其他论文，其他论文的成功回复不会清除原有的待核对记录。

准备提示词后，两个导入入口都会核对回包声明的论文与网页服务。若与最近一次准备的任务不同，可在 Zotero 面板或 Obsidian 的应用内通知中取消或确认，继续阅读时也可稍后处理。Zotero 始终要求回包与当前论文一致。网页服务来自回包的标记，Connector 的实际连接状态可在 Edge 中查看。

阅读电脑只需要同一版本的论文和结果。网页授权在 GPT Pro 和 Edge 完成，日常本地导入无需 GitHub 写权限、模型 API 密钥或重复输入 UID。若网页无法读取全文或确认模型，应保留失败原因。本机联测的进度见 [macOS 验收记录](audits/macos-gpt-pro-2026-12-02.md)。

如果 Gemini 网页已有回答而 Zotero 长时间显示等待，可先关闭挡住正文的网页弹窗，再点 Edge 工具栏的 **Zotero GPT Connector → 校准页面**。按向导标记输入框、发送按钮和一条已有的回答正文，选择只含完整回答的容器并保存。回到 Zotero 发送新问题即可验证；之前已在网页完成的回答仍可用 **复制代码** 导入。

## 可选的命令行与共享仓库

已有 PDF 保存在本地 Vault 时，可以让 PaperFlow 生成只含该论文副本与提示词的目录。将示例 UID 和 Vault 路径换成实际值。

```text
paperflow paper analyze arxiv:2504.16054 --web-prepare gemini-web --allow-pdf-upload --gpt-pro --vault "<Vault>"
```

命令返回 `pdf_path` 和 `prompt_path`。在 Zotero GPT Pro 中选择同一 PDF 和对应网页服务后，提交提示词的完整内容。提示词已内嵌论文 UID、PDF 哈希、提供方和完整 JSON Schema。DeepSeek 或 ChatGPT 使用同一命令，将提供方换成 `deepseek-web` 或 `chatgpt-web`。经过 GPT Pro 产出的回复使用 `producer: gpt-pro`。文件准备和结果导入均可离线执行，实际分析使用已登录且支持该论文附件的网页会话。

## 本地消费与校验

共享数据仓库使用 `papers/<分类>/<论文目录>/notes/paperflow/<提供方>.json`。例如 ReadPaper 的 `catalog.json` 将 `arxiv:2503.03726` 指向 `papers/robotics/active-perception/arxiv-2503.03726/metadata.json`，因此 Gemini 的结果应位于相邻的 `notes/paperflow/gemini-web.json`。本地 checkout 更新后，选定具有同一版本 PDF 的论文并导入。

```text
paperflow readpaper import-analysis arxiv:2503.03726 --provider gemini-web --repository "<ReadPaper checkout>" --vault "<Vault>"
paperflow paper inspect arxiv:2503.03726 --vault "<Vault>"
```

只有独立 JSON 文件时可以直接使用文件路径。

```text
paperflow paper import-web-result "<result.json>" --vault "<Vault>"
```

| 字段 | 规则 |
| --- | --- |
| `protocol`, `prompt_version` | 分别使用 `paperflow.web-analysis.v1`、`paper-analysis-v3`。 |
| `paper_uid`, `source_version`, `pdf_sha256` | 与本机所选论文、当前版本号及 PDF 字节匹配。 |
| `provider`, `model`, `producer` | 分别表示实际分析网站、界面显示的模型、交付结果的一方。 |
| `analyzed_at` | 完成分析的时间，采用带时区的 ISO 时间戳。 |
| `analysis` | 嵌入完整的结构化对象，状态为 `complete`，须含问题、贡献、方法、实验、结果和局限六部分。 |

交接文件要同时通过固定协议和阅读电脑的分析 Schema。重复导入同一内容会复用已有记录。修订分析再次导入会产生新的不可变记录，旧版本可追溯。结果核验失败时不会替换当前笔记。Obsidian 的用户笔记、评分和标签按既有合并规则保留。原有 Markdown 精读和讨论仍作为阅读资料。只有摘要、说明性笔记或下载链接的条目可通过目录同步阅读。

## 图文精读和后续追问

开发版使用网页交接提示词 v6，内部分析协议仍为 `paper-analysis-v3`。它要求先给出中文速览，说明方法的输入、输出和取舍，再按相同测试条件比较基线与消融，注明图表、页码和缺失的证据。原文支持时可附 Mermaid 示意图。网页回答质量取决于模型和它实际读到的 PDF。

默认中文论文主页展示摘要、入口和一张代表图。Obsidian 精读正文和 Zotero Markdown 都会把带图注的原图优先放在方法与结果章节，其他图片列在 **更多论文原图**，可按页回看 PDF。未提取到合格图片时仍保留正文。用户定制的工作区模板继续生效。已从 ReadPaper 加入的历史精读和讨论可从 **精读与讨论** 打开。重新生成页面不会自动向网页重新提问。

在当前 PDF 的 GPT Pro 阅读侧栏直接追问。PaperFlow 会把新回复补到问题、贡献、方法、实验、结果或局限章节。回答中的小标题会嵌在相应章节内，原答单独保留。论文主页的 **后续讨论** 可打开当前 PDF 版本的日志，日期按北京时间显示。Zotero 重新获取当前 AI Markdown 时也能读到补充内容。手动补录旧对话时，可在原会话发送交接提示词，请模型按追问协议整理上一轮问答，再导入归档块。

1.7.2 也支持从追问开始。首次保存追问后，从论文主页点 **AI 分析** 即可看到对应章节，从 **后续讨论** 可读到同一条原答。完整分析和质量评分可在日后补上。

日常导入写入 Vault。开启[自动发布](readpaper.md#自动发布-zotero-gpt-pro-追问到阅览室)后，Zotero 新追问随之发布到 ReadPaper 的 `main`。需要单独把某一轮保存在本机 ReadPaper 时，在控制中心展开 **ReadPaper 仓库与其他分析后端**，填写一次本机仓库目录，点击 **将已复制的追问写入本机 ReadPaper**。文件方式如下。

```text
paperflow paper import-web-result "<追问.json>" --vault "<Vault>" --write-to-readpaper "<ReadPaper checkout>"
```

回写会核验归档 PDF，把新结论补进 `notes/explainer.zh-CN.md`，在 `notes/dialogue.md` 追加带日期的问题与结论，并更新本机索引。回包带有确切的既有章节标题时可定位到该节，否则优先匹配已有的主题章节，找不到时新建该主题的追问章节。重复导入同一回包只保留一条。Git 提交和推送由仓库维护者决定。未导入的交谈仍按 GPT Pro 自身的会话记录保存。


如果 Vault 已保存、ReadPaper 目录暂时离线或写到一半被中断，恢复原目录，在同一处点 **重试待写回**。待办随 Vault 保存，重启后仍可续写。已写入的章节和讨论条目会自动识别。期间若 Vault 换了新版 PDF，已保存的旧版追问仍可补写到版本和哈希匹配的 ReadPaper 归档。部分待办失败时，其他可写的条目会继续处理，提示会给出第一项失败的论文和原因。命令行也可执行 `paperflow readpaper retry-writebacks --repository "<ReadPaper checkout>" --vault "<Vault>"`。

完整 JSON、带语言标签的代码块和附有正文的单一回包均可导入。一份回复中出现多个归档块时，请只复制要保存的那一块。追问的可选 `answer_note` 会随原答保存，在精读和讨论日志中显示为「补充说明」。
