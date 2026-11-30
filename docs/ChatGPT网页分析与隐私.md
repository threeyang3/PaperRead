# ChatGPT 网页分析与隐私

`chatgpt-web` 与 OpenAI API 是两个独立 Provider。网页分析使用 Edge 中的 ChatGPT 会话。

## 在现有 Edge 会话中分析已入库的论文

先将已登录 ChatGPT 的 Edge 通过官方 ChatGPT 扩展连接到 Codex 桌面端，并允许该扩展访问文件 URL。准备命令中的 `--allow-pdf-upload` 为本次上传提供明确授权。

```powershell
paperflow paper analyze arxiv:2504.16054 --edge-prepare --allow-pdf-upload --vault <Vault 路径>
```

命令返回 `awaiting-browser` 状态、`job_id`、`pdf_path`、`prompt_path` 和 `pdf_sha256`。Codex 在已连接的 Edge 中上传 `pdf_path` 指向的暂存副本，提交 `prompt_path` 中的提示词，等回复完成后确认网页显示的实际模型。

在暂存目录中保存 UTF-8 的结果文件。`job_id` 对应本次准备命令，`conversation_url` 是这次分析的 ChatGPT 会话地址，`model` 是网页实际显示的模型，`response` 是网页回复 JSON 的字符串。

```powershell
paperflow paper analyze arxiv:2504.16054 --edge-result <结果文件路径> --vault <Vault 路径>
```

提交结果后，PaperFlow 校验输入身份、JSON 和文本质量，再写入分析及模型信息。Edge 只接触暂存附件和提示词，论文库的写回由 PaperFlow 执行。已有登录态下，网页操作可以在后台完成。
同一 PDF、分析配置、提示词版本及模型已有完整结果时，PaperFlow 保留并复用该不可变记录，返回 `analysis_reused: true`。

## 使用独立 Edge 配置

通过 `--provider chatgpt-web` 直接分析时，PaperFlow 使用本机 Playwright 和独立 Edge 配置。

- 登录态位于 Vault 外的 `%LOCALAPPDATA%\PaperFlow\ChatGPTWeb`。
- 浏览器只由 PaperFlow 选择并上传 `.paperflow/runtime/staging/<run_id>/paper.pdf`。
- 原始 Vault 路径不会填入网页。
- 上传许可默认关闭，可随时在控制中心撤销。
- 模型按可配置强度顺序从当前账号可见菜单中选择，并记录实际网页标签。
- Vault 和独立 Zotero Core 都使用实际网页标签生成分析标识。同一份输入、同一分析配置和同一网页标签已有完整记录时，保留并复用该记录。
- 无法确认最强模型、出现验证码或页面结构变化时暂停，等待用户接管。
- 每次发送后只读取该轮新增的回复，首次分析和格式修复均有等待上限。JSON 格式错误最多请求修复一次。
- 回复通过 `paper-analysis.schema.json` 和 UTF-8 质量校验后才记录为就绪。超时或校验失败标记为失败。

上传论文前，用户仍应确认其有权将该 PDF 提供给第三方服务，并遵守对应账户、机构和论文许可要求。
