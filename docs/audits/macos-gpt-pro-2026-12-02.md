# macOS 上的 Zotero GPT Pro 与 Edge 联测（2026-12-02）

本机为 Apple Silicon、macOS 26.6。公开测试论文为 arXiv:2503.03726v2。隔离 Vault 中，Zotero 已实际导入该论文并核对 PDF，Obsidian 已从阅读入口打开该 PDF。GPT Pro 检查使用日常 Zotero 与 Edge 配置。

## 网页生产端

Zotero 10.0.9 中已启用 Awesome GPT 3.1.209，设置显示 GPT Pro 已解锁。Connector 已启用且选择“浏览器扩展”，本机扩展文件版本为 5.4.116。打开三个网页后，Zotero 的 Connector 仍显示“未连接”。Edge 当前配置有文献采集用的 Zotero Connector，未查到已加载的 Zotero **GPT** Connector。访问扩展管理页需要在 Edge 中手动操作。

| 服务 | 本机 Edge 检查 | GPT Pro 上传、回复与写回 |
| --- | --- | --- |
| ChatGPT | 已打开，可输入并添加附件 | 等待 Connector |
| DeepSeek | 已打开，可输入 | 等待 Connector |
| Gemini | 已打开，有附件入口 | 等待 Connector |

这次检查未发送论文。Windows 记录中成功的 ChatGPT 测试使用 Codex 连接的 Edge 与 ChatGPT 扩展。Gemini、DeepSeek 在那次记录中覆盖了回包格式，网页检查停在登录或附件入口。[Windows 实测](windows-full-workflow-2026-11-29.md#2026-11-30-edge-真实网页验收) · [跨工作区记录](readpaper-portability-2026-11-30.md)

## 本地消费端与操作成本

- 在 Obsidian 的隔离资料库内，用测试论文和三个带明确测试模型名的 JSON，通过实际插件、打包 Core 和本地 PDF 核验完成导入。重复提交 Gemini 回包复用同一分析。公开测试论文和模拟论文分别存放。
- 日常入口使用已打开的论文生成提示词。GPT Pro 网页回复可直接从剪贴板导入，也可选文件，用户无需填写 UID、模型、哈希或文件路径。文件中的实际来源决定归属。
- 网页授权由 GPT Pro 与 Edge 管理。跨应用阅读需要配对本机 PaperFlow Core，结果保存在本地时无需 GitHub 写权限。当前跨应用交接仍需要复制提示词和回复，尚无 GPT Pro 自动通知 PaperFlow 的实测证据。

本地完整 Python 套件通过 472 项，跳过 5 项 Windows 专属检查。9 套 JavaScript 集成测试全部通过。最终构建已在隔离 Obsidian 资料库重载，并再次导入已有测试结果，返回相同论文和分析。开发分支为 `codex/gpt-pro-consumer`。


## 2026-12-03 连接后的真实验收

DeepSeek 在本机 Edge 与 Zotero GPT Pro 间成功往返。测试使用 arXiv:2503.03726v2，共 24 页。Zotero 附件与 ReadPaper 归档 PDF 的 SHA-256 均为 `bef03adb3292970aa7a0896199b8dca6f5772b5d9d690bd432ed619ef3d3d087`。

直接粘贴全文遭遇“内容超长”。通过 Zotero 阅读器的 GPT 侧栏点击“上传附件”，Edge 收到一个 4.99 MB 的 PDF。首份回包自述仅看到了前几页，并给出晚于实测的时间，故仅保留为对话记录。第二次在 GPT Pro 中指定复核第 16 页的表 4、表 5 和第 19–20 页的局限。回复给出的 T-ROBI 4/8 视角 ADD* 为 93.4%/95.2%，TOD 8 视角为 97.9%，对照方法为 86.5%，均与原文相符。

从本篇论文在 GPT Pro 中保存的最终回复取出 JSON，在隔离 Vault 运行 `paper import-web-result`。首次导入创建记录，再次导入返回 `analysis_reused: true`。已核对 Markdown 文件及不可变记录中的 `deepseek-web`、`gpt-pro` 和 PDF 哈希。模型以实际显示的产品与模式“DeepSeek（深度思考）”记录，界面未证实底层版本号。

扩展弹窗显示另一个标签页正占用连接。即使“自动连接”已开启，多个网页同时打开也只会有一个活动站点。在目标标签页点 Edge 工具栏 **Zotero GPT Connector → 连接** 即可切换。在本机依次从 DeepSeek 切到 ChatGPT，再切到 Gemini，均未要求再次登录。

| 服务与页面实际模式 | 首轮 GPT Pro 上传及网页回复 | 首轮导入情况 |
| --- | --- | --- |
| DeepSeek · 深度思考 | PDF 经 GPT Pro 上传，最终回复回到 Zotero | 从插件保存的回复提取 JSON 后导入，重复导入复用记录 |
| ChatGPT · 极高 | PDF 上传成功，结构化回复回到 Zotero | 首次回复将来源写成 `web-session`，插件复制时还转义了字段名中的下划线。实测 Obsidian 拒绝该文本，尚待以新版提示词取得有效回复 |
| Gemini · 自动 | PDF 经 GPT Pro 上传，网页返回完整 JSON 代码块。当前账户选用指定模型时出现升级提示，测试使用已有的自动模式 | Zotero 侧栏仍显示等待。从 Gemini 点“复制代码”，随即在隔离 Obsidian 执行“导入已复制的 GPT Pro 回复”成功；再次导入同一文件复用记录 |

Gemini 的四项指定 ADD* 数值和第 6 节四项局限与原文相符。额外展开的表 4 对照数值交换了四视角 CosyPose+LINE2D 的 RGB 和 RGB-D 列，表 8 实际在第 18 页，TOD 上 NBV 与 Max-Distance 的 ADD* 持平。原始回包保留这些错误，便于复查。导入校验覆盖结构与论文版本，数值仍需按原表复核。

Obsidian 的 GPT Pro 提示词现使用 `--gpt-pro` 固定交付方，并通过 v2 交接提示词要求网页以 JSON 代码块交付。论文分析协议仍为 `paper-analysis-v3`，原有结果继续可读。本地重新构建后，472 项 Python 测试通过，5 项 Windows 专属检查跳过，全部 9 套 JavaScript 集成测试通过。

### 12 月 3 日 05:10–05:19 复测（北京时间）

| 服务 | Zotero 中的实测结果 | PaperFlow 中的实测结果 |
| --- | --- | --- |
| ChatGPT · 极高 | 在已有 PDF 的同一会话发送 v2 提示词。GPT Pro 收到含 `producer=gpt-pro` 的完整答案，点击回复的“复制”得到带语言标记的 JSON 代码块。 | 隔离 Obsidian 执行“导入已复制的 GPT Pro 回复”成功，再次导入复用原记录。 |
| Gemini · 自动 | 上次的长回复没有补回。复测短问题时，网页回答正确，Zotero 会话只留下网页响应错误。关闭遮住正文的升级弹窗，使用扩展“校准页面”，选定输入框、发送按钮和回答正文容器。校准后，短问题及新的完整 v2 分析都自动回到 Zotero，重新打开会话仍可复制。 | GPT Pro 的整条复制文本在代码块上方多了一行 `JSON`。旧版当场拒绝。更新剪贴板解析并重载隔离插件后，用同一剪贴板直接导入成功。已核对不可变 AI 记录、Markdown 和重复导入复用。 |

两份最终答案都准确给出第 16 页 T-ROBI 的 93.4% 与 95.2%，以及 TOD 的 97.9% 与对照方法的 86.5%。Gemini 新回包还按第 6 节列出了四项局限，已移除首轮答复中误抄的对照列。归档的最终 JSON 文件 SHA-256 前 12 位分别为 ChatGPT 的 `802322b4b5ad` 和 Gemini 的 `ec35e0543b55`。

ChatGPT 在回复中指出收到的 PDF 与提示词中的归档文件哈希不同。实测原 Zotero 附件为 5,036,090 字节，SHA-256 为 `bef03adb3292970aa7a0896199b8dca6f5772b5d9d690bd432ed619ef3d3d087`。网页上传副本为 5,232,698 字节，SHA-256 为 `9f33f6b4f1be67e4ec80f4263564a375ba255c7f6a45cc43c0be6e11b6b340d3`，与 ChatGPT 的报告吻合。用 PyMuPDF 对两份文件逐页比较，24 页的提取文本、页面尺寸及 72 dpi 渲染像素完全一致，均未发现注释。交接字段校验的是本地归档文件的身份。

### 12 月 3 日图文精读与追问归档

在原隔离 Vault 中重新加入 arXiv:2503.03726v2，生成 8 张带原文图注、PDF 页码和原图来源的本地裁剪，图号为 1、2、5、6、11、12、13、14。分析页嵌入 ReadPaper 的中文精读，5 个相对路径的 SVG 和历史讨论均可从 Vault 本地解析。在另一份副本中分别导入此前从 ChatGPT、Gemini、DeepSeek 取得的真实首轮回包，每次切换当前分析都保留了历史精读入口。

追问用历史讨论的离线样例验证，模型字段明确标记为验收回放。实验补充可从 Zotero 的当前 Markdown 读取；重复导入同一条后，Vault 日志、临时 ReadPaper checkout 的精读和讨论日志各保留一份。正式 ReadPaper checkout 保持干净。本次没有通过三家网页重新生成追问，网页内嵌位图也未作为可复制附件验收。

另在独立 Obsidian 配置中加载打包的 PaperFlow 插件。Obsidian 实际解析到 8 个原图链接、5 个历史配图链接，中文精读渲染出 4 张 Markdown 表。通过已加载插件运行目录同步、导入真实 ChatGPT 首轮和回写追问，更新后的本机档案会在首轮导入时自动匹配；再次写入追问复用原记录。Zotero Core 返回的 Markdown 包含该实验补充和 8 个原图引用。本地完整 Python 测试 473 项通过，5 项 Windows 专属测试跳过，9 套 JavaScript 集成测试全部通过。
