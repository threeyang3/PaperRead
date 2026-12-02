# 将已有 ReadPaper 资料库移到另一台电脑

适用于已有 `.paperflow/workspace.yaml` 的 Obsidian Vault。应用代码、Vault 和 Zotero
资料库各有自己的安装或恢复入口。目标是让两个客户端重新连接同一个本机 Core，
继续使用原论文 UID、PDF 版本、AI 记录和私人笔记。

## 从旧电脑复制资料

1. 记下要核对的一篇论文 UID。在源库运行
   `paperflow paper inspect <UID> --vault "<旧库>"`，保存 PDF SHA-256、模型和笔记路径。
   等待正在分析或写入的任务结束，关闭阅读客户端并停止源库 Core 后做完整私有备份。
2. 将 Vault 的阅读目录、附件、模板、`.paperflow/data`、`.paperflow/workspace.yaml`、
   自定义资源和 Obsidian 配置复制到目标机。保留上层目录关系、Unicode 文件名与隐藏文件。
   `.paperflow/state` 中的任务历史等持久数据可以保留；将本机的
   `zotero-core-session.json`、`zotero-pairings.json` 留在源机。
   旧机的 `.paperflow/.venv`、`.paperflow/runtime` 与浏览器配置留在源机。
   `workspace.local.yaml` 中逐项核对私有设置、命令和本机路径。
3. 在目标机使用 Zotero 自身的同步或备份恢复原 Zotero Library 和附件，保留条目键。
   PaperFlow 镜像保存在 Vault；原始 Zotero 条目、Reader 标注和本地附件以 Zotero
   资料库为准。保留原机完整备份直至两端核对完毕。

## 在目标机重连

- 按[Windows 安装](windows.md)或 [macOS 安装](macos.md)使用同一构建包里的 Core 和两个插件。
  升级原有 Obsidian 插件前备份 `.obsidian`，保留自定义的插件设置。
- 在 Obsidian 打开目标 Vault。首次设置向导选用新机安装了 PaperFlow 的 Python；
  Windows 库内环境通常为 `.paperflow/.venv/Scripts/python.exe`，macOS 为
  `.paperflow/.venv/bin/python`。已有 Workspace 会直接进入连接阶段。
- 从向导启动新 Core，复制本次配对令牌；在 Zotero 设置的 PaperFlow 页连接、配对并检查。
  登录网页 AI 时使用新机浏览器。原机注册过的 Windows 登录任务只在需要后台调度时于
  新机重新注册。

## 核对同一篇论文

```text
paperflow workspace onboard --vault "<新库>"
paperflow migrate verify-workspace-v3 --vault "<新库>"
paperflow paper inspect <UID> --vault "<新库>"
paperflow zotero service status --vault "<新库>"
```

已有库的 onboarding 预览应返回 `status=ready` 和空 `changes`。对比新旧
`paper inspect` 的 PDF SHA-256，按报告的相对路径打开 Paper Hub、AI 分析和私人笔记；
核对分析中的模型名。在 Zotero 打开同一条目和 PDF，检查原有标注。
如使用 Obsidian 标注镜像，可在 Zotero 的 PaperFlow 菜单同步所选条目标注。
本机阅读与两端配对均可在订阅和发布关闭时使用。
