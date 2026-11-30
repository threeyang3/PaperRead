# Windows 全工作流验收（2026-11-29）

验收以远端 `main` 的 `a7f4a46` 为基线，合并本地 Core、Obsidian 和 Zotero 联动改动。
真实应用测试使用 Obsidian 1.15.1（安装器 1.14.4）、Zotero 10.0.6、官方 Form Flow 0.0.8、
独立应用配置和临时 Vault。

## 全新 Vault 首次提交

在另一套无 Form Flow 配置和 Inbox 目录的临时 Vault 启动 Obsidian。向导保留官方
`form/scripts` 目录，备份 `.obsidian`，注册论文录入表单并重载 Form Flow。实际点击提交后，
脚本自动建立 Inbox 目录并写入包含备注的待处理请求。原生应用报告零插件错误。

## Zotero 到 Obsidian

- 在隔离 Zotero Profile 中启用本地构建的 XPI，通过临时 Core 配对。从原生菜单提交新建
  Zotero 条目和 PDF。首次验收定位到 Core 与 Vault 聚合记录命名不一致，修复后使用新论文复验。
- Core 核对上传 SHA-256，将 PDF 保存为 Workspace `v1.pdf`，完成分析并生成 Paper Hub、
  个人笔记、AI 记录和 Markdown。重复附加复用同一个 Zotero Markdown 附件，附件字节和 Core 输出一致。
- Zotero Reader 打开同一 PDF，保存高亮和评论。Zotero Notifier 自动镜像该标注，
  Obsidian 在同一篇论文打开 PDF、Review、Annotation 和 Community，焦点位于 PDF。
  标注索引包含 Reader 的原文和评论，映射记录为 `sha256-verified`。
- 重启 Core 后，Zotero 使用原设备配对自动续期。旧版 Zotero 快照仍可通过其原有记录路径读取。

## Obsidian 到 Zotero

- 通过官方 Form Flow 原生表单提交一篇 URL 论文和私有备注。原生控制中心处理 Inbox，
  执行 PDF 获取、文本提取、Raw/AI 写入、Paper Hub 和个人笔记生成。
- Obsidian 原生阅读命令打开四个独立界面。原生标注对话框保存私有页码标注，Review 命令生成独立复盘。
  重新渲染后，个人笔记和复盘文件的哈希未改变。
- 在全新的 Zotero Profile 从 Core 导入该 URL 论文，核对条目、PDF、映射和 AI Markdown。
  再次运行原生命令复用相同对象。另用修复前留下的部分导入条目验证恢复路径，原有 Extra 保留。

## AI 后端

- 已登录的 Codex CLI 使用 `gpt-6-luna` 分析合成 PDF。Core 持久化通过 schema 校验的输出，
  论文 PDF 哈希保持一致，Obsidian Paper Hub 和 Zotero AI Markdown 均生成。
- OpenAI 兼容后端在本机 HTTPS 测试服务上复验。模拟 503 后保留已下载 PDF、文本和私有备注，
  重试产生完整分析；记录的模型与实际请求模型一致。再次分析复用原记录，真实 Core 接受同一
  Zotero 事件并返回 Markdown。这项验收使用本机测试服务的临时凭据。

## Feed 与订阅

从 Zotero 到 Obsidian 的同一篇制品构建本地 Feed。校验和和隐私扫描通过，
导出 1 条 Raw 和 1 条 AI，临时私有备注和 PDF 文件均未进入 Feed。Core 使用真实 Git clone
订阅该 Feed，首次同步创建两条记录，第二次复用两条。Git 传输限制在本机。

## 回归和本机部署

- Windows Python 3.12 锁定依赖环境的完整回归为 440 通过、1 跳过，覆盖率 74.38%，
  关键模块覆盖率门禁通过。跳过项依赖 Windows 目录符号链接。9 套 JavaScript 集成测试通过。
  最新兼容依赖环境也是 440 通过、1 跳过。
- 日常 Vault 在备份后更新了受管理的 Obsidian Automation 和 Form Flow 资源。
  Core 使用指向当前应用源码的独立 Python 环境。核对了 570 个受保护文件的 SHA-256。
- 日常 Vault 补建了 5 份已验证 PDF 的索引，PDF 哈希、现有笔记链接和 Bases 检查均通过。
  这 5 篇属于历史分析失败的检查点，仍缺少相应 Paper Hub，失败状态保留以便重试。
