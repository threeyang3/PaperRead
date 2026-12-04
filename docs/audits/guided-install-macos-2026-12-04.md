# macOS 图形安装包验收 · 2026-12-04

本地 1.7.0 预览构建，Apple Silicon。测试在临时 HOME、Zotero 配置和含中文、空格的论文库路径中执行。文件选择器由测试直接传入选定目录，桌面应用保持后台。

| 检查 | 观察结果 |
| --- | --- |
| Mac 安装包 | 单独移动解压出的 .app 后，从其 Resources 运行安装入口，能创建独立 Python 环境，并安装包内的 wheel、Obsidian 插件和 Zotero XPI。 |
| 已有文件和重试 | 原有 Markdown 和 Obsidian 社区插件列表保留，安装前生成配置备份。再次运行保留了自定义插件设置，并复用了同一个 Core 进程。 |
| ReadPaper | 将公共远端地址在临时测试环境映射到本机 ReadPaper 仓库，以独立浅克隆测试首次接入。快照含 43 条目录记录，后台成功导入 1 篇有归档 PDF 的论文。 |
| Zotero 自动连接 | 使用包内 bootstrap 和 Core client，通过 Node 适配 Zotero 文件和子进程接口，实际请求本机 Core 受保护的 jobs 接口。停止 Core 后，用插件启动路径重新唤起 Core，新实例和新令牌均能通过验证。 |
| 同时启动 | 两个客户端启动命令并发访问同一临时库，得到同一地址和一个已认证的运行实例。 |
| 回归 | 482 项 Python 测试通过，5 项跳过。9 个 JavaScript 集成套件通过。安装包校验和一致。 |

本次覆盖实际安装文件、后台进程与 HTTP 连接。系统目录选择器、Gatekeeper、Zotero 原生首次启用界面以及 Windows 双击流程尚待桌面验收。Zotero 默认配置的插件清单仅读取，本次安装没有写入日常库。

## 安装器自动准备 Python 和 Git

在单独的临时 HOME 和 Zotero 配置中，从安装包提取并移动 .app，给启动器传入与文件选择器相同的目标目录。安装器和重启后的 Core 继承一个空的程序搜索路径。首次安装从固定上游发行地址下载 CPython 3.13.18 和便携 Git 2.56.1，并按包内的 SHA-256 校验。首次 Python 依赖安装使用空的 pip 缓存。

- 无需管理员权限或系统 Python、Git，完成独立 Core 和两个客户端安装。专用 Git 通过 HTTPS 从 GitHub 克隆 ReadPaper，后台成功同步 1 篇带 PDF 的归档论文。
- 重复安装复用了相同的两个工具目录和已运行的 Core，安装日志没有再次下载工具。原有笔记和 Obsidian 自定义插件设置保留。
- 停止临时 Core 并清掉同步状态后，用包内 Zotero 插件的启动路径重新拉起 Core。再次请求受保护接口成功，后台重新执行的 Git 拉取显示已是最新。
- 此轮 483 项 Python 测试通过，5 项跳过，9 个 JavaScript 集成套件通过。Go 下载完整性测试与静态检查通过。
- Windows 包检查了 x64 GUI 程序头、发行归档 SHA-256，以及 Python、venv、Git 和 HTTPS 助手的实际归档位置。Windows、Linux 桌面首次安装和系统信任提示尚待实机验收。
