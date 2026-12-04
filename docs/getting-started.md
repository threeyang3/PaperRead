# Getting started

## 图形安装（1.7.0 本地预览）

准备 Obsidian Desktop 并至少启动一次 Zotero。首次安装请保持联网。安装器按平台自动下载并校验专用 Python 和 Git，存入当前用户的 PaperFlow 目录。以后打开客户端或再次安装时会复用。

1. 解压整个安装包。macOS 双击 **Install PaperFlow.app**，Windows 双击 **Install-PaperFlow.exe**。
2. 选择一个新建的文件夹，或选择已有的 Obsidian 论文库。安装器会安装独立 Core、两个 PaperFlow 插件，初始化论文库并开启 ReadPaper 自动同步。
3. 在 Obsidian 打开所选文件夹。若应用提示信任社区插件，请确认。重新打开 Zotero；首次安装如显示 PaperFlow 已停用，在 **工具 → 插件** 启用一次。随后可在 **设置 → PaperFlow → 检查连接** 查看状态。

若重启后 Zotero 的插件列表仍未出现 PaperFlow，可在插件窗口齿轮菜单选择「从文件安装插件」，选安装包内的 `clients/PaperFlow-Zotero-1.7.0.xpi`，论文库绑定会自动生效。

正常安装无需终端、Core 地址或令牌。两端都可以在启动时唤起对应的本机 Core。更换 Zotero 要连接的论文库时，重新运行安装器并选择新目录。现有论文库保留笔记和插件设置，改动前会备份已有 Obsidian 配置。单独安装客户端或使用无 Vault 的独立 Core 仍支持手动配对。


Use the ordered [documentation map](README.md) for the full set of current
guides. For a complete Chinese walkthrough for both end users and project
maintainers, see [PaperFlow 用户与维护者指南](维护者与用户指南.md).

## Download PaperFlow

Download `PaperFlow-Offline-Installer-1.6.0.zip` and `SHA256SUMS` from the
PaperFlow 1.6.0 release. Verify the ZIP against its checksum, then extract the
whole bundle. Install Core from the wheel beside the installer script and
the matching Obsidian and Zotero plugins from `clients/`.
[GitHub Releases](https://github.com/threeyang3/PaperRead/releases) · [Windows](installation/windows.md) · [macOS](installation/macos.md) · [Linux](installation/linux.md)

## Initialize a Vault

PaperFlow 1.6.0 supports initialization from Obsidian's PaperFlow
first-run wizard. Install Python/Core separately, open the intended Vault, enable
the plugin, review its initialization preview, and follow the connection step.
New Vaults leave automation disabled. The frontend plugins do not bundle the
runtime. See [Windows installation](installation/windows.md) for setup and scope.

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
