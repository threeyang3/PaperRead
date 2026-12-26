# PaperFlow MCP 服务端

这个目录是 HTTP 服务、公开索引更新器和独立发布器的维护入口。它使用独立的 Python 环境。桌面版 wheel、安装包和 Zotero 插件不需要这些依赖。合入 PaperRead 只触发检查，线上部署单独执行。论文数据、分析与讨论保存在 [ReadPaper](https://github.com/threeyang3/ReadPaper)。

## 从查询到发布

1. `src/snapshot.py` 获取同一个 Git 提交的目录和分析索引，校验通过后原子替换公开快照。发布后由 path unit 触发，timer 每六小时兜底。查询进程通过 `src/library.py` 和 `src/server.py` 检索快照。
2. 两个入口都运行 `src/records.py run`，主入口监听本机 17982，Gemini 入口设置 `PAPERFLOW_GEMINI=1` 并监听本机 17986。经反向代理访问 HTTPS 路径 `/paperflow/records/mcp`。两个入口分别保管 OAuth 状态和预览，使用不同的 issuer 和 resource。
3. 主入口允许匿名查询公开索引。Gemini 入口要求登录。私人记录查询需本人授权。主入口沿用已批准 ChatGPT 连接的发布权限。其他连接只有在单独获准发布时才能写入。授权操作见 `src/records.py --help`。撤销单个连接时选择对应入口和客户端，避免撤销其他连接。
4. 只有在用户明确要求公开保存或修订时，才使用 `prepare_record` 预览、`publish_record` 提交。两个入口共用记录库和发件队列，按版本检查冲突。发布失败需查看 `publication_status`，再决定是否调用 `retry_publication`。一般讨论、私有 PDF、私人笔记和凭据不应进入发布内容。
5. `src/publisher.py` 由单独的系统用户运行。它使用仅限 ReadPaper 的部署密钥，在独立工作区应用变更，并核对工作流、文件类型、路径与实际差异。部署密钥能写整个数据仓库，不能靠目录名称限制权限。MCP 进程无需持有该密钥。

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
