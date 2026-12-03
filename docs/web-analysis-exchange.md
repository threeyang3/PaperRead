# 在 Zotero GPT Pro 分析，在 PaperFlow 阅读

GPT Pro 指 Zotero 的 Awesome GPT 插件。在日常流程中，GPT Pro 负责调用本机 Edge 中的 ChatGPT、DeepSeek 或 Gemini；PaperFlow 根据本地 PDF 准备提示词，再校验并导入结构化回复。

## 首次连接 Edge

1. 在 Zotero 设置的 **GPT Pro → Connector** 启用 Connector，选择 **浏览器扩展**，点击 **打开扩展文件夹**。
2. 在使用这些网站的同一 Edge 配置中打开 **扩展 → 管理扩展**，开启 **开发人员模式**，点击 **加载解压缩的扩展**，选择刚才的目录。扩展名是 **Zotero GPT Connector**。已安装时可直接打开扩展，按需启用对应网站并点连接。
3. 在 Zotero 查看 Connector 的状态。显示 **已连接** 后，在 GPT Pro 使用对应网页服务。内置站点可以在扩展弹窗中开启 **自动连接**。同时打开多个网站时，已有标签页会占用连接。切换到目标 Edge 标签页，点工具栏的 **Zotero GPT Connector → 连接** 即可。

## 日常分析

1. 在 Obsidian 打开目标论文、它的 AI 分析页或 PDF，在 PaperFlow 控制中心的 **分析已有论文** 选择网页服务，点 **复制当前论文的 GPT Pro 提示词**。
2. 在 Zotero 打开同一 PDF，在右侧 **GPT** 侧栏点 **上传附件**。确认网页出现 PDF 文件卡片后，在侧栏粘贴提示词并发送。提示词已包含论文标识、版本、PDF 哈希和回复格式。分析完成后复制 JSON 代码块或完整回复。提示词已将交付来源固定为 GPT Pro。如果插件只返回普通笔记，请在同一会话要求它按提示词返回 JSON。
3. 已配对 Vault Core 时，可留在 Zotero，打开 **PaperFlow 控制中心 → 分析 → 保存已复制的 GPT Pro 回复到 Vault**。插件核对当前 Reader 的论文或文库中唯一选中的条目。也可以在 Obsidian 点击 **导入已复制的 GPT Pro 回复**，或使用同名命令。如果网页已经生成完整代码块，但 Zotero 仍显示等待，可以直接点网页的 **复制代码**，再执行同一导入命令。已有 JSON 文件可点 **导入 JSON 文件**。PaperFlow 从结果识别论文和来源，本地核验后更新笔记。已开启 ReadPaper 自动同步的归档论文，Zotero 会后台补上新版 Markdown。其他论文可从对应条目的 PaperFlow 菜单附加当前 AI Markdown。[启用自动同步](readpaper.md#自动同步到-obsidian-和-zotero)

Vault 暂时忙碌时，Zotero 会在约三秒内自动重试三次。仍忙碌或 Core 离线时，可在当前面板点击 **重试这份回复**。面板保留当次复制的内容，换过剪贴板也能继续。取消或退出 Zotero 会丢弃这份临时副本。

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

在 GPT Pro 中发送当前论文的提示词。第一个回复仍可用 **导入已复制的 GPT Pro 回复** 保存。新版提示词请模型按论文证据使用方法示意图（Mermaid）、对照表、公式和原文图表编号。网页生成的位图需要单独保存，复制回复能传递 Mermaid 源码。已从 ReadPaper 加入的论文，其历史精读、配图和讨论可从 Paper Hub 的 **精读与讨论** 打开。AI 分析页会嵌入已有中文精读，并在 **论文视觉导读** 中展示成功从原文提取、带页码和图注的图片。

在同一 GPT Pro 会话里直接追问。复制回复中的归档 JSON，点同一个导入按钮。追问按问题、贡献、方法、实验、结果或局限补到对应章节，日期按北京时间显示。Paper Hub 的 **后续讨论** 可打开当前 PDF 版本的本地日志。Zotero 重新获取当前 AI Markdown 时也能读到补充内容。旧对话可粘贴新版交接提示词并请模型将上一轮问答按追问协议整理，再导入归档块。

日常导入写入 Vault。需要把这一轮也保存在本机 ReadPaper 时，在控制中心展开 **ReadPaper 仓库与其他分析后端**，填写一次本机仓库目录，点击 **将已复制的追问写入本机 ReadPaper**。文件方式如下。

```text
paperflow paper import-web-result "<追问.json>" --vault "<Vault>" --write-to-readpaper "<ReadPaper checkout>"
```

回写会核验归档 PDF，把新结论补进 `notes/explainer.zh-CN.md`，在 `notes/dialogue.md` 追加带日期的问题与结论，并更新本机索引。回包带有确切的既有章节标题时可定位到该节，否则优先匹配已有的主题章节，找不到时新建该主题的追问章节。重复导入同一回包只保留一条。Git 提交和推送由仓库维护者决定。未导入的交谈仍按 GPT Pro 自身的会话记录保存。


如果 Vault 已保存、ReadPaper 目录暂时离线或写到一半被中断，恢复原目录，在同一处点 **重试待写回**。待办随 Vault 保存，重启后仍可续写。已写入的章节和讨论条目会自动识别。期间若 Vault 换了新版 PDF，已保存的旧版追问仍可补写到版本和哈希匹配的 ReadPaper 归档。部分待办失败时，其他可写的条目会继续处理，提示会给出第一项失败的论文和原因。命令行也可执行 `paperflow readpaper retry-writebacks --repository "<ReadPaper checkout>" --vault "<Vault>"`。

完整 JSON、带语言标签的代码块和附有正文的单一回包均可导入。一份回复中出现多个归档块时，请只复制要保存的那一块。追问的可选 `answer_note` 会随原答保存，在精读和讨论日志中显示为「补充说明」。
