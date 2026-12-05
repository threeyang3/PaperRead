# 1.7.1 从 arXiv 保存后如何发起分析

2026 年 12 月 5 日，在本机 Mac 上使用已安装的 PaperFlow 1.7.1 Core、1.7.1 Zotero 插件、Zotero 10.0.9 和临时空库复测。使用 TacForeSight 在本机已有的书目信息和 PDF，通过本机 Edge 的 Zotero Connector 5.0.218 使用的 `saveItems`、`saveAttachment` 和 `updateSession` 接口重放保存操作。每个自动场景均等过默认的 10 秒事件处理时间。测试从 Zotero 的实际接收接口开始，未点击 Edge 工具栏，也未向外部模型发送论文。

| 入口 | 观察结果 |
| --- | --- |
| 保存到普通文库，再用 Connector 将条目移入 PaperFlow 分类 | 两步都保存成功。Zotero 能读到附件，Core 未建论文记录或分析作业。 |
| 直接保存到 PaperFlow 分类，PDF 同时到达或稍后补到 | 对常见的显示标题 `Preprint PDF` 或 `Full Text PDF`，Core 给父条目标记为等待 PDF。补到附件后再修改父条目也未触发分析。 |
| 同一 PDF，附件显示标题为 `TacForeSight.pdf` | Core 检测到 PDF，自动作业进入队列。随后因临时库尚无该论文的书目记录而失败。 |
| 选中 Zotero 父条目，执行「PaperFlow：导入并分析选中论文」 | 插件先将书目和完整 PDF 导入 Core，再排队。测试后端完成分析，Zotero 条目出现 Markdown 子附件。测试使用本地 Mock 后端，以验证交接；日常 Papers 的 `full_analysis` 实际配置为 Codex。 |
| Obsidian「加入 PaperFlow」，关闭「立即进行 AI 分析」 | 通过已安装控制中心所调用的 Core 命令，用本地回放的 arXiv 元数据和 PDF 在另一空库生成主页，状态为待分析。为 ChatGPT、DeepSeek、Gemini 分别生成 GPT Pro 提示词，三次均校验到同一 PDF 哈希并进入等待网页回复状态。 |

日常 Papers 配置为仅对 PaperFlow 分类自动触发，并要求 PDF。自动观察事件携带身份及附件指纹；手动导入还会传输书目和完整 PDF。上述结果表明，首次入库时单靠自动事件无法稳定完成这两个步骤。

网页分析由 Zotero 的 GPT Pro 发起。打开同一 PDF 后上传附件并发送提示词，收到回复后通过 PaperFlow 控制中心保存到 Vault。网页会话、复制回复、读库三个环节的实测边界见[既有三站联测记录](macos-gpt-pro-followups-2026-12-03.md)。

## 开发版修复后的 TacForeSight 复测

同日在本机用工作区版 Core、从源码打包的 PaperFlow Zotero 插件、Zotero 10.0.9 和 GPT Pro 3.1.209 复测。每轮重新创建 Zotero 配置和空的 Papers 库。使用副本中的插件和真实 Connector 接收接口。进程以 headless 方式运行，并通过系统沙盒禁止连接 WindowServer、发送 Apple Events 和调用外部应用启动器。提示词和回包通过隔离进程的剪贴板接口传递。

