# macOS 上的 GPT Pro 论文追问实测

2026 年 12 月 3 日，在本机 Edge 的三个已有论文会话中，通过 Zotero GPT Pro 各发出一次“论文里的仿真实验是怎么设计的？”。同一条目是 *Active 6D Pose Estimation for Textureless Objects using Multi-View RGB Frames*，arXiv:2503.03726v2，24 页。归档 PDF 的 SHA-256 为 `bef03adb3292970aa7a0896199b8dca6f5772b5d9d690bd432ed619ef3d3d087`。

这三个会话始于之前的交接协议。本轮提问附上当前追问协议的字段和目标精读章节。服务自行生成答案。从 Zotero 回答的复制按钮取得原文，再与 GPT Pro 持久化的 assistant 消息逐项核对。下表时间为 Zotero 记录的会话时间，采用北京时间。

| 网页模式 | 会话时间 | 首次交付和归档 |
| --- | --- | --- |
| Gemini 自动 | 20:58:35 | 网页回答自动回到 Zotero。首次复制即可导入。 |
| ChatGPT 极高 | 21:01:31 | 网页回答自动回到 Zotero。首次复制即可导入。 |
| DeepSeek 深度思考 | 21:11:59，修订 21:14:02 | 首答已回到 Zotero。额外的 `answer_note` 触发协议校验，首次未写入。原会话修订格式和 NBV 表述后，新回复自动回到 Zotero，直接复制即可导入。 |

## 实际落盘

- 在隔离 Vault 中，每份回复都补入当前分析的“实验设计”。通过 Zotero Core 再次读取该论文的 AI Markdown，也能在实验章节读到完整回答。
- 对本机 ReadPaper 副本执行回写，三份回答均出现在既有精读第九节“仿真训练与离线主动视角评估”中。讨论日志各新增一条带日期、来源和精读定位的记录。两份 Markdown 在 `analysis-index.json` 中的正文和 SHA-256 均与文件一致。
- 逐份重复导入后，Vault 日志、ReadPaper 精读和讨论日志的字节哈希保持一致。对照既有隔离库，其 12 个 Raw/AI JSON 文件也保持一致。
- 另用一个隔离 Vault 启动本机 Obsidian，以 GPT Pro 的原始剪贴板文本调用已安装插件的“将已复制的追问写入本机 ReadPaper”入口。三个最终回包均能直接导入，无须手工改写 JSON。正式 ReadPaper 工作区保持干净。

## 回答与原文的差异

原 PDF 第 12 页图 10 展示仿真数据，第 13 页介绍 Bullet 物理引擎、Blender 渲染和 Ensenso 深度生成，每种物体约 6,000–13,000 张图像。第 18 页表 8 用两个初始视角、最多再加两个视角。第 19 页图 14 和正文说明，NBV 与启发式策略在 ROBI、T-ROBI 和 TOD 数据集上逐步选取已有 RGB 观测来比较位姿精度。

ChatGPT 区分了合成训练和真实图像上的离线选视角。Gemini 对合成训练的描述与原文相符，图 10 的定位偏了一页。DeepSeek 首次将 NBV 比较描述为仿真；修订时说明其会话附件只能读到前五页，将图像来源标为待核验。归档保留各服务原话。

## 同日稳定性复测

在 macOS 的隔离 Zotero 10.0.9 配置中安装本地构建的 XPI，配对指向测试 Vault 的 Core。打开 PaperFlow 控制中心的「分析」页，逐次点击「保存已复制的 GPT Pro 回复到 Vault」。测试给隔离进程的剪贴板读取函数提供上次从 GPT Pro 保存的原始文本，系统剪贴板保持原样。本轮未重新向网页发问。

| 输入或故障 | 实际结果 |
| --- | --- |
| ChatGPT、DeepSeek 首答、Gemini 首答 | 三份真实回包各保存一次，Vault 和 Zotero 当前 AI Markdown 的实验章节都收到完整回答。重复保存 Gemini 显示「这份回复已在 Vault 中」。 |
| DeepSeek 首答含额外说明 | 原始 `answer_note` 随回答进入本机 ReadPaper 精读与讨论日志。上文记录的 NBV 事实偏差也随原答保留。 |
| 论文或服务不一致 | 本机 Core 拒绝当前条目与回包 UID 不一致的请求。选择 ChatGPT 后收到 DeepSeek 回包时返回两边的服务名，确认 DeepSeek 来源后可继续保存同一篇论文。 |
| ReadPaper 离线 | 三份回包正常保存在 Vault。恢复原目录后，新的 CLI 进程一次补写三条，再次重试为零。精读、讨论日志内容均无重复，索引记录的正文哈希与两个文件一致。 |
| 写到一半中断 | 在本地集成测试中，让第二份 Markdown 的写入抛出 I/O 异常。恢复后重试补齐日志和索引，已有精读段落保持单份，个人笔记和已有 Raw/AI 记录保持原样。 |

在隔离 Obsidian 中从 AI 分析页复制 Gemini 提示词，再导入 DeepSeek 首答，界面显示两个服务名。取消后没有生成讨论记录。模拟 ReadPaper 离线时，插件返回 Vault 已保存的回执，目录恢复后补写一条，补充说明只出现一次。测试过程中 Obsidian 抢占了桌面焦点，已结束窗口测试。

本地完整 Python 回归通过 474 项，5 项 Windows 专用用例在 macOS 跳过。9 套 JavaScript 集成测试均通过。此次只使用隔离 Vault 和本机 ReadPaper 副本。

## 后台复测：保存时 Vault 忙碌，待写回期间 PDF 升版

本轮在临时 Vault 和 ReadPaper 副本上运行。使用 Node 加载本地构建的 Zotero XPI 中的 Core 客户端，连接实际监听本机回环地址的测试 Core。输入沿用 ChatGPT、DeepSeek 首答和 Gemini 的三份原始回复，整个过程未启动桌面应用。

- 第一次保存遇到另一操作持有 Vault 写锁，Core 返回 HTTP 409。释放锁后，同一次保存自动重试成功。其余两份回复正常保存。重复提交第一份后，Vault 仍只有三条追问，Zotero 的 AI Markdown 中每份答案和 DeepSeek 的补充说明各出现一次。
- 在 JavaScript 集成测试中持续占锁，客户端在约三秒内重试三次后返回待处理状态。替换模拟剪贴板并切换论文后，面板要求回到原论文。恢复选择、确认来源后，提交的仍是第一次复制的文本。来源核对和取消使用应用内控件。
- 在 Python 集成测试中排队一条 v2 追问，然后为 Vault 安装测试用 v3 PDF 和索引。旧版日志缺失标识时，重试保留待办。恢复标识后，只向匹配 v2 的 ReadPaper 精读和讨论日志各补写一次，新版分析文件字节不变。同批损坏的待办单独报错，再次重试未重复写入。

本地 Python 测试通过 476 项，跳过 5 项 Windows 专用用例。9 套 JavaScript 集成测试均在 Node 中运行。
