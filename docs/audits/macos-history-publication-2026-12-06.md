# 正式 Papers 库历史问答自动补发验收

2026 年 12 月 6 日在日常 Mac 上，用本地开发版 Core 连接正式 Papers 和 ReadPaper 的 `main`。GitHub 正式安装包仍为 v1.7.4。复测从安装到网页核对均在后台完成，Zotero 保持原进程。监测期间 Zotero、Edge 和 Obsidian 的激活事件为零。

| 操作 | 两份公开笔记和索引均已收录 | 发现缺少 | ReadPaper 新增提交 |
| --- | ---: | ---: | ---: |
| 为现有正式库开启历史问答核对 | 7 | 2 | 2 |
| 暂停后恢复自动发布 | 9 | 0 | 0 |
| 更换为经过状态查询修复的 Core 并重启 Core | 9 | 0 | 0 |

HIL-SERL 的 7 组原始问答全部保留。本地问答文件的 SHA-256、远端精读与讨论日志的文件内容、两份分析索引条目在补发前后一致。刷新到新的 `main` 后，阅览室仍显示原来的 7 个问题，顺序一致。[HIL-SERL 讨论日志](https://readpaper-reader.threeyang9.workers.dev/#paper=arxiv%3A2410.21845&entry=papers%2Fpaperflow%2Freader%2Farxiv-2410.21845%2Fnotes%2Fdialogue.md)

TacForeSight 缺少同一问题的 Gemini、ChatGPT 两条不同回答。Core 自动为每条回答提交一次，保留原 Feed 精读并更新 GPT Pro 精读、讨论日志及索引。直接打开公开讨论日志可以看到两种来源。两次后续核对均以 `f9240d5` 结束，待发队列为空。[两次自动提交](https://github.com/threeyang3/ReadPaper/compare/8894d4b9d3e0ce0a64cb97d8d0916ed608b51382...f9240d5cf014a72d8eb52dd75dcdf068b5240ba2) · [TacForeSight 讨论日志](https://readpaper-reader.threeyang9.workers.dev/#paper=arxiv%3A2606.11184&entry=papers%2Fpaperflow%2Farxiv%2Farxiv-2606.11184%2Fnotes%2Fgpt-pro%2Fdialogue.md)

临时库回归覆盖启用前及暂停期间的旧答、远端不可用后的重试、只缺讨论日志或索引条目的修复、重复启用和 Core 恢复。完整 Python 套件通过 499 项、跳过 5 项；9 套 JavaScript 集成测试通过。日常 Core 所用开发版 wheel 的 SHA-256 为 `5dee284bfe6c96ae7e8522b88b4f1636b559e33141470dc7d9330d81dbb19e77`。