| 步骤 | 观察结果 |
| --- | --- |
| 从 arXiv 的 Connector 保存流程直接保存至 PaperFlow | 先以 `saveItems` 保存书目，Core 自动生成 `10 Papers/2026/TacForeSight-2606.11184.md`。稍后用 `saveAttachment` 送入显示名为 `Preprint PDF` 的真实附件，主页出现原文链接。两次请求均返回 201。 |
| 先保存至普通文库，再移入分类 | 等过默认 10 秒合并事件的时间，Papers 仍无该论文。Connector 的 `updateSession` 返回 200，移入 PaperFlow 后自动建主页，再补到的 PDF 也能归档。 |
| 打开 GPT Pro 分析入口 | 在 Zotero 条目右键菜单打开分析面板，依次选择 DeepSeek、Gemini、ChatGPT。三次复制的提示词分别包含所选服务、同一 UID 和原始 PDF 的 SHA-256，当前 Zotero Reader 打开的是该附件。整个流程中 Core 分析作业数为 0。 |
| 校验和保存回复 | 对另一 UID 的回包，Zotero 显示保存失败。离线构造的首轮结构化回复写入分析页，实验追问进入实验章节和本篇讨论日志。重复提交显示已存在。 |
| 回放该论文的真实历史内容 | 从 GPT Pro 在同一 PDF 下保存的 ChatGPT 历史中取出原问题和 2698 字符的完整回答。历史记录的源站为 chatgpt.com，原附件与本次测试 PDF 逐字节哈希一致。测试程序补上追问协议字段，保留原文、模型标签和时间。通过 Zotero 保存并再次提交后，分析页的「方法概述」与本篇讨论日志各含一份完整原文。 |
| 核验高光 | 通过 Zotero 的标注 API 在临时 PDF 上重建日常条目的两条高光。两条摘录与原文一致，Papers 的 `60 Annotations/arxiv_2606.11184/index.md` 显示 `annotation_count: 2`。 |

本篇 PDF 的 SHA-256 为 `aebe435c0b1e380379e3e440a5ce1c4bb8f4eba74bc5334517a09dc39cc1fd0a`。测试从 Connector 的本机接收接口开始，浏览器工具栏未参与。本次没有接管日常 Edge 会话或向网页模型重新发问；历史答复的协议封装由测试程序生成。网页新回复的结构化输出和 Edge 到 GPT Pro 的实时回传，仍需与本次消费端结果分别看待。

本地完整 Python 回归通过 489 项，跳过 5 项；9 套 JavaScript 集成测试全部通过。另用隔离原生 Zotero 验证显式 Core 后端入口、Markdown 附件、标注镜像、Core 重启后的配对续期及 Vault 投影。该修复尚未发布。

## 实时回传前置检查与 HIL-SERL 正式入库

2026 年 12 月 5 日另建空的临时 Zotero 数据目录与 Papers 库，以本机同一份 TacForeSight PDF 建立条目及主页。全新 Zotero 配置中，GPT Pro 3.1.209 的浏览器扩展模式已勾选，设置页显示「未运行」，开关不可用。随后以日常授权配置、临时数据目录和网络连接启动原生 Zotero；隔离了日常 Vault 写入、Core 和 Zotero 的自动同步。GPT Pro 扩展发现接口返回 `available` 和 `browser-extension`。这是服务就绪回执，须另行核验 Edge 的实际连接与模型回复。

