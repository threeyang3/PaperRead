# Getting started

## 图形安装

下载 [PaperFlow-Offline-Installer-1.8.0.zip](https://github.com/threeyang3/PaperRead/releases/download/v1.8.0/PaperFlow-Offline-Installer-1.8.0.zip) 和 [SHA256SUMS](https://github.com/threeyang3/PaperRead/releases/download/v1.8.0/SHA256SUMS)。[校验安装包](#download-paperflow)后再解压。已有库请先读[升级和回退步骤](stability-1.8.md)。

使用已有的 MCP 服务时，无需安装服务器。自行部署时另取 [PaperFlow-Server-1.8.0.zip](https://github.com/threeyang3/PaperRead/releases/download/v1.8.0/PaperFlow-Server-1.8.0.zip)，解压后按包内的 `mcp-server/README.md` 和 `cloud-worker/README.md` 配置。桌面安装器只在本机配置阅读环境，不会部署 MCP 或授予网页 AI 写入权限。[网页 AI 与公开记录](stability-1.8.md#网页-ai-与公开记录)

macOS 安装器同时准备 Edge 阅读助手和本机连接程序。首次使用按论文续聊时，在 Edge 的扩展管理中加载安装好的目录，再在 Zotero 启用 ChatGPT 论文模式。[首次设置步骤](web-analysis-exchange.md#mac-按论文切换-chatgpt-对话)

准备 Obsidian Desktop 并至少启动一次 Zotero。首次安装请保持联网。安装器按平台自动下载并校验专用 Python 和 Git，存入当前用户的 PaperFlow 目录。以后打开客户端或再次安装时会复用。

1. 解压整个桌面安装包。macOS 双击 **Install PaperFlow.app**，Windows 双击 **Install-PaperFlow.exe**，Linux 运行 **Install-PaperFlow.sh**。
2. 选择一个新建的文件夹，或选择已有的 Obsidian 论文库。安装器会安装独立 Core、两个 PaperFlow 插件，初始化论文库并开启 ReadPaper 自动同步。
3. 在 Obsidian 打开所选文件夹。若应用提示信任社区插件，请确认。重新打开 Zotero。首次使用时，进入 **工具 → 插件**，打开 **PaperFlow for Zotero** 开关。启用后会自动连接所选库，无需填写令牌。可在 **设置 → PaperFlow → 检查连接** 查看状态。

若重启后 Zotero 的插件列表仍未出现 PaperFlow，可在插件窗口齿轮菜单选择「从文件安装插件」，选安装包内的 `clients/PaperFlow-Zotero-1.8.0.xpi`，论文库绑定会自动生效。

正常安装无需终端、Core 地址或令牌。两端都可以在启动时唤起对应的本机 Core。更换 Zotero 要连接的论文库时，重新运行安装器并选择新目录。现有论文库保留笔记和插件设置，改动前会备份已有 Obsidian 配置。单独安装客户端或使用无 Vault 的独立 Core 仍支持手动配对。


Use the ordered [documentation map](README.md) for the full set of current
guides. For a complete Chinese walkthrough for both end users and project
maintainers, see [PaperFlow 用户与维护者指南](维护者与用户指南.md).

## Download PaperFlow

在下载目录打开终端，按下表计算 SHA-256。将输出的 64 位十六进制摘要与 [SHA256SUMS](https://github.com/threeyang3/PaperRead/releases/download/v1.8.0/SHA256SUMS) 中**同名文件**的摘要逐位核对，忽略大小写。若不一致，停止安装。校验服务器包时将命令中的文件名换成 `PaperFlow-Server-1.8.0.zip`。

| 系统 | 校验命令 |
|---|---|
| Windows PowerShell | `(Get-FileHash -Algorithm SHA256 .\PaperFlow-Offline-Installer-1.8.0.zip).Hash` |
| macOS | `shasum -a 256 PaperFlow-Offline-Installer-1.8.0.zip` |
| Linux | `sha256sum PaperFlow-Offline-Installer-1.8.0.zip` |

[PaperFlow 1.8.0](https://github.com/threeyang3/PaperRead/releases/tag/v1.8.0) · [Windows](installation/windows.md) · [macOS](installation/macos.md) · [Linux](installation/linux.md)

## Initialize a Vault

The desktop installer initializes the selected directory. Open it as a vault in
Obsidian and restart Zotero. On first use, turn on **PaperFlow for Zotero** under
**Tools → Plugins**. It connects to the selected vault automatically. If you
installed Core manually, you can use the CLI.

```powershell
$vault = "D:/Obsidian/MyResearch"
paperflow init --vault $vault --non-interactive
paperflow doctor --vault $vault
paperflow paper add "https://arxiv.org/abs/2504.16054" --vault $vault
paperflow paper inspect "arxiv:2504.16054" --vault $vault
```

The same commands work when the shell's current directory is not inside the
Vault because `--vault` is explicit. `paper inspect` returns JSON for Raw, PDF
and SHA-256, extracted text, AI record/Markdown, Paper Hub, User Note, Review,
Annotation count, manual-review reasons, and the latest import job.

After a normal import, Obsidian contains the Paper Hub, versioned PDF, AI
Analysis (unless `--no-ai` was selected), and an independent User Note. To
import without calling an AI provider:

```powershell
paperflow paper add "https://arxiv.org/abs/2504.16054" --no-ai --vault $vault
```

If AI fails after the PDF and text stages, inspect reports a retryable failure.
Fix the provider and run `paperflow paper analyze <paper_uid> --vault $vault`;
the existing PDF and extracted text are reused.

Form Flow saves an explicitly submitted note to the paper's independent User
Note before duplicate-system-work detection or AI execution. Retrying the same
`request_id` does not append it again; a new request for the same paper may
append another note without replacing existing prose.

Choose the primary reading front end after initialization:

- Zotero 9+: install the Zotero XPI from your PaperRead build, start the loopback Core,
  pair once, and use Zotero for bibliographic data, PDFs, and Reader annotations.
- Obsidian: enable PaperFlow Automation and Form Flow, then use the Control
  Center, Bases, and native/PDF++ reading workspace.

Both can run together. Obsidian remains the primary AI/User-note projection;
Zotero Reader annotations remain the editable annotation truth.

To reuse a reading archive, open **ReadPaper repository and other providers** in the
Control Center. Select a local checkout, open its catalog, then add an archived
PDF or import a prepared result for that paper. A browser producer can run on
another computer. [Archive guide](readpaper.md) · [Web result protocol](web-analysis-exchange.md)

Initialization asks for timezone, language, research profile, AI provider and
model, path layout, Form Flow, Bases, Obsidian automation, Public Feed, PDF
downloads, and AI fallback. Non-interactive initialization accepts a validated
configuration overlay.

PaperFlow never translates the original paper text merely because Obsidian is
Chinese. It localizes application UI and generated explanatory sections.
When a local PDF contains recognizable `Figure`/`Fig.` captions, import also
builds a local visual guide that prioritizes architecture and overview figures.
Template v6 adaptively selects traceable figures grouped into architecture/method,
experiments/results, and task/hardware sections, with 12 only as a safety
ceiling. Captions stay in the original
language and collapse by default; every figure links back to its PDF page.

New public analyses are stored in ReadPaper. For historical Feed subscriptions
using ArXiv-data, the existing commands still apply. [Current archive and indexes](readpaper.md)

```powershell
paperflow source add https://github.com/threeyang3/ArXiv-data.git --name arxiv-data
paperflow source inspect arxiv-data
paperflow source sync arxiv-data --dry-run
paperflow source sync arxiv-data
```
