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
- macOS 的命令行安装与插件逻辑由跨平台 CI 验证。Mac 上 Obsidian 和 Zotero 的原生窗口操作仍缺少实体设备验收。日常 Windows Zotero 的旧插件仍启用，新的同版本候选 XPI 通过隔离 Profile 的原生加载验收。
