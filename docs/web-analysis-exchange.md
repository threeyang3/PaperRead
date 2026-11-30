# 从网页 AI 把分析交给 ReadPaper

同一份 JSON 可以由 ChatGPT、Gemini 或 DeepSeek 的网页会话产出，也可以由有权限的 GPT Pro 插件整理并写入 ReadPaper。PaperFlow 在本地核验文件，把分析写入所选论文，并更新 Obsidian 和 Zotero 共用的记录。生产者和阅读电脑可以各用各的账户和操作系统。

## 让 GPT Pro 从仓库开始

下面这段可以直接作为生产任务。用目标论文 UID 和提供方替换占位符。仓库写入限于 ReadPaper 中该论文的结果和相应的生成索引。三种提供方分别使用 `chatgpt-web`、`gemini-web`、`deepseek-web`。

> 请在已授权的 threeyang3/ReadPaper 仓库读取 catalog.json，按 paper_uid 精确定位 [论文 UID]。读取条目记录的 PDF 和版本，计算实际 PDF 的 SHA-256，有目录校验值时逐字核对。用 [提供方] 的网页会话分析这份 PDF。按所附 paper-analysis-v3 提示词完成中文分析，用 web-analysis-exchange-v1 schema 封装结果。provider 填真正分析全文的服务，model 填页面实际显示的模型名，producer 填 gpt-pro，analyzed_at 填完成时间并带时区。在论文 metadata.json 所在目录下保存 notes/paperflow/[提供方].json。按下方索引命令重建并核验目录，一并提交结果与变更的索引后返回文件路径和提交号。缺少可用全文、实际模型、外部服务访问或必要权限时请明确指出；只能生成文件时返回 JSON 文件。保留已有精读笔记、交流记录和元数据。

在数据仓库根目录运行以下命令。第一条刷新 `catalog.json` 与 `analysis-index.json`，第二条核对它们与源文件一致。只有 JSON 文件交付权限时，由接收该文件的仓库维护者执行这两步并提交。

```sh
python scripts/build_catalog.py --write
python scripts/build_catalog.py --check
```

生产规范随 PaperFlow 版本交付，工具可以从同一个软件提交读取这些文件。完整 JSON Schema 中的相对引用指向同目录的 paper-analysis.schema.json。[交接提示词](../prompts/readpaper-web-exchange-v1.md) · [分析提示词](../prompts/paper-analysis-v3.md) · [交接 Schema](../schemas/web-analysis-exchange-v1.schema.json) · [分析正文 Schema](../schemas/paper-analysis.schema.json)

## 从本机已选定的论文开始

已有 PDF 保存在本地 Vault 时，可以让 PaperFlow 生成只含该论文副本与提示词的目录。将示例 UID 和 Vault 路径换成实际值。

```text
paperflow paper analyze arxiv:2504.16054 --web-prepare gemini-web --allow-pdf-upload --vault "<Vault>"
```

命令返回 `pdf_path` 和 `prompt_path`。在获准使用的对应网页会话上传该 PDF，并提交提示词的完整内容。提示词已内嵌论文 UID、PDF 哈希、提供方和完整 JSON Schema。DeepSeek 或 ChatGPT 使用同一命令，将提供方换成 `deepseek-web` 或 `chatgpt-web`。直接使用网页的生产者填 `web-session`。文件准备和结果导入均可离线执行，实际分析使用已登录且支持该论文附件的网页会话。

## 本地消费与校验

共享数据仓库使用 `papers/<分类>/<论文目录>/notes/paperflow/<提供方>.json`。例如 ReadPaper 的 `catalog.json` 将 `arxiv:2503.03726` 指向 `papers/robotics/active-perception/arxiv-2503.03726/metadata.json`，因此 Gemini 的结果应位于相邻的 `notes/paperflow/gemini-web.json`。本地 checkout 更新后，选定具有同一版本 PDF 的论文并导入。

```text
paperflow readpaper import-analysis arxiv:2503.03726 --provider gemini-web --repository "<ReadPaper checkout>" --vault "<Vault>"
paperflow paper inspect arxiv:2503.03726 --vault "<Vault>"
```

只有独立 JSON 文件时可以直接使用文件路径。

```text
paperflow paper analyze arxiv:2504.16054 --web-result "<result.json>" --vault "<Vault>"
```

| 字段 | 规则 |
| --- | --- |
| `protocol`, `prompt_version` | 分别使用 `paperflow.web-analysis.v1`、`paper-analysis-v3`。 |
| `paper_uid`, `source_version`, `pdf_sha256` | 与本机所选论文、当前版本号及 PDF 字节匹配。 |
| `provider`, `model`, `producer` | 分别表示实际分析网站、界面显示的模型、交付结果的一方。 |
| `analyzed_at` | 完成分析的时间，采用带时区的 ISO 时间戳。 |
| `analysis` | 嵌入完整的结构化对象，状态为 `complete`，须含问题、贡献、方法、实验、结果和局限六部分。 |

交接文件要同时通过固定协议和阅读电脑的分析 Schema。重复导入同一内容会复用已有记录。修订分析再次导入会产生新的不可变记录，旧版本可追溯。结果核验失败时不会替换当前笔记。Obsidian 的用户笔记、评分和标签按既有合并规则保留。原有 Markdown 精读和讨论仍作为阅读资料。只有摘要、说明性笔记或下载链接的条目可通过目录同步阅读。
