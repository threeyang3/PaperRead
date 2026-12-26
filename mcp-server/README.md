# PaperFlow MCP 服务端

这个目录是 HTTP 服务、公开索引更新器和独立发布器的维护入口。它使用独立的 Python 环境。桌面版 wheel、安装包和 Zotero 插件不需要这些依赖。合入 PaperRead 只触发检查，线上部署单独执行。论文数据、分析与讨论保存在 [ReadPaper](https://github.com/threeyang3/ReadPaper)。

## 从查询到发布

1. `src/snapshot.py` 获取同一个 Git 提交的目录和分析索引，校验通过后原子替换公开快照。发布后由 path unit 触发，timer 每六小时兜底。查询进程通过 `src/library.py` 和 `src/server.py` 检索快照。
2. 两个入口都运行 `src/records.py run`，主入口监听本机 17982，Gemini 入口设置 `PAPERFLOW_GEMINI=1` 并监听本机 17986。经反向代理访问 HTTPS 路径 `/paperflow/records/mcp`。两个入口分别保管 OAuth 状态和预览，使用不同的 issuer 和 resource。
3. 主入口允许匿名查询公开索引。Gemini 入口要求登录。私人记录查询需本人授权。主入口沿用已批准 ChatGPT 连接的发布权限。其他连接只有在单独获准发布时才能写入。授权操作见 `src/records.py --help`。撤销单个连接时选择对应入口和客户端，避免撤销其他连接。
4. 用户要求预览时，只生成临时预览并展示结果。用户核对并明确确认公开发布后，才在原入口调用 `publish_record`，传入已核对的 `plan_id`。两个入口共用记录库和发件队列，按版本检查冲突。发布失败需查看 `publication_status`，仅在用户明确要求重试后调用 `retry_publication`。一般讨论、私有 PDF、私人笔记和凭据不应进入发布内容。
5. `src/publisher.py` 由单独的系统用户运行。它使用仅限 ReadPaper 的部署密钥，在独立工作区应用变更，并核对工作流、文件类型、路径与实际差异。部署密钥能写整个数据仓库，不能靠目录名称限制权限。MCP 进程无需持有该密钥。

## Gemini 工具列表

Gemini 只读授权列出 9 项只读操作，包括 5 项论文查询和 4 项个人记录查询。获准发布的连接另有 5 项写入操作。新建分析或讨论用 `preview_new_record`，追加或替换正文用 `preview_record_edit`，将旧版恢复为新版本用 `preview_record_restore`。另两项是 `publish_record` 和 `retry_publication`。

预览有效期为 10 分钟。验证 Gemini 调用时只请求预览，核对服务返回的 `status=preview` 和 `plan_id` 后停止。仅凭关联应用中的工具列表无法确认调用成功。主入口保持原有的 `prepare_record`、`publish_record` 和 `retry_publication`。Gemini 入口仍兼容旧客户端缓存的 `prepare_record`，新列表不再展示它。

Gemini 提交后立即返回当前状态。收到 `saved=true` 和 `status=pending` 表示该版本已保存并排队。稍后按 `note_id` 和 `revision` 查 `publication_status`。只有 `published` 和相应的提交号、链接才能确认已公开。页面超时或回答与工具结果不一致时，先用 `list_records` 或 `record_history` 查实，避免重复建档。主入口仍可等候最多约 8 秒获取发布回执。

### Gemini 查询与计时

- 查公开索引时，`library_status` 直接返回论文数、条目数、版本和快照时间。搜索标题、编号或正文用 `search_papers`，默认每页 3 条。需要同时阅读分析时可传 `include_analysis=true`，每页至多 3 条，各含命中章节开头至多 1200 字符。命中位置可能在章节中部，匹配片段仍保留。后续调用 `read_analysis` 时沿用结果的 `id`（传入 `paper_uid`）、`entry_id`、`section` 及 `analysis.next_offset`，或转到 `analysis.next_section` 的开头。默认每段 1600 字符。
- 已知论文编号时可直接 `fetch`，默认返回论文资料、来源和章节数。传 `full=true` 可读完整章节目录和校验值。公开分析不等同于论文正文。
- 查本人记录时 `list_records(include_excerpt=true)` 每页最多 5 条，含每条正文开头最多 600 字符。若 `excerpt_truncated` 为真，按同一 `note_id` 和 `revision` 用 `get_record(offset=600)` 续读，默认每页 1200 字符。只核对版本或发布状态时保留默认列表即可。
- `profile=gemini` 的计时日志使用单调时钟，`ms` 表示工具分发与执行耗时，或 `tools/list` 组装耗时。只记录预定义工具名、结果、时间或工具数。浏览器、网络、OAuth 验证及模型等待时间要另测。主入口的参数、默认页长和返回字段保留原样。

## 回归测试

`test_gemini` 验证配对、工具参数、只读边界、即时回执、重复提交和重试。`test_gemini_roundtrip` 复用发布测试，模拟 Gemini 完成授权和刷新，验证两种记录、追加、替换、恢复及版本冲突。它依赖下文的 `READPAPER_TEST_DIR`，仅允许本地 Git 文件传输。

## 离线验证

在本目录用 Python 3.12 创建隔离环境。Git 测试使用本地临时仓库，授权测试使用合成身份和临时数据库。不要提供线上凭据。

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install --require-hashes -r requirements.lock
PYTHONPATH=src .venv/bin/python -B -m unittest discover -s tests
```

若本机有已审核的 ReadPaper Git 工作副本，可在最后一条命令前设置 `READPAPER_TEST_DIR` 指向该副本，额外验证真实索引、归档编辑和本地发布往返。不要把该副本放到 PaperRead 中。

## 部署文件与在线数据

仓库只包含源码、测试、锁文件、服务与反向代理模板。以下命令仅在仓库外生成待比较的副本。将两个示例域名分别替换为已有的主域名和 Gemini 域名。输出目录必须尚未创建。

```sh
python3.12 ops/stage.py /tmp/paperflow-review --main primary.example.net --gemini secondary.example.net --label mcp-host
```

- 比对生成的 `src/` 与两个运行目录中的对应模块，核对 issuer、回调和代理 Host。不要根据请求头动态推断授权域名。模板保留了不同的运行账户和目录隔离。
- 发布器还依赖单独审核的 ReadPaper `scripts/build_catalog.py`。在部署目录将其作为 `build_catalog.py` 提供，核对 `archive_edit.BUILDER_SHA256`。上游脚本或工作流变化时先审查，不自动更新信任值。
- 生产密钥、SSH 主机校验文件、OAuth 库、记录库、预览、队列、回执、会话、快照与日志均由服务器另外保管。不要将运行目录反向整体拷贝到 Git。更新前备份代码和状态，保留两个入口的授权库、站点路径和发布账户。
- 检查两个入口的授权发现、匿名访问边界、现有授权查询、记录历史及服务健康。用隔离测试验证发布，避免向公开库写入测试内容。线上授权和发布状态不能从应用仓库恢复。

客户端维护见[服务器与本机的分工](../docs/architecture.md#服务器与本机的分工)。
