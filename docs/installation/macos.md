# macOS 安装

## 图形安装

下载 [PaperFlow-Offline-Installer-1.8.0.zip](https://github.com/threeyang3/PaperRead/releases/download/v1.8.0/PaperFlow-Offline-Installer-1.8.0.zip) 和 [SHA256SUMS](https://github.com/threeyang3/PaperRead/releases/download/v1.8.0/SHA256SUMS)，按[校验说明](../getting-started.md#download-paperflow)核对摘要。已有库请先阅读[升级与回退步骤](../stability-1.8.md)。

macOS 安装器同时准备 Edge 阅读助手和本机连接程序。首次使用按论文续聊时，在 Edge 的扩展管理中加载安装好的目录，再在 Zotero 启用 ChatGPT 论文模式。[首次设置步骤](../web-analysis-exchange.md#mac-按论文切换-chatgpt-对话)

准备 Obsidian Desktop 并至少启动一次 Zotero。首次安装请保持联网。安装器按平台自动下载并校验专用 Python 和 Git，存入当前用户的 PaperFlow 目录。以后打开客户端或再次安装时会复用。

1. 解压整个安装包，双击 **Install PaperFlow.app**。
2. 选择一个新建的文件夹，或选择已有的 Obsidian 论文库。安装器会安装独立 Core、两个 PaperFlow 插件，初始化论文库并开启 ReadPaper 自动同步。
3. 在 Obsidian 打开所选文件夹。若应用提示信任社区插件，请确认。重新打开 Zotero。首次使用时，进入 **工具 → 插件**，打开 **PaperFlow for Zotero** 开关。启用后会自动连接所选库，无需填写令牌。可在 **设置 → PaperFlow → 检查连接** 查看状态。

若重启后 Zotero 的插件列表仍未出现 PaperFlow，可在插件窗口齿轮菜单选择「从文件安装插件」，选安装包内的 `clients/PaperFlow-Zotero-1.8.0.xpi`，论文库绑定会自动生效。

正常安装无需终端、Core 地址或令牌。两端都可以在启动时唤起对应的本机 Core。更换 Zotero 要连接的论文库时，重新运行安装器并选择新目录。现有论文库保留笔记和插件设置，改动前会备份已有 Obsidian 配置。单独安装客户端或使用无 Vault 的独立 Core 仍支持手动配对。

## 已安装论文库的断线恢复

在已配置的 Mac 上升级后，安装器会接管当前论文库的 Core。Core 意外退出时，后台进程启动替代实例，已打开的 Zotero 会读取新会话。GPT Pro 在断线期间收到的回复保留在阅读侧栏历史中，恢复后会自动补入对应章节和讨论日志。已开启 ReadPaper 自动发布的库会继续同步。主动停止 Core 会同时停止自动恢复，下次通过客户端启动时恢复生效。

## 手动安装 Core 和客户端

使用 Python 3.11 或更高版本、Obsidian Desktop 和 Zotero 9 或 10。下载
`PaperFlow-Offline-Installer-1.8.0.zip`，其中包含 Core wheel、两个客户端插件与安装脚本。[获取安装包](../getting-started.md#download-paperflow)
按构建附带的 `SHA256SUMS` 校验 ZIP，解压整个目录。Python 运行时与第三方依赖需要
另行准备。完全断网安装时，请提前准备与目标 Mac 的 CPU、Python 版本匹配的依赖 wheel。

## 安装 Core

已有 ReadPaper 资料库时，先按[换机恢复](move-workspace.md)复制资料。
在目标 Mac 的终端中设置库和安装包解压目录，创建本机专用 Python 环境。

```sh
vault="$HOME/Documents/ReadPaper"
bundle="$HOME/Downloads/PaperFlow-Offline-Installer-1.8.0"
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
