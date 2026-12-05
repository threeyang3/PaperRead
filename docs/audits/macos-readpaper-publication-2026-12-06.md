# 日常 Papers 自动发布到公开阅览室

2026 年 12 月 6 日在日常 Mac 的正式 Papers 库开启 GPT Pro 追问发布。安装本地构建的 Core，沿用 1.7.2 的 Zotero 插件。Core wheel 的 SHA-256 为 `8cf5919152ceef420557db502fcc9b3b873a6df0ef177cdb119065283f7d4af2`。这是本机开发构建。

使用 HIL-SERL（arXiv 2410.21845 v3）此前已归档的执行周期追问。为这条早于启用时间的问答单独补入发布队列。02:49（北京时间），日常 Core 的定时任务自动推送了论文元数据、实验章节、讨论日志和两份索引。[ReadPaper 提交](https://github.com/threeyang3/ReadPaper/commit/01f2296ed07c9e38946474a7afedbafedae80640)

- 刷新公开阅览室前，检索问题正文得到 0 篇；刷新后得到 HIL-SERL 这一篇。目录从 43 篇论文、57 份记录更新为 44 篇、59 份记录。分别打开精读与讨论日志，均显示原问题和执行周期回复。
- 以日常 Zotero 侧栏历史为准，259 字原答在两份 Markdown 和对应的索引正文中各出现一次。原答 SHA-256 为 `daa38b030573c09186f99d8f6a4b0cfc2acd06d7cb45153162adcffe0e0d7270`。此前三条问答仍在 Papers。公开条目使用来源链接。
- ReadPaper 的规范索引重建检查通过，GitHub Actions 对这次提交的运行数为 0。部署和公开核验期间连续监测 Zotero 90 秒，阅读窗口保持隐藏，记录到零次激活。
- 隔离测试从 Zotero 的 Core 导入入口投递新回复，验证首次建档、同一论文的后续追问、重复投递、推送被拒后远端前进再重试，以及暂存的用户文件留在原 checkout。Python 完整套件 494 项通过、5 项跳过，9 套 JavaScript 集成测试通过。