- Zotero 10.0.8 的隔离 Profile 通过无窗口升级验收。测试辅助插件调用 Zotero 的 AddonManager，
  将已启用的旧 XPI 替换为同版本的新构建，并验证新插件已启用。日常实例的插件仍待安装。

## 后台复验与历史重试

- [Zotero 无窗口验收入口](../../scripts/zotero-e2e.ps1)使用原生 AddonManager 安装待测 XPI，
  核对安装后的 SHA-256，并验证真实 Zotero 和隔离 Core 的配对、导入、Mock 分析、PDF、
  Markdown 去重、Reader 标注镜像和 URL 反向导入。重启 Core 后使用原设备自动续期。
  两个全新 Profile 均通过，并正常退出。Workspace 的 PDF 索引和 Obsidian 投影验证通过。
- 在临时 Vault 以原 PDF 和提取文本重试 5 篇历史失败论文。真实 CLI 完成 5 次 Mock 分析，
  生成 5 个 Paper Hub 并保留 `daily` 导入来源。Workspace v3 验证通过，20 个日常文件和
  10 个临时 PDF/文本的 SHA-256 保持一致，测试期间无外部网络请求。
- 本轮锁定依赖的完整回归为 443 通过、1 跳过，覆盖率 74.38%，关键模块覆盖率门禁通过。
  9 套 JavaScript 集成测试全部通过。

## 日常 Core 启动和定时流程

- 在独立端口的临时 Workspace 实测 Obsidian 向导使用的 `zotero service start --vault`。
  `workspace onboard --check-core` 确认认证，重复启动复用同一 PID。停止后进程、监听、
  会话文件和令牌均已清理。这项检查在后台运行。
- 新 Workspace 通过真实 Core 定时任务完成 Form Flow 请求处理、PDF 文本提取、Mock 分析、
  Paper Hub 渲染和每日简报。分别验证了启用 arXiv 发现与关闭发现的运行行为，外部接口均使用测试数据。
  两次同日重启均保留原作业 ID 和原简报内容，没有再次发起请求。
- 重建 wheel、离线安装包和模板 Vault，核对默认 arXiv 查询配置已包含在三个制品中。
  从 wheel 初始化全新 Workspace 后，默认查询配置已复制到 Vault。
- Zotero 后台复验定位到 Windows 动态分配的 `5061` 被 Zotero 的 Gecko 网络层拒绝。
  验收脚本改用高位端口范围，保留 Gecko 的端口保护。三个独立测试 Profile 连续通过配对、双向导入、
  PDF 校验、标注镜像和 Core 重启后的续期检查。
- 本轮完整回归为 445 通过、1 跳过，总覆盖率 75.36%，关键模块覆盖率门禁通过。
  9 套 JavaScript 集成测试通过。日常 Zotero 实例的 XPI 安装仍需通过原生前台界面完成。

## ChatGPT 网页响应与公开论文

- 回归测试覆盖旧会话回复、快速返回的格式修复、首次及重试超时、校验失败后的状态。
  适配器只接收本轮新增的回复，通过文本和 schema 校验后才记录为就绪。
- 为公开论文 π0.5（arXiv:2504.16054v1）准备了独立 Vault，并核对 PDF 与本地原件的 SHA-256。
  隐藏的内置浏览器实际打开了 ChatGPT 网页。会话未登录，PDF 上传被登录要求拦住。
  本次没有向网页发送文件或分析请求。
- 使用同一份真实 PDF 和 Playwright 测试替身运行网页适配器及生产写回链路。验证 PDF 暂存与清理、
  丢弃旧回复、格式修复、Raw/AI 记录、Paper Hub、Obsidian 与 Zotero Markdown，以及 Workspace v3 校验。
  本轮发现适配器状态显示 `Pro`，当时写回的 AI 记录显示模型未知。
- Windows 锁定依赖环境下，完整 Python 回归为 450 通过、1 跳过，总覆盖率 75.87%，
  关键模块覆盖率门禁通过。9 套 JavaScript 集成测试通过。

## 网页模型溯源和登录态复核

- 用同一份 π0.5 PDF 在独立 Vault 复验。Playwright 测试替身显示 `Pro` 后，真实写回链路将标签写入
  论文记录、不可变 AI 记录、Paper Hub 和 AI Markdown。第二次返回不同测试内容时复用同一模型的分析，
  原记录和原 PDF 的字节不变。独立 Zotero Core 测试验证 `Thinking` 与 `Pro` 使用不同的分析标识和当前指针。
- 后台检查了应用内浏览器，未发现已有 ChatGPT 标签。新建的隐藏标签显示未登录，当前浏览器没有提供
  会话导入入口。本次未上传 PDF，也没有生成或写回真实网页分析。
