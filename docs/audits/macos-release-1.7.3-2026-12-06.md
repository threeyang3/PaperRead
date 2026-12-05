# PaperFlow 1.7.3 安装与发布验收

2026 年 12 月 6 日在 Apple Silicon Mac 上完成本地验收。

- 解压桌面安装 ZIP，用包内 macOS 启动器的 `--vault` 参数选定一个带中文和空格的临时库。启动器复用了已安装的专用 Python、Git 和本地依赖缓存，创建了新的 1.7.3 运行环境。验证了 Core 健康检查、论文库初始化、Obsidian 插件版本和隔离 Zotero 配置中的 XPI。macOS 应用内的 wheel 与两个插件分别与独立附件逐字节一致。
- 初装的测试库默认关闭追问公开发布。启用后，从 Zotero 插件使用的、会话认证的 Core HTTP 入口投递一条测试追问。由运行中的 Core 定时任务建档，写入精读、讨论日志和两份索引，并推送到隔离 Git 上游的 main。索引与源笔记均包含一次原答，发布后队列为零。实际公开阅览室的 HIL-SERL 验证另见[自动发布实测](macos-readpaper-publication-2026-12-06.md)。
- 完整 Python 套件 494 项通过，5 项平台专属测试跳过，覆盖率 76.43%，关键模块覆盖率通过。9 套 JavaScript 集成测试、Go 安装器测试、项目配置的 Ruff 检查和 mypy 均通过。
- 发布工具依赖锁定的 filelock 已升级到 4.3.3，三个 Python 版本锁文件通过 pip-audit。发布资产采用 SHA-256 校验。

本轮测试直接向安装器传入论文库目录。目录选择对话框、Windows 和 Linux 桌面界面未在本轮实机操作。
