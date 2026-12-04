# PaperFlow 1.7.0 正式包在 Mac 上的首次安装与标注验收

在 Apple Silicon Mac 上使用 GitHub Release 的原始安装包完成验收。全新的 Zotero 10.0.9 配置会将安装器放入的 PaperFlow 插件列为禁用。在「工具 → 插件」打开一次「PaperFlow for Zotero」后，插件自动连接所选库的 Core，论文及 PDF 随即出现在 Zotero。用户无需输入 Core 地址或 token。Obsidian 打开同一目录并信任社区插件后，可以阅读论文、查看来自 Zotero 的高光及其后续修改。

## 安装包与环境

| 项目 | 实测值 |
| --- | --- |
| 正式安装包 | [PaperFlow-Offline-Installer-1.7.0.zip](https://github.com/threeyang3/PaperRead/releases/download/v1.7.0/PaperFlow-Offline-Installer-1.7.0.zip) |
| SHA-256 | `685635839e230ce9b73a9e169c8a00640f28bc25a1a79f198f0c2d648f7d5b21`，与发布页校验文件一致 |
| 发行提交 | `5735747c0932502318828ccde4faa42adde78698` |
| 宿主 | macOS 26.6，Apple Silicon，临时 HOME 和带中文、空格的临时论文库 |
| 原生应用联测 | 同一台机器上的隔离 macOS 26.6.2 虚拟桌面，使用本机的 Zotero 10.0.9 和 Obsidian 1.14.4 应用包，Obsidian 应用代码版本为 1.15.1 |

宿主验证覆盖正式安装入口、安装器准备的 Python 3.13.18 与 Git 2.56.1、ReadPaper 克隆和导入。目录选择器和两个原生应用的交互均在无窗口的虚拟机内执行，使用独立应用配置和测试数据。日常软件、论文库和桌面焦点均未用于验收。整个过程在本机执行。

## 选库、自动连接和首次启用

1. 启动正式包里的 `Install PaperFlow.app`，在系统目录选择器选定 `/Users/admin/PaperFlowAcceptance/Vault`。核对 Zotero 配置中的绑定路径、论文库中的安装回执，以及安装后的 XPI 和 Obsidian 插件代码，它们分别与正式包内的对应文件一致。
2. 在有测试观察插件的配置中，先停止该库的 Core，再启动真实 Zotero。已启用的 PaperFlow 插件成功唤起 Core，通过受保护的接口验证连接。测试观察插件用于读取原生应用状态、在 Reader 中创建高光并编辑评论，PaperFlow 的发行代码未做修改。
3. 另用空白 Zotero 配置和空白数据库复测首次使用。在已登记的全新配置中再次运行同一安装器，绑定原先选定的库。此次使用 Zotero 默认插件策略，仅安装正式 XPI。启动后插件管理器显示 **Disabled**，插件记录为 `foreignInstall=true`、`userDisabled=true`，论文尚未导入。
4. 在 Zotero「工具 → 插件」打开 **PaperFlow for Zotero** 的开关。保持同一 Zotero 会话，未填写连接设置或触发手动同步。论文自动进入 PaperFlow 分类，出现 PDF 和分析 Markdown 附件。PDF 的 SHA-256 与所选库一致。[首次启动截图](macos-1.7.0/zotero-first-start.png)

## 论文、PDF 和标注

验收使用 ReadPaper 归档论文 *Active 6D Pose Estimation for Textureless Objects using Multi-View RGB Frames*，统一标识为 `arxiv:2503.03726`。两个客户端使用同一篇论文，原文 PDF 的 SHA-256 为 `bef03adb3292970aa7a0896199b8dca6f5772b5d9d690bd432ed619ef3d3d087`。

| 检查 | 实际结果 |
| --- | --- |
| Zotero Reader | 打开已核对哈希的 PDF，经 Zotero 原生标注接口在第 1 页创建黄色高光。摘录为 `Active 6D Pose Estimation for`，标注键为 `LF33GUJR`。 |
| 新增和修改 | 等待摘录、初始评论和标注键出现在所选库后，再在 Zotero 编辑同一条评论。新文本末尾的 `（已补充）` 自动出现在同一条镜像中。 |
| Obsidian 论文页 | 在原生阅读视图打开 `10 Papers/2025/` 下的论文页，读取正文标题及元数据中的论文标识。[论文页截图](macos-1.7.0/paper-render.png) |
| Obsidian 标注页 | 在 `60 Annotations/arxiv_2503.03726/index.md` 的阅读视图读到摘录和更新后的评论。镜像包含页码和返回 Zotero 论文条目的链接。[标注页截图](macos-1.7.0/annotation-render.png) · [评论截图](macos-1.7.0/annotation-detail.png) |
| 阅读工作区 | 从论文页执行 PaperFlow 的「打开论文阅读工作区」，核对已打开的 PDF 与标注页路径均属于这篇论文。[工作区截图](macos-1.7.0/workspace-render.png) |

## 确认的显示问题

Obsidian 标注页上方仍显示 `annotation_count: 0` 和「暂无标注」，同页下方「Zotero Reader 标注（只读镜像）」已显示一条高光及更新后的评论。1.7.0 的计数和空状态只考虑 PaperFlow 自身的标注，容易让用户误以为 Zotero 同步失败。

## 修复后复测（本地构建，尚未发布）

使用上述 SHA-256 的正式包中所附的 Core 在临时库创建一条 Zotero 镜像，复现了计数为零且页面同时显示高光的现象。在原页添加个人笔记后，改用本地重新构建的安装包内的 Core 执行索引重建。预览给出一条标注，旧页保持原样。应用后计数为 1，「暂无标注」消失，个人笔记保留。随后更新评论，计数仍为 1。删除高光后计数归零，「暂无标注」重新出现。

首次启用说明已写入本地构建的 macOS arm64 安装器和包内说明文件，给出「工具 → 插件 → PaperFlow for Zotero」的开关位置。此次复测验证发布包升级后的文件内容与命令结果，均在后台执行。上方截图记录的是 1.7.0 正式版的原生应用验收。