- Windows 锁定依赖环境下，完整 Python 回归为 452 通过、1 跳过，总覆盖率 75.98%，
  关键模块覆盖率门禁通过。9 套 JavaScript 集成测试通过。

## 专用 Edge 登录态复核

- 日常 Vault 的当前配置与 15 份历史配置备份都指向 `%LOCALAPPDATA%/PaperFlow/ChatGPTWeb`。
  本机当前用户的该目录不存在，已运行的 Edge 进程中也没有使用该目录的实例。
- 2026-07-19 保留的状态只记录了模型选择暂停。未找到可复用的专用会话，本次未启动 Edge，
  未上传 π0.5 PDF 或写回真实网页分析。

## 日常 Edge 后台接入复核

- 日常 Microsoft Edge 正在运行。应用侧浏览器连接列表没有 Edge，后台标签枚举也返回不可用。
  官方只读诊断确认 Edge 缺少 ChatGPT 扩展，Windows 上也缺少对应的本机连接注册。
- 未切换前台，未更改浏览器权限，也未上传 π0.5 PDF。
- Codex CLI 确认桌面端随附 Browser 插件已安装并启用。官方 Edge 设置仍需在桌面端的计算机使用设置
  和 Edge 扩展界面完成，当前没有可用的后台安装入口。复核确认原 π0.5 暂存副本的 SHA-256 仍匹配。
- 从日常 Edge 中的 Microsoft Edge 加载项商店推进到 OpenAI ChatGPT 扩展的原生权限弹窗。
  确认后官方诊断报告扩展已启用。安装扩展后本机连接仍未注册，后台 Edge 标签接口仍不可用。
- 用户确认桌面设置显示「管理」后，重新核对了后台连接。桌面安装包包含本机消息主机程序，
  其必需的 Windows 注册项和通信清单文件仍缺失。Edge 后台标签接口继续返回不可用，
  登录态、PDF 上传、真实分析和写回均未进入验收。
- Windows AppX 事件 `728` 记录了通知 `CodexChromeNativeHost` 失败，返回 `0x80070015`。
  桌面日志也记录了内置插件的 `copy_plugins` 阶段反复失败，报 `UNKNOWN`，其中涉及浏览器插件清单。
  同一安装包的清单可读取并写入临时目录，SHA-256 校验一致。下节记录了系统文件复制调用的单独复现。

## 2026-11-30 桌面插件重装复核

- 经授权使用桌面端插件接口卸载了 `browser@openai-bundled`，再打开官方安装入口，确认该插件已重新启用。
- 该版本使用内置 `chrome@openai-bundled` 注册 Edge 所用的本机消息主机。桌面端安装确认后，内置插件市场
  再次出现复制错误。随后通过官方 Codex CLI 安装了同一组件，确认两个桌面插件均已启用。
- 重新打开官方插件详情后，本机消息主机注册仍缺失，随后完成了桌面应用重启。北京时间 00:34:08 的新启动日志
  在 `openai-bundled` 市场的 `copy_plugins` 阶段再次报告 `UNKNOWN`，指向 Browser 插件的 `.codex-plugin/plugin.json`。
  同步随后终止。复核时两个桌面插件和 Edge 扩展均已启用，本机消息主机注册和通信清单仍缺失。
- 在临时目录用同一个带 `Encrypted` 属性的安装包清单复现了复制故障。Node.js `copyFileSync` 返回 `UNKNOWN`（`-4094`），
  Windows `CopyFileW` 返回 `6000`（`ERROR_ENCRYPTION_FAILED`）。以字节读写可以保存内容，SHA-256 一致。
  复测没有修改 Windows 安装包、加密属性、插件或浏览器数据。
- Edge 后台控制初始化两次返回 `Trusted RPC service is not configured: browser`，均发生在查询任何 Edge 标签之前。
  暂存的 π0.5 PDF 仍通过 SHA-256 校验。网页上传、分析和写回仍待验收。

## 2026-11-30 Windows 修复后复核

- 用户确认已完成 Windows 的 ChatGPT 应用「修复」。重新打开的桌面应用仍为 `26.1120.6357.0`。
  北京时间 00:49:56 和 00:49:59 的新启动日志在 `openai-bundled` 市场的 `copy_plugins` 阶段再次报告 `UNKNOWN`。
