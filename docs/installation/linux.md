# Linux installation

Install Python 3.11+ and download the PaperFlow 1.6.0 installer ZIP and checksums.
Verify and extract the bundle. [Download PaperFlow](../getting-started.md#download-paperflow)

From the extracted bundle, run `sh install.sh pip` in an activated virtual environment, or use
`sh install.sh pipx` / `sh install.sh uv` with the corresponding installed
tool. Python and third-party dependencies must be available for the target
platform. The `clients/` directory contains the matching Obsidian ZIP and
Zotero XPI. Use the [workspace transfer guide](move-workspace.md) for an
existing library, or use the Obsidian setup wizard for a new one.

The PaperFlow Automation Obsidian plugin requires Obsidian Desktop to be open;
it does not rely on system cron.
