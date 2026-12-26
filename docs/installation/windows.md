# Windows 安装

## 图形安装

从[正式发布页](https://github.com/threeyang3/PaperRead/releases/latest)下载对应版本的桌面安装包，并核对 SHA256SUMS。下面以 1.8.0 文件名为例，实际版本以已下载的安装包为准。已有库请先阅读[升级与回退步骤](../stability-1.8.md)。

准备 Obsidian Desktop 并至少启动一次 Zotero。首次安装请保持联网。安装器按平台自动下载并校验专用 Python 和 Git，存入当前用户的 PaperFlow 目录。以后打开客户端或再次安装时会复用。

1. 解压整个安装包。macOS 双击 **Install PaperFlow.app**，Windows 双击 **Install-PaperFlow.exe**。
2. 选择一个新建的文件夹，或选择已有的 Obsidian 论文库。安装器会安装独立 Core、两个 PaperFlow 插件，初始化论文库并开启 ReadPaper 自动同步。
3. 在 Obsidian 打开所选文件夹。若应用提示信任社区插件，请确认。重新打开 Zotero。首次使用时，进入 **工具 → 插件**，打开 **PaperFlow for Zotero** 开关。启用后会自动连接所选库，无需填写令牌。可在 **设置 → PaperFlow → 检查连接** 查看状态。

若重启后 Zotero 的插件列表仍未出现 PaperFlow，可在插件窗口齿轮菜单选择「从文件安装插件」，选安装包内的 `clients/PaperFlow-Zotero-1.8.0.xpi`，论文库绑定会自动生效。

正常安装无需终端、Core 地址或令牌。两端都可以在启动时唤起对应的本机 Core。更换 Zotero 要连接的论文库时，重新运行安装器并选择新目录。现有论文库保留笔记和插件设置，改动前会备份已有 Obsidian 配置。单独安装客户端或使用无 Vault 的独立 Core 仍支持手动配对。


## 手动安装（适用于 1.6.x）
- Workspace schema: 3
- Feed schema: 2

PaperFlow 的 Windows 发布物是
`PaperFlow-Offline-Installer-<version>.zip`。它包含 wheel、安装/卸载脚本、
模板和集成资源，但不包含 Python 运行时，因此不是免安装、完全自包含的
Portable 程序。安装前需要 Python 3.11+，并建议使用 `pipx` 或 `uv`。

### 下载 1.6.x 手动安装包

从 PaperRead 发布页下载同一版本的安装包和 `SHA256SUMS`。校验后解压，安装 Core 和 `clients/` 中的 Obsidian、Zotero 插件。1.6.0 包含网页 AI 回传、ReadPaper 自动同步和首次设置向导。[GitHub Releases](https://github.com/threeyang3/PaperRead/releases) · [安装步骤](#从安装包安装-core-和客户端)

### Obsidian 首次向导

安装新版 PaperFlow Obsidian 插件后，未初始化的资料库会自动打开首次向导。
已有资料库可通过命令面板“PaperFlow：首次设置 / 初始化资料库”或插件设置
中的“打开向导”进入。向导只针对当前打开的本地资料库。

1. 选择安装了支持向导功能的 PaperFlow Core 的 Python 可执行文件，点击“检测并预览”。
2. 确认目录、配置、模板、Bases 与入门页；点击“初始化当前资料库”。已有同名目标
   文件会阻止初始化，配置在写入前备份。已有 Workspace 会直接进入连接阶段。
3. 启动或检查 Core，复制令牌，在 Zotero 设置 → PaperFlow 中配对。
4. 安装并启用 Form Flow 后，点击“准备手动录入表单”；随后打开控制中心配置 AI，
   手动导入第一篇论文。新资料库暂不启用自动调度，也不调用 AI 或发布远端内容。
   向导会把录入脚本安装到 Form Flow 已配置的脚本目录，并按需重载 Form Flow。
   准备完成后，可从 Form Flow 打开“添加论文”表单。

两个插件不包含 Python/Core/AI 运行环境；缺少 Core 时向导提供安装指引。
旧版 Core 即使版本号相同，也可能缺少 `workspace onboard`，需要使用支持该功能的新版构建。
建议用独立 Python 环境安装 Core wheel，再在向导中选择该环境的 Python。
复用同版本号旧环境时需明确 `--force-reinstall`；新 wheel 不代表运行中的旧 Core
已更新，应先停止旧进程再升级。插件不包含 Python 和第三方依赖。

初始化先暂存并验证所有生成文件，再发布 Workspace 配置；遇到可捕获的写入异常
会清理未被用户修改的生成内容。断电或强制终止不保证自动回滚，残留冲突需要先
保留现场并核对备份。重复准备 Form Flow 时，自定义表单持续进入合并复核，
不会因旧状态记录而自动覆盖。

调试或脚本集成可使用只读命令 `paperflow workspace onboard --vault <path>`；
执行初始化需加 `--apply --confirm-digest <预览摘要>`。不要对已有库使用强制初始化。

## 从安装包安装 Core 和客户端

当前开发构建在压缩包根目录提供 `clients/`，包含同一构建的 Obsidian 插件 ZIP 与
Zotero XPI。已有资料库换机时见[恢复与重连步骤](move-workspace.md)。

1. 解压 `PaperFlow-Offline-Installer-<version>.zip`，不要只打开 ZIP 内文件。
2. 在解压目录运行以下一种命令：

```powershell
.\install.ps1 -Method pipx
.\install.ps1 -Method uv
.\install.ps1 -Method pip
```

脚本会定位包内 wheel、检查所选工具、验证安装退出码，并实际执行
`paperflow --version` 与 `paperflow --help`。`pipx`/`uv` 本身及 Python
依赖仍须事先可用；离线机器应预先安装这些运行工具。

如需库内独立环境，先在目标电脑创建并激活它，然后从解压目录安装。示例中
Python 3.11+ 已在 PATH 中。

```powershell
$vault = "D:\Notes\ReadPaper"
python -m venv "$vault\.paperflow\.venv"
& "$vault\.paperflow\.venv\Scripts\Activate.ps1"
.\install.ps1 -Method pip
```

解压所选构建的 Obsidian ZIP，保留 `paperflow-automation` 目录并放入
资料库的 `.obsidian/plugins/`。升级前备份 `.obsidian` 并保留插件
`data.json`。在 Zotero 的插件管理器中通过“从文件安装插件”选择所附 XPI。

也可以在安装 Core 后用命令行初始化一个新库。

```powershell
paperflow init --non-interactive --vault "E:\My PaperFlow Vault"
paperflow workspace info --vault "E:\My PaperFlow Vault"
```

## 源码开发安装

```powershell
git clone https://github.com/threeyang3/PaperRead
cd PaperRead
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev,quality]"
```

开发环境不是最终用户安装，也不要把项目仓库当作 Obsidian Vault。

## 升级已有 Workspace

先升级应用，再对目标 Vault 运行：

```powershell
paperflow --version
paperflow update workspace --vault "E:\My PaperFlow Vault"
paperflow doctor --vault "E:\My PaperFlow Vault"
```

迁移前会建立正式备份；不得手工批量改写 Raw、AI 或生成的论文记录。

## 可选：关闭 Obsidian 后继续调度

从当前 Vault 的虚拟环境执行，避免使用另一套 Python 注册启动路径：

```powershell
& "E:\Develop\ArxivLearn\.paperflow\.venv\Scripts\python.exe" -m paperflow.cli config set obsidian.scheduler_owner core --vault "E:\Develop\ArxivLearn"
& "E:\Develop\ArxivLearn\.paperflow\.venv\Scripts\python.exe" -m paperflow.cli zotero service autostart --apply --vault "E:\Develop\ArxivLearn"
```

该步骤注册当前用户的无窗口登录任务；以用户登录状态和已有 AI 登录凭据运行，
不注册 SYSTEM 服务。它直接监督 Core 进程，异常退出重试三次。注册不会立即
停止已有 Core；需要重启 Core 以加载新代码，或在下一次登录生效。
移机、移动 Vault 或更换虚拟环境后重新注册；旧路径的任务应先 `--remove`。
正式升级仍需先备份、校验发布物校验和，再升级应用和 Workspace。

### 管理订阅同步

Core 启动后，在 Windows 任务栏右下角点击 **PaperFlow** 托盘图标。
如果系统收起了图标，可以先打开任务栏的 **显示隐藏的图标** 菜单。
菜单显示同步状态和最近、下次同步时间，可暂停或恢复自动同步、调整间隔，
也可立即同步已启用的订阅。暂停从下一次自动调度起生效，正在进行的同步可继续完成。
重新启动 Core 后会保留调整。同步期间无须打开终端窗口。
右键菜单底部的 **退出 PaperFlow** 会停止本次运行的 Core 和后台同步，并移除托盘图标。
下次登录时，已注册的登录任务会照常启动 Core。
Obsidian 的 **PaperFlow 控制中心 → 自动化 → 指定订阅同步** 也会显示和修改同一套设置。

也可以在终端中查看状态、设置任意 1–1440 分钟间隔或立即同步：

~~~powershell
paperflow source schedule --vault "E:\Develop\ArxivLearn"
paperflow source schedule --pause --vault "E:\Develop\ArxivLearn"
paperflow source schedule --enable --interval 60 --vault "E:\Develop\ArxivLearn"
paperflow source schedule --sync-now --vault "E:\Develop\ArxivLearn"
~~~


撤销这一项只需：

```powershell
paperflow zotero service autostart --remove --vault "E:\Develop\ArxivLearn"
paperflow config set obsidian.scheduler_owner obsidian --vault "E:\Develop\ArxivLearn"
```

撤销登录任务不删除论文或用户数据，也不停止已经运行的 Core。
若回滚到尚不认识 `scheduler_owner` 的旧应用，先用新应用运行
`paperflow config unset obsidian.scheduler_owner --vault <vault>`，再降级；
这样旧配置模型不会因为新选项而拒绝启动。

## 回滚与卸载

卸载应用：

```powershell
.\uninstall.ps1 -Method pipx
# 也可选择 uv 或 pip
```

卸载脚本只卸载 PaperFlow Python 包，不删除 Vault。Workspace 回滚恢复正式
备份覆盖范围内的文件，不会删除备份后新增的用户文件；迁移产生的可重建
Derived 文件可能保留，可随后用 health/cleanup 流程处理。