- 官方只读诊断确认 Edge 正在运行，扩展已安装并启用，本机通信清单检查退出码为 `1`。
  用户级和系统级 Edge 本机主机注册项及通信清单仍缺失。后台连接两次返回 `Trusted RPC service is not configured: browser`。
- 复核全程在后台完成。现有登录态未进入验证阶段，暂存论文未上传，也未生成真实分析或写回。

## 2026-11-30 恢复 Edge 本机通信

- Windows Store 包的显示路径位于 C 盘，实际安装目录通过联接指向 D 盘的 AppX 卷。官方更新检查确认已是当前版本。
  已安装版本的市场复制代码只对 `errno=6000` 启用流式回退，实测 Node.js 返回 `UNKNOWN/-4094`，所以跳过了回退。
- 用 Windows 包管理将 `OpenAI.Codex` 从 D 盘迁至系统 AppX 卷。Windows 随后重新启动了桌面端。迁移后的清单
  不带 `Encrypted` 属性，新日志确认内置市场写入完成，Browser 和 Chrome 配套插件均更新到 `26.1120.50957`。
- 首次插件同步还记录了一次 Chrome 缓存备份访问错误。此后用官方 Codex CLI 安装当前版本的配套插件成功。
  官方诊断确认 Edge 扩展已启用，且本机通信清单存在并有效。后台浏览器工具成功列出 Edge 标签并打开已登录的 ChatGPT 会话。
- 在网页上尝试选择 `GPT-6.2`，通过附件控件发起 π0.5 PDF 上传。文件选择接口要求先开启 ChatGPT 扩展的
  「允许访问文件 URL」权限，未附加 PDF 或发送分析请求。分析和写回仍待实际完成。

## 2026-11-30 Edge 真实网页验收

- 经用户授权，在 Edge 的官方 ChatGPT 扩展详情中开启「允许访问文件 URL」。关闭临时设置标签并恢复窗口最小化后，
  其余步骤均通过现有 Edge 登录态在后台执行。
- 在 ChatGPT 网页上传 `arXiv:2504.16054v1` 的原始 PDF（19 页，16,213,397 字节），附件处理完成后随 `paper-analysis-v3`
  生产提示词提交。会话返回 `complete` 的结构化分析，网页模型使用记录从零增加到一次，显示 `gpt-6-2-thinking`。
- 从完成的网页回复提取 JSON。转存前后序列化数据的 SHA-256 均为
  `413bcea4e12a144c755e5e32e6fda98bf382d2aecdd56bf4bea588414eba8f29`。通过 PaperFlow 的 JSON Schema 与文本质量检查，
  并用生产应用层写入隔离 Vault。此轮由 Edge 扩展完成浏览器交互，写回测试在浏览器传输边界读入这份真实回复。
- 复读论文记录、不可变 AI 记录和 Paper Hub，均确认模型为 `gpt-6-2-thinking`，分析状态为 `complete`，
  提供方为 `chatgpt-web`。Zotero Markdown 投影和 Workspace v3 验证通过。原 PDF 的 SHA-256 保持为
  `6a1029fd8ab6944b74cf22f5e5d30e60bc15699d964b2900af799b807a34b64c`。所有写回均发生在验收 Vault。

## 2026-11-30 日常库 Edge 写回验收

- 使用日常 Vault 已安装的 `paperflow paper analyze` 入口，为现有 π0.5 `arXiv:2504.16054v1` 生成独立任务。
  暂存 PDF 的 SHA-256 与现有原件一致。通过已连接的 Edge 在后台上传并提交生产提示词，得到新的真实网页分析。
- 用同一 CLI 入口校验并提交本次回复。回复的 SHA-256 为
  `c5e5c7d5acd82e95c255cad72aa7e29229d67fb1db923445f240f322d80396f5`。写回结果为 `complete`，
  `analysis_reused` 为 `false`。论文记录、Paper Hub、独立 AI 笔记和不可变 AI 记录一致保存 `gpt-6-2-thinking`。
  不可变记录的六个分析章节与新网页回复一致。
- 原 PDF、Raw 历史、旧 AI 分析、用户数据、用户笔记和两条批注逐项校验通过。PDF 索引、现有笔记链接与 Bases 均通过检查。
  全库检查仍列出 5 个此前记录的历史失败项缺少 Paper Hub，均为本次论文以外的条目。
- 从干净检出重新构建测试制品后，完整 Python 回归为 453 通过、1 跳过，覆盖率 76.11%，关键覆盖率门禁通过。
  9 套 JavaScript 集成测试通过。Windows 离线安装器测试报告 1 条子进程输出解码警告，测试通过。
