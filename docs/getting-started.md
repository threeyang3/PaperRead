# Getting started

Use the ordered [documentation map](README.md) for the full set of current
guides. For a complete Chinese walkthrough for both end users and project
maintainers, see [PaperFlow 用户与维护者指南](维护者与用户指南.md).

## Download PaperFlow

- For a published version, download `PaperFlow-Offline-Installer-<version>.zip`
  and `SHA256SUMS` from the same PaperRead release. The published v1.5.1
  release provides the Obsidian ZIP and Zotero XPI as separate assets.
  [GitHub Releases](https://github.com/threeyang3/PaperRead/releases)
- For the web AI result exchange and ReadPaper development preview, sign in to
  GitHub and open the successful **CI** run for the preview revision. Download
  **paperflow-release-dist** under **Artifacts**. Older previews and manual
  **Build** runs use **paperflow-dist**. Extract it to find the installer ZIP
  and `SHA256SUMS`. The preview and a published release can share a version
  number. [Preview changes](https://github.com/threeyang3/PaperRead/pull/23) · [CI runs](https://github.com/threeyang3/PaperRead/actions/workflows/ci.yml) · [Build runs](https://github.com/threeyang3/PaperRead/actions/workflows/build.yml)

Verify the installer ZIP against its checksum, then extract it. Install Core
from the wheel beside the installer script. The preview includes matching
Obsidian and Zotero packages in `clients/`. Choose the instructions for your
platform. [Windows](installation/windows.md) · [macOS](installation/macos.md) · [Linux](installation/linux.md)

## Initialize a Vault

The development preview also supports initialization from Obsidian's PaperFlow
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
