# PaperFlow Automation

此本地 Obsidian 插件负责 PaperFlow 调度和可视化控制中心：

在控制中心的「分析已有论文」中填写 Paper UID，展开「网页 AI 与 ReadPaper 仓库」。

- 填写本机 ReadPaper 仓库目录，点击「同步并打开论文目录」。从目录复制 Paper UID，回到分析卡填写。如果当前 Vault 还没有该论文，点击「从档案加入这篇论文」导入归档 PDF。如果 ChatGPT、Gemini 或 DeepSeek 的结果已保存在仓库中，选择相应服务，再点击「导入本篇仓库分析」。
- 如需发起新的网页分析，选择服务并点击「准备本篇 PDF 和提示词」。确认单篇上传许可后，运行输出会显示暂存文件位置。由桌面 Agent 使用已登录网页会话上传和分析。拿到返回文件后填写 JSON 路径，点击「校验并写回本篇论文」。已有带 `job_id` 的 Edge 回包使用「ChatGPT（已连接的 Edge）」。该方式复用原有 Edge 任务。ChatGPT、Gemini、DeepSeek 三个服务选项使用通用 ReadPaper 格式。
- 换机器并重建 Core 运行环境后，插件会在 Windows 查找 Vault 的 `.paperflow/.venv/Scripts/python.exe`，在 macOS 和 Linux 查找 `.paperflow/.venv/bin/python`。向导与调度共用这一设置。已指定且可用的外部解释器仍可使用。

其他工作流包括

- 未初始化的资料库自动显示首次向导；已有库可在命令面板或插件设置中重新打开。
  向导检测已安装的 Core Python 环境，预览并确认初始化，提供 Core 启动、Zotero
  令牌复制与 Form Flow 表单准备入口。初始化前备份配置，拒绝覆盖同名目标文件；
  新库自动调度默认关闭。插件不打包 Python/Core，也不自动安装外部运行环境。

- Form Flow 在 `50 Inbox/Paper Requests` 创建或更新请求后，由 Obsidian
  Vault 文件事件防抖触发 Inbox；启动时和每 5 分钟轮询作为兜底。
- 每天 `Asia/Shanghai` 08:00 运行每日流程。
- Core 接管调度时，后台进程负责补跑；兼容的插件调度在下次打开 Obsidian 后补跑。
- 可按独立间隔自动同步所有明确启用的 Feed 订阅；逐源信任、禁用和移除
  均可在控制中心管理。
- 数据源主机可在一次明确授权后自动构建、验证、隐私扫描，并仅在有变化时
  commit/push 固定 origin 与分支；订阅缓存不会被再次发布。
- 可从固定 GitHub Releases 仓库自动发现并 SHA256 暂存新版本；应用升级
  始终需要确认，并先备份 Workspace、保留旧运行时、迁移和升级插件资源。
- Obsidian 工作区加载完成后默认自动打开控制中心；可在插件设置中关闭。
- 控制中心“立即执行”区域可一键运行“补齐论文图片”，通过固定白名单命令
  从本地 PDF 提取有原文图注支撑的架构图、方法总览和关键结果图。
- 命令面板、Ribbon、PDF/论文文件菜单与控制中心可创建私有 PDF 标注。若
  PDF++ 的 `copy-link-to-selection` 命令和剪贴板可用，会校验并预填真实选区；
  否则显示页码/文本表单。保存始终调用 PaperFlow CLI 并刷新标注索引。
- 阅读工作区先调用中央 `annotation ensure-index`，再打开 CLI 返回的配置路径；
  不硬编码年份或默认标注根目录。旧索引不删除，用户正文只导入一次。
- 使用配置的 Python 环境启动固定白名单 CLI，`shell: false`，不拼接 Shell 命令。
  Core 的 Windows 当前用户登录任务由后端管理，插件兼容调度让位于已验证的 Core。
- 不把笔记、表单或剪贴板内容拼接进命令行。
- Python 流水线仍使用 `.paperflow/runtime/pipeline.lock` 防止并发。
- 左侧功能区或命令面板可打开“PaperFlow 控制中心”。首屏是可扩展的独立
  任务工作台，覆盖论文收集与发现、论文库浏览、阅读/复现队列、每日回顾、
  已导入论文分析、AI profile/模型/推理强度配置与探测，不限定为三个入口，
  也不表达线性先后关系。GitHub Feed 订阅/同步、Feed 构建/验证/隐私扫描、
  Git 初始化/状态/提交及二次确认后的 push 收在“高级工具”。
- Agent 工具边界固定为 staged-only：Codex read-only sandbox，Claude
  空工具集；控制中心不允许扩大该权限。
- 控制中心只使用固定命令 allowlist 和 `shell: false`；不提供任意命令输入框。
- GitHub URL 限制为 HTTPS owner/repository 格式。订阅 clone 禁用 hooks；
  发布仓库本地 hooks 也被禁用，`.git` 永不进入 Feed 校验和或隐私扫描内容。
- Push 前后端都会再次执行 Feed 验证与隐私扫描；未选择数据许可证时无法构建。

插件界面和兼容调度只在 Obsidian 桌面版打开时运行；Core 调度可独立运行。手动命令：

发布入口 `main.js` 已内联阅读工作区实现，不依赖运行时相对 `require()`。
即使 Electron renderer 的当前目录不在插件目录，插件也可直接加载。
阅读工作区会创建四个独立 leaf；Review 固定从 PDF leaf 分栏，最后等待并聚焦
PDF leaf，避免右侧复用或 active leaf 变化覆盖目标视图。

- `PaperFlow Automation: 立即处理 Inbox`
- `PaperFlow Automation: 立即运行每日流程`
- `PaperFlow Automation: 显示自动化状态`
- `PaperFlow Automation: 打开控制中心`
- `PaperFlow Automation: 从当前 PDF / 选区创建标注`
