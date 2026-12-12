# PDF 版本与不可变性

默认路径：

```text
80 Attachments/Papers/<year>/<paper_id>/v<version>.pdf
```

下载后的 PDF 以版本寻址，不在 refresh 时覆盖。每篇论文的索引位于
`.paperflow/data/derived/pdf-index/<paper_uid>.json`，记录版本、路径、
SHA-256、大小和当前版本。Raw 记录中的内容哈希与该 PDF 对应。

当前开发版在 `paper add` 时区分带版本号和不带版本号的 arXiv 链接。
例如，输入 `2504.16054v2` 会请求 v2，返回的论文或版本不符时停止导入。
不写版本号或运行 `paper refresh` 时会查询最新版本。下载地址始终带上
元数据对应的版本号。强制刷新也不能用旧版替换库中的新版。

升级版本时，Paper Hub 沿用原路径，新 PDF 和提取的正文按版本单独保存。
v1 继续使用原缓存路径，后续版本在对应的版本目录中缓存正文。重新分析时，
若缺少对应版本的正文，PaperFlow 会从选中的本地 PDF 重新提取。分析前会核对选中文件，
已有索引中的旧版本仍可读取。如果自定义模板把两个版本映射到同一路径，
请先修正 PDF 路径模板，再重新导入。

如果验证只报告缺失 PDF 索引，可使用以下命令局部修复。默认先预览，`--apply`
按现有论文记录校验 PDF 后创建缺失的索引。已有索引以及 PDF、笔记和论文记录会保留。
遇到路径或哈希冲突时，输出会列出需要审核的条目。

```powershell
paperflow migrate rebuild-pdf-indexes --vault "E:/My PaperFlow Vault"
paperflow migrate rebuild-pdf-indexes --apply --vault "E:/My PaperFlow Vault"
paperflow migrate verify-workspace-v3 --vault "E:/My PaperFlow Vault"
```

论文笔记指向最新版本；旧标注继续指向旧 PDF。升级版本不会静默改变 anchor，
必须运行：

```powershell
paperflow annotation reanchor arxiv:2504.16054 \
  --from-version 1 --to-version 2 --dry-run
```

无法可靠匹配时生成
`50 Inbox/Manual Review/Annotation Reanchor/` 任务，旧 anchor 永久保留。

Workspace v3 同时更新聚合论文记录和实际参与 `compose_record()` 的 Derived PDF
路径，再重渲染正文及 `#page=N` 链接。视觉 PNG 路径保持不变；manifest v1 的
`pdf_sha256` 也不因同一 PDF 被复制到 vN 路径而改变。