正式库测试使用罗剑岚、Charles Xu、Jeffrey Wu、Sergey Levine 的 *Precise and Dexterous Robotic Manipulation via Human-in-the-Loop Reinforcement Learning*。作者和 arXiv 编号与 HIL-SERL 项目的引用记录一致，下载的 PDF 首页标注 v3，共 54 页。[arXiv 原文](https://arxiv.org/abs/2410.21845v3)

- 通过后台运行的真实 Zotero 对象 API 核对个人文库，当时无该论文，也无 PaperFlow 分类。创建分类后，通过 Connector 的保存书目、保存附件接口依次写入，两次均返回 201。
- 正式 Zotero 中只有一个匹配条目，键为 `6NLBTQML`，分类为 PaperFlow，附件键为 `D8YW5D2M`。正式 Papers 的 Zotero 映射、Zotero 附件、Vault 的 v3 PDF 三方 SHA-256 一致，为 `547a4d5d9440a3f70a773798813db1c8a612f006a6994398bbee2a566daab526`。
- 测试进程加载工作区版 Zotero 插件，连接正式库运行中的 1.7.1 Core。1.7.1 接收书目和 PDF 后尚无主页路径，随后以工作区修复版的书目导入补建主页。重复导入得到复用回执，`paper inspect` 可找到主页，正文包含 `v3.pdf`。两个来源 PDF 链接的拼写相差 `.pdf` 扩展名，arXiv 将其重定向到相同 URL，ETag 和大小相同。

在日常授权配置指向临时数据目录的这轮连接检查中，每秒检查一次，共 35 次；GPT Pro 的只读发现接口每次均返回可用，同期没有观察到 Edge 到该端口的持续连接。未将问题送入 ChatGPT 或 Gemini，临时库新增追问为 0。实时回传仍待 Edge 标签页通过 GPT Connector 接入后验收。

## TacForeSight 实时追问

同日另启后台临时 Zotero，打开 TacForeSight v1。临时库使用现有书目备份与这篇论文的本机 PDF，GPT Pro 消息历史从零开始。Edge 由用户手动连接，Zotero 设置显示「已连接：ChatGPT」。用 PDF 阅读侧栏的「PDF 全文」发送后，用户确认网页未出现提问，插件也没有记录新消息。随后通过同一 GPT Pro 的浮动提问框，将问题「论文里的仿真实验是怎么设计的？」与第 1 至 8 页带页码的原文一起发送。PDF 共 9 页，第 9 页为参考文献。此次走的是正文输入路径。

ChatGPT 的回答于北京时间 15:07:06 写入临时 Zotero 的 GPT Pro 会话。测试读取该会话中新生成的 assistant 消息，将原文交给 PaperFlow 的 GPT Pro 回复导入入口。首次导入写出了讨论日志，但新论文还没有初始分析，因而缺少实验章节。修复渲染条件后，再次导入同一条消息，1,058 个字符的答案完整出现在 AI 分析的「实验设计」和版本讨论日志中，每处各一次。再次导入返回复用。回答认为作者报告了实物机器人实验，并区分了触觉预测模型与物理仿真器。

论文 PDF 的 SHA-256 为 `aebe435c0b1e380379e3e440a5ce1c4bb8f4eba74bc5334517a09dc39cc1fd0a`。ChatGPT 回答正文字段的 UTF-8 SHA-256 为 `563bee515aa031484b6fc4e48ac0587bfe0a70d5b84fa9755bcbf577c246aa08`。这里的回传指网页回答自动出现在 Zotero。写入 Papers 由后台验收程序调用 Core 完成，日常入口仍是 Zotero 的「保存已复制的 GPT Pro 回复到 Vault」。

ChatGPT 两处归档通过后，用户在 Edge 切换到 Gemini 并点击连接。GPT Pro 设置显示「已连接：Gemini」，随后从同一提问框发送相同问题和同一份带页码正文。Gemini 的回答于北京时间 15:14:54 写入 Zotero，答案正文共 3,045 个字符，UTF-8 SHA-256 为 `fa8a30cad1cb39eca8452f0fb4ae8de91769b7d0deb124c6550ff8c7c59a6552`。首次导入成功，重复导入复用同一条记录。

最终从 GPT Pro 原生历史读取到两条提问与两条回答。两条提问的正文都带有第 1 至 8 页页码。两份答案与临时 Papers 的「实验设计」、版本讨论日志以及 Zotero 所用 Core 接口读回的 Markdown 逐字一致，每份在每处各出现一次。两条追问均保留了模型对实物实验与仿真的区分。此轮使用 GPT Pro 浮动窗会话，未验证 PDF 文件卡片上传或阅读侧栏归档。开发版首次追问渲染的本地 Python 全套回归通过 490 项，跳过 5 项，9 套 JavaScript 集成测试均通过。

## 阅读侧栏自动归档

同日在本机 Edge 和隔离的原生 Zotero 阅读器中复测。PaperFlow 和 GPT Pro 3.1.209 均安装在临时配置中，Edge 使用已有的 GPT Connector 5.4.118。打开 TacForeSight 的 PDF，选择右侧 **GPT → PDF 全文**，直接输入「论文里的仿真实验是怎么设计的？」。本轮使用附件键 `D795N3AW` 的阅读侧栏；验收程序只读取 GPT Pro 的历史与测试 Papers 的文件进行比对。没有通过浮动窗、系统剪贴板或手工保存按钮触发归档。

用户选择先测已连接的 Gemini。GPT Pro 的提问记录中含有从当前 PDF 提取的正文和实验部分，问题仍是直接输入的一句话。阅读侧栏先出现流式文字，约六分钟后才持久化成功的 assistant 回复。此版本在真实 Gemini 消息里同时保存了 Gemini 会话网址、模型显示名和默认 API 设置。PaperFlow 兼容了这组实际字段，随后在后台补入同一条消息，无需重新提问。15:53:37 核验到「实验设计」和讨论日志各有一份完整的 3,275 字回答，其 UTF-8 SHA-256 为 `7d7145ac108490ac45afe0c117468b153d5347353baef0392c3835a77f115308`。插件保存的消息时间与最终生成落盘时间可以不同。

日常 Mac 安装使用本地开发构建并保留原 1.7.1 运行环境。切换前备份了 Zotero 插件和绑定以及 Papers 的 Obsidian 配置。日常 Core 使用原回环端口。临时库验收通过的真实追问可以经 Core 的原文导入入口转存到正式 Papers，无需再次调用网页服务。

切到 ChatGPT 后，在同一 PDF 阅读侧栏以相同问题复测。北京时间 16:16:50 核验到新的 1,697 字网页答复已由插件自动归档，答案正文的 SHA-256 为 `fd3598ea34f7ac79f5de41f0272c009f8e727f50caf3fda34fbe4a99f948d2ee`。Gemini 提问带有当前 PDF 的正文和实验部分。切到 ChatGPT 时，GPT Pro 的原生记录复用了同一个 PDF 上下文 ID 和版本。本次没有独立验证 ChatGPT 网页重新接收了整篇 PDF。两个不可变追问记录的正文字段都与原生回答逐字一致。显示时将 ChatGPT 回复的二级、三级标题各下移一级，完整正文仍位于「实验设计」之内。除标题标记外，测试库和正式库的章节及日志中的回复与各自的网页原答一致。重新加载原样打包的 PaperFlow 插件后，实验章节和日志的内容哈希保持一致。两条已验证的原答也已通过日常 Core 转存到正式 Papers，每条在每处均出现一次。全套本地 Python 回归通过 491 项、跳过 5 项，9 套 JavaScript 集成测试通过。

## 个人文库的未分类论文与正式 HIL-SERL

在本机隔离的无窗口 Zotero 中，新建了一篇未归入任何分类的期刊论文。先在测试 Papers 核对论文主页已经生成，再从 Zotero 添加 PDF。附件自动进入 Papers，内容的 SHA-256 与源文件一致。两次读取条目的分类列表均为空。阅读侧栏的集成回归也覆盖了未分类论文、附件与父条目不匹配，以及 Core 离线后重试。

分类改动已安装到日常 Zotero 配置。罗剑岚 HIL-SERL 的既有条目保留原分类。测试前，日常 GPT Pro 的该 PDF 侧栏历史有零条消息，正式 Papers 的 v3 有零条追问。日常 Zotero 在无窗口模式提供了本地连接服务，但没有可供系统辅助功能操作的窗口，启动时也没有加载该次临时侧栏测试助手。该次启动没有发出问题。

复查日常配置时发现，前一次验收助手的清单缺少 `applications.zotero.update_url`，Zotero 10.0.9 的清单校验要求该字段。补齐后，日常 Zotero 在插件列表中正确识别助手，记录为 `appDisabled=false`、`userDisabled=true`、`seen=false`。临时验收配置允许测试插件在启动时加载，日常配置对新放入的插件等待用户启用。这两项检查发生在发问之前。正式库的验收以日常侧栏消息与正式 Papers 的两份文件为准。

随后用日常配置在隔离桌面显示的无窗口 Zotero 进程中请求打开内置插件管理页。原生日志出现了管理页的文档地址；macOS 能列出 Zotero 进程，但没有向桌面控制工具提供可操作的管理窗口。按应用名和包标识连接均返回 OSStatus -600。退出该诊断实例后，助手仍未启用，HIL-SERL 的正式阅读侧栏消息和 Papers v3 追问均为零。

已撤下等待启用的旧任务和未启用的验收插件。改用正式附件的 Zotero 原生 PDF 链接，在日常配置中发起无窗口打开请求。系统能识别 Zotero 进程，但桌面控制工具报告可操作窗口为零，未取得侧栏输入框，也未确认 PDF 阅读标签成功打开。核对 HIL-SERL 的正式侧栏历史和归档，两处仍为零条；实验分析文件和讨论日志均尚未生成。原附件与正式 Papers 的 v3 PDF 哈希一致，提问「HIL-SERL 的真机实验是怎么设计的？」在当前插件中归类为实验设计。

## 日常 Zotero 的 HIL-SERL 阅读侧栏和正式 Papers

12 月 5 日用日常配置启动带原生窗口的 Zotero，在启动时隐藏应用并保留原有标签。系统辅助功能可以访问隐藏的 PDF 阅读窗口、GPT Pro 侧栏和输入框。17:17:10 在「PDF 全文」模式提交了一次「HIL-SERL 的真机实验是怎么设计的？」。日常 GPT Pro 在附件 D8YW5D2M 的同一会话记录了一条用户消息和一条成功的 ChatGPT 网页回复，回复有 9,495 个字符。此次未启用验收插件。

17:19:30 在正式 Papers 核对了 v3 PDF、原始追问记录、分析页与讨论日志。原始记录的回答与 Zotero 的回复逐字一致，UTF-8 SHA-256 为 `a9580032297178191345a77ae6a63ba5fd69ecec3cdef1760300c2335a03e044`。按实际二级标题边界读取「实验设计」，并单独读取 `v3.reading/dialogue.md`，两处各有一份完整的排版后回复。正式库由日常 PaperFlow 自动写入，全程没有手动保存或从临时库转存。

窗口未全程保持后台。macOS 于 17:17:35 将键盘焦点切到 Zotero，监测同时看到了置顶的 Zotero 窗口。17:18:22 焦点回到原应用。核验结束时，日常 Zotero 仍在运行，窗口已隐藏。系统记录确认了前台切换时间，尚未定位触发切换的具体调用。

## 后台启动与更新窗口

随后检查隐藏窗口，发现除 HIL-SERL 阅读器外，还有一个标题为 `Software Update` 的 Zotero 原生窗口。当天下午 14:32 已下载 Zotero 10.0.10 的补丁，更新状态为 `pending-elevate`。17:17:35 的触控板按键释放与应用成为前台相距 3 毫秒，系统日志未给出点击目标。

在本机复制已安装的 Zotero 10.0.9 和待更新缓存，以临时配置验证更新器的两个启动分支。两次试验中，原生更新服务均可用，均读到了 10.0.10 的 `pending-elevate` 状态。普通启动产生主窗口和 `Update:Elevation` 窗口。设置进程环境 `MOZ_APP_SILENT_START=1` 并显式打开 Zotero 随附的 `zoteroPane.xhtml` 后，只产生了主窗口。仅开启静默启动也会省略阅读主窗口。测试进程使用无窗口模式，并在系统沙盒中禁止访问 WindowServer。日常更新设置与待安装的补丁均被保留。

在需要后台操作真实 Mac 阅读窗口的验收中，运行 `swift scripts/macos_zotero_background.swift start 60`。脚本以隐藏且不激活的方式冷启动日常 Zotero，若应用已在运行则检查现有窗口。已有额外的具名窗口或可见窗口时，脚本会报错。可以用 `observe` 替换 `start` 并指定足以覆盖整轮问答的秒数，只监测已运行的进程。验收按系统的应用激活通知和可见窗口判断；出现前台切换即判失败。

日常配置按此方式冷启动后恢复原三个标签，当前论文是 HIL-SERL。20:22:31 在 GPT Pro 阅读侧栏选择的 ChatGPT、PDF 全文模式下追问一次「真机实验的成功率是怎样统计的？」。截至 20:23:40，已在日常 Zotero 和正式 Papers 核对新回复，原文共 2,136 个字符，UTF-8 SHA-256 为 `e07fef7dfc341a91196aebd08981adcea02083e325f5494c51199b8ee76bb7e1`。原始追问记录与 Zotero 的回复逐字一致，「关键结果」和讨论日志各含一份完整的排版后回复。前一次关于实验设计的回答仍在「实验设计」和日志中各出现一次。20:16:19 起在日常 Zotero 退出前开启独立监测，覆盖重新启动、打开侧栏、发送、等待与落盘，观察到零次 Zotero 激活和零个可见的 Zotero 普通窗口。测试结束时日常阅读窗口保持隐藏，更新器仍保留待安装补丁。
