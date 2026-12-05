# PaperFlow 1.7.2 本地发布验收

2026 年 12 月 5 日在 Apple Silicon Mac 上构建桌面安装 ZIP、Core wheel、源码包、Obsidian 插件、Zotero XPI、模板库和更新元数据。同一构建提供 14 个发布附件，包括 SHA256SUMS。

| 检查 | 本地结果 |
| --- | --- |
| 安装包 | 从 ZIP 解压并用安装脚本在空虚拟环境安装。切到包外运行命令行，返回 1.7.2。macOS 应用资源和 ZIP 顶层所附的 Core wheel、Zotero XPI 和 Obsidian 插件分别逐字节一致。 |
| 论文库初始化 | 使用包内 Core 的桌面安装入口，在临时目录初始化新库并连接 Core，检查两个客户端插件与 Zotero 配置绑定。ReadPaper 使用本地测试 Git 上游。 |
| 原生 Zotero | 在无窗口的 Zotero 10.0.9 临时配置安装包内 XPI，验证 PDF、标注、Markdown 归档、工作区完整性和 Core 重启后的会话续连。系统沙盒阻止测试进程访问 WindowServer。 |
| 回归 | Python 491 项通过，5 项 Windows 专属测试跳过。9 套 JavaScript 集成测试和 Go 安装器测试通过。总覆盖率 76.24%，关键模块覆盖率门槛、版本、格式及类型检查均通过。 |
| 依赖 | 对 Python 3.13 发布锁文件运行 pip-audit，未报告已知漏洞。 |

本次采用非交互安装入口。macOS 的目录选择对话框、Windows 和 Linux 桌面安装界面未在此次发布中实机操作。合并前使用日常 HIL-SERL 论文完成的网页追问、正式 Papers 归档与焦点监测，见[日常 Zotero 验收记录](macos-zotero-connector-entry-2026-12-05.md#后台启动与更新窗口)。
