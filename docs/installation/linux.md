# Linux installation

Download [PaperFlow-Offline-Installer-1.8.0.zip](https://github.com/threeyang3/PaperRead/releases/download/v1.8.0/PaperFlow-Offline-Installer-1.8.0.zip) and [SHA256SUMS](https://github.com/threeyang3/PaperRead/releases/download/v1.8.0/SHA256SUMS). [Verify the archive](../getting-started.md#download-paperflow), extract it and open **Install-PaperFlow.sh** on a 64-bit glibc desktop (x86-64 or ARM64). Select the Vault once. The installer downloads verified Python and Git into your user data directory. Have Obsidian Desktop installed and start Zotero once first.

## Manual installation with Python

Install Python 3.11+ and download the PaperFlow installer ZIP and checksums.
Verify and extract the bundle. [Download PaperFlow](../getting-started.md#download-paperflow)

From the extracted bundle, run `sh install.sh pip` in an activated virtual environment, or use
`sh install.sh pipx` / `sh install.sh uv` with the corresponding installed
tool. Python and third-party dependencies must be available for the target
platform. The `clients/` directory contains the matching Obsidian ZIP and
Zotero XPI. Use the [workspace transfer guide](move-workspace.md) for an
existing library, or use the Obsidian setup wizard for a new one.

The PaperFlow Automation Obsidian plugin requires Obsidian Desktop to be open;
it does not rely on system cron.
