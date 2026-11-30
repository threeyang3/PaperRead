# 2026-11-30 本地阅读与换机验收

## 读取已有论文档案

- 从公开论文档案检出 `db8edb18eb966f9050a52e2db344863e10c1c627`。日常 Vault 的目录列出 5 篇论文、10 个精读或讨论入口、1 份归档 PDF。另 4 篇按原档案显示为 `link-only`。再次同步返回 `changed=false`。[当次档案目录](https://github.com/threeyang3/ReadPaper/blob/db8edb18eb966f9050a52e2db344863e10c1c627/catalog.json)
- 原始归档论文 `arxiv:2503.03726v2` 在独立 Workspace 离线导入。阅读库中的 v2 PDF 与档案的 SHA-256 均为 `bef03adb3292970aa7a0896199b8dca6f5772b5d9d690bd432ed619ef3d3d087`，再次导入复用同一份 PDF。
- π0.5 当时在日常 Vault 内。上述公共目录快照没有该论文的条目。

## 跨电脑交接网页结果

- 日常 Edge 此前实际提交过 π0.5 的 PDF，返回模型 `gpt-6-2-thinking`。本轮将这份真实回复连同当时的模型、时间和 PDF 哈希封装为 `paperflow.web-analysis.v1`，放在临时本地 ReadPaper 目录。另一套 Workspace 使用 `readpaper import-analysis` 导入，首次产生不可变记录，第二次复用。六个章节、两个客户端的 Markdown 和模型名均核对通过。原始 PDF、回复和日常论文文件的哈希保持一致。[首次网页上传与日常库写回](windows-full-workflow-2026-11-29.md#2026-11-30-日常库-edge-写回验收)
- ChatGPT、Gemini 和 DeepSeek 共用回包契约。自动化测试用构造的网页结果覆盖三个来源、坏回包、跨库读取、重复导入和修订历史。隐藏的应用内浏览器实际访问了两站。Gemini 的上传菜单禁用附件并要求登录，DeepSeek 跳转到登录页。这两次检查未发送论文。GPT Pro 对公共档案的联网提交也无本轮实测记录。

## 客户端和安装

- Windows 上的 Zotero 10.0.8 使用独立 Profile，通过原生 AddonManager 加载此次 XPI。阅读菜单分析后自动附加 Markdown，重复操作复用附件。PDF、标注镜像、反向导入和 Core 重启后续期均完成。
- 在有中文及空格的新目录恢复一套含论文、AI 和私人笔记的 Workspace。新安装的 Core 与两端插件使用同一构建。重新配对后核对了 PDF、Raw、AI、Paper Hub、私人笔记及 Zotero Markdown 的模型名。该迁移样本的分析来自测试模型。
- macOS 的命令行安装与插件逻辑已通过跨平台 CI。此次开发预览新增 `mac-native-reading` 检查，在托管 Mac 上使用 Windows 构建的同一份安装包，核对 Zotero 生成的 PDF、Markdown、模型名，以及 Obsidian 打开的同一条目。运行结果见该提交的 Build 检查。这项检查使用测试论文和固定模型。[开发预览与运行记录](https://github.com/threeyang3/PaperRead/pull/23/checks)
- 首次原生运行在 macOS 的 Zotero 10.0.8 中完成分析、Markdown 附件复用、PDF 校验、标注镜像和 Core 重启续期。Obsidian 1.15.1 打开了测试库，随后验收程序调用未注册的 `reload` 命令而中止。后续运行可在上方 PR 中按提交查阅。[首次原生日志](https://github.com/threeyang3/PaperRead/actions/runs/46455703995/job/141979254989)
- 日常 Windows Zotero 的旧插件仍启用。新的同版本候选 XPI 在独立 Profile 内通过原生加载、附件和续期检查。
- 从日常库的正式入口后台启动 Core，使用 Zotero 插件所调用的本机 Markdown 接口取回 π0.5，HTTP 状态为 200。响应与 `zotero render-ai --dry-run` 的 SHA-256 均为 `a6fd5aab0db6973227e0a71fe01f576dac08822a6bda32242f44caa394d25fa9`。模型为 `gpt-6-2-thinking`，六个章节与 Edge 原始回复相符。七月的旧 Markdown 缺少渲染时的校验记录，已原样保留。此次复核未替换日常 Zotero 条目的已存附件。
