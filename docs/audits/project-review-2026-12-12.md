# PaperFlow 本地代码审查与回归记录

2026 年 12 月 12 日，在 macOS 上审查了基于 `b6bb2d2` 的开发工作区。开始时已有未提交的源码、模板和 v5 交换提示词等改动。以下结果适用于合并这些改动后的本地文件。版本号沿用 1.7.6，本次没有发布新版本。

## 主要发现与改动

| 优先级 | 复现场景和影响 | 当前处理 | 回归依据 |
| --- | --- | --- | --- |
| 高 | 仅订阅元数据仍可能下载 PDF、采用 AI 分析。显式空权限可能恢复默认值 | Vault 和独立 Core 都按请求、源声明与信任设置的交集导入。投影分析时核对 PDF 哈希 | `tests/feed/test_public_feed.py`、`tests/unit/test_zotero_cli_standalone.py` |
| 高 | 自动发布可能带入已有改动。Git 读取地址与实际推送地址可能不同 | 构建前核对当前分支和唯一推送目标。遇到本地改动、暂存、未跟踪或忽略文件时暂停。检查嵌套私有字段、笔记标记和派生图片 | `tests/feed/test_public_feed.py` |
| 高 | 同一论文从 v1 升到 v2 时可能复用旧 PDF，或让新正文覆盖旧缓存 | 明确版本的导入核对返回编号和版本，刷新仍查询最新版。分开保存 PDF 和提取正文，保留旧索引和笔记路径。SQLite 缺少记录时也检查现有论文记录 | `tests/e2e/test_golden_workflow.py`、`tests/unit/test_local_reanalysis.py` |
| 高 | 重建或迁移时，重复的笔记标记、不同的独立笔记、用户标签和自定义笔记目录可能导致内容丢失 | 合并用户标签，冲突项保留原文并要求复核。备份包含默认和自定义独立笔记，回滚保留现存笔记。图片重建遇到非生成文件时停止 | `tests/unit/test_display_artifacts_templates.py`、`test_workspace.py`、`test_visual_assets.py` |
| 中 | 重启可能读到任务的同步副本。旧服务退出、迟到的客户端响应可能干扰新会话 | 校验任务文件名与任务编号，退出前核对会话归属。配对写入串行化，客户端丢弃过期响应并报告损坏的成功回执 | `tests/unit/test_zotero_core_lifecycle.py`、`tests/integration/test_zotero_reader_control.js` |
| 中 | Obsidian 保存配置可能覆盖 Core 更新的运行时间。分块中文和长同步结果在控制中心可能显示错误 | 串行保存并保留较新的运行时间，按 UTF-8 流解码。控制中心读取摘要，CLI 默认继续返回完整明细。历史核对只用已验证问答修复同编号队列项 | `tests/integration/test_automation_plugin_lifecycle.js`、`test_readpaper_archived_import.py` |
| 中 | 新库已有有效 Bases，校验却强制读取旧版配置。硬编码目录也会遗漏其他路径的坏文件 | `paperflow validate --vault "<Vault>"` 读取有效工作区配置，兼容旧配置，检查自定义目录且不补建目录。每日运行会记录 Inbox 失败 | `tests/integration/test_dynamic_bases.py`、`tests/e2e/test_golden_workflow.py` |
| 中 | 已有 `dist/` 中的同版本 Obsidian 和 Zotero 插件与源码不同，复用旧包会掩盖差异 | 本地打包测试每轮在临时目录构建一次。比对插件源码及提示词，并从安装后的命令行初始化和校验新库。指定候选可用 `--release-dist` | `tests/conftest.py`、`tests/packaging/` |

## 验证范围

- 使用 Python 3.13.17、Node.js 22.23.1。所有写入均指向测试工作区、临时 Vault、隔离安装环境或本地 Git 测试仓库。未操作日常论文库和阅读客户端。
- 全量 Python 测试通过 566 项，跳过 5 项 Windows 专用进程测试。全局覆盖率约 77%，超过 70% 要求，六项关键模块检查通过。测试还报告了 5 条 SWIG 类型弃用警告。
- 九套 JavaScript 集成测试通过。项目配置范围内的 Ruff、格式检查、mypy、版本一致性、四项 CI 范围测试、`pip check` 和 `git diff --check` 通过。静态检查范围见 `pyproject.toml`。
- 使用当前源码新建的安装包验证中文及空格路径下的安装、初始化、校验与卸载保留笔记。禁用 Form Flow 在线安装，独立执行新 wheel 的工作区信息、ReadPaper 状态摘要、模板和 11 个 Bases 校验。

## 后续优先项

1. 发布前用隔离配置在 Windows 验证后台启动、继承管道、进程身份和退出。用原生 Zotero 与 Obsidian 验证同一篇论文升级、切换论文、Core 重启和调度设置保存。
2. arXiv、AI 和浏览器交互使用测试数据或模拟接口，Git 使用本地仓库。线上版本查询、真实网页问答、远程发布和生产数据迁移仍需单独验收。
3. 主 CLI 和 Zotero CLI 的语句覆盖率分别约 47% 和 41%。优先补充配置损坏、命令行参数组合、部分成功及失败退出码测试，再按子命令拆分大型入口文件。
4. 本地变更尚未提交。候选版本应包含 `prompts/readpaper-web-exchange-v5.md` 和 `tests/conftest.py`。发布前请从候选源码重建并核验制品，避免误用原有 `dist/`。
