# macOS 安装

使用 Python 3.11 或更高版本、Obsidian Desktop 和 Zotero 9 或 10。当前开发构建的
`PaperFlow-Offline-Installer-<版本>.zip` 同时包含 Core wheel、两端插件和本指南。
下面的安装脚本、配套插件、首次设置向导及网页 AI 与 ReadPaper 功能均随开发预览提供。
使用正式版 v1.5.1 时，在已激活的虚拟环境中用 `python -m pip install ./paperflow-1.5.1-py3-none-any.whl`
安装发布页的 wheel，两个插件从同一发布页单独下载。[获取安装包](../getting-started.md#download-paperflow)
按构建附带的 `SHA256SUMS` 校验 ZIP，解压整个目录。Python 运行时与第三方依赖需要
另行准备。完全断网安装时，请提前准备与目标 Mac 的 CPU、Python 版本匹配的依赖 wheel。

## 安装 Core

已有 ReadPaper 资料库时，先按[换机恢复](move-workspace.md)复制资料。
在目标 Mac 的终端中设置库和安装包解压目录，创建本机专用 Python 环境。

```sh
vault="$HOME/Documents/ReadPaper"
bundle="$HOME/Downloads/PaperFlow-Offline-Installer-1.5.1"
python3 -m venv "$vault/.paperflow/.venv"
. "$vault/.paperflow/.venv/bin/activate"
sh "$bundle/install.sh" pip
paperflow --version
```

使用预下载的离线依赖时，在运行安装脚本前设置
`PIP_NO_INDEX=1` 和 `PIP_FIND_LINKS` 指向目标平台 wheel 目录并导出这两个变量。
从源码安装可在仓库中运行 `sh scripts/install.sh pip`。

## 连接 Obsidian 和 Zotero

1. 从包内 `clients/` 解压 `PaperFlow-Obsidian-<版本>.zip`，将
   `paperflow-automation` 放入目标库的 `.obsidian/plugins/`。更新已有插件前备份
   `.obsidian`，保留插件原有的 `data.json`。
2. 在 Obsidian 打开这个库，启用 PaperFlow Automation。从命令面板打开
   “PaperFlow：首次设置 / 初始化资料库”，选择上述环境的 `bin/python` 完整路径。
   已有 Workspace 会进入连接阶段。只有新库需要确认初始化预览。
3. 启动 Core，在 Zotero 的插件管理器选择“从文件安装插件”，安装包内
   `clients/PaperFlow-Zotero-<版本>.xpi`。在 Zotero 设置的 PaperFlow 页使用新 Core
   的本机地址和令牌配对，再检查连接。需要从 Obsidian 手工录入时，启用官方 Form Flow，
   并在 PaperFlow 向导中准备表单。
4. 按[换机恢复的核对步骤](move-workspace.md#核对同一篇论文)打开同一篇论文，检查 PDF、
   分析、私人笔记和 Zotero 条目。使用网页分析时，在日常 Edge 配置中连接一次 Zotero GPT Connector，以后沿用同一登录会话。[GPT Pro 与 Edge 配对](../web-analysis-exchange.md#首次连接-edge)
