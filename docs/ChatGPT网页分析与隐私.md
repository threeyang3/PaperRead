# ChatGPT 网页分析与隐私

`chatgpt-web` 与 OpenAI API 是两个独立 Provider。PaperFlow 使用本机 Playwright 和 Microsoft Edge，不读取或保存账号密码。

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
