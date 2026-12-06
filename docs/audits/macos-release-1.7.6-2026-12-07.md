# PaperFlow 1.7.6 安装包验收

2026 年 12 月 7 日在 Apple Silicon Mac 上，解压桌面安装包，直接运行应用内的 macOS 启动器，用 `--vault` 指定带中文和空格的临时库。测试使用隔离的用户主目录、Zotero 配置及本地 ReadPaper 副本，复用了缓存的 Python 和 Git。

- 启动器准备了 1.7.6 运行环境并初始化论文库。通过所选库的令牌访问 Core 成功。Obsidian 插件与 Zotero XPI 版本均为 1.7.6，配置中的 XPI 与独立下载附件逐字节相同。
- 安装器准备了阅读助手扩展和 Edge 的 NativeMessagingHosts 注册文件。注册文件所允许的扩展标识与 manifest 公钥一致。通过注册的可执行文件完成了一次原生消息请求与响应，浏览器端使用安装后的扩展代码和空标签列表夹具。
- 通过正式 XPI 中的客户端只读查询日常 Edge，阅读助手返回就绪和 3 个 ChatGPT 标签。已加载的扩展、临时用户目录安装的扩展、独立 ZIP 中的 manifest 和后台脚本逐字节相同。
- 两篇论文的真实网页续聊、正式 Papers 归档、三页 ChatGPT 与一页 Gemini 的恢复及焦点记录，见[12 月 6 日的日常工作流验收](macos-reader-thread-routing-2026-12-06.md)。本次安装包验收没有产生新的论文问答。

本轮通过命令行传入已选目录。Windows、Linux 的桌面界面和 macOS 的目录选择框未在此轮操作。
