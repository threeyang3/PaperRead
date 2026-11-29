# Zotero 写入测试边界

真实主 Profile 未被用于写入测试。2026-07-28 已在
`E:\PaperRead\var\zotero-dev-profile` 隔离 Profile 中，通过 Zotero 公开对象 API
创建/复用 Collection 与测试条目、导入 PDF/Markdown 附件并同步 Reader 标注；
全过程没有访问 `zotero.sqlite`。

Zotero 9.0.6 的正式发行版会识别源码 proxy 文件，但不会像开发版一样自动启用未打包
的源码扩展；这不是 PaperFlow 的运行时错误。可复现的隔离测试入口是：

```powershell
python scripts/build_release.py
.\scripts\zotero-e2e.ps1 -Reset -Launch
```

脚本默认在仓库 `var` 下创建独立 Profile，并把 Zotero 的数据目录限定为该 Profile 下的
`zotero-data`。使用 `-Launch` 时，脚本会无窗口启动 Zotero，通过原生附加组件管理器安装
待测 XPI，启动隔离 Core，验证配对、Zotero 导入和 Mock 分析、PDF 哈希、Markdown 去重、Reader
标注镜像、Core URL 论文反向导入，以及 Core 重启后的自动续期。日志和结果 JSON 保存在
本轮 Profile 中。使用 `-XpiPath` 可指定某个预览包，使用 `-PythonPath` 可选择已安装
PaperFlow 的 Python，使用 `-ZoteroPath` 可指定 Zotero。自定义 Profile 必须位于 `var` 内，
且 `-Reset` 只清理此验收脚本创建的 Profile。

浏览器中的 Zotero Connector 仍可将 arXiv 页面保存到 Zotero。上面的验收入口覆盖 Zotero
桌面插件及其 Core 联动。

执行真实迁移前，应启动独立测试 Profile，运行 `detect`、迁移 `plan` 和 dry-run，确认
备份与回滚清单后，再通过 Zotero 插件显式执行。插件返回的 item、attachment 和
collection keys 交给 `zotero migrate apply` 只写入 PaperFlow mapping；回滚只撤销本轮
新增的 membership/测试对象，不删除迁移前已有数据或原 Vault PDF。

本机 Zotero 为 9.0.6。早期隔离实验曾因旧 XPI 清单/ZIP 路径问题显示通用“不兼容”
提示；该结论已被后续 1.5.0 构建取代。2026-07-28 的 π0.5 闭环结果：

- `PaperFlow` Collection 创建/复用成功；
- bibliographic item `8XL74URF`、PDF `JV46V7IT` 与 AI Markdown
  `I7N92IGU` 已创建并写入同一 mapping；
- PDF SHA-256 校验状态为 `sha256-verified`；
- 分析进入 Core 作业流水线，Zotero AI Markdown 与 Obsidian 主投影均存在；
- Reader 标注 `HQQVWNGR` 已镜像原文、评论、页码、颜色和位置；
- 首次配对后，隔离 Zotero 可在 Core 重启时自动续期 session；
- PaperFlow 1.5.0 与可选的 Obsidian Notepad for Zotero
  1.0.0-beta.19 均在该 Profile 中 active。

主 Profile 的脱敏检测只确认插件安装/启用，没有执行 Collection、条目、附件或
Reader 写入。不得通过修改 `extensions.json`、直接复制 XPI 到主 Profile 或触碰
主数据目录来绕过安装流程。
