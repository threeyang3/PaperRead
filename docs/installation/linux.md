# Linux installation

Install Python 3.11+. For the published v1.5.1 release, download the project's
wheel, Obsidian ZIP, and Zotero XPI, then run
`python -m pip install ./paperflow-1.5.1-py3-none-any.whl` in an activated
virtual environment. For web AI exchange and ReadPaper integration, download
and extract the complete development preview bundle. [Download PaperFlow](../getting-started.md#download-paperflow)

From the extracted preview, run `sh install.sh pip` in an activated virtual environment, or use
`sh install.sh pipx` / `sh install.sh uv` with the corresponding installed
tool. Python and third-party dependencies must be available for the target
platform. The `clients/` directory contains the matching Obsidian ZIP and
Zotero XPI. Use the [workspace transfer guide](move-workspace.md) for an
existing library, or use the Obsidian setup wizard for a new one.

The PaperFlow Automation Obsidian plugin requires Obsidian Desktop to be open;
it does not rely on system cron.
