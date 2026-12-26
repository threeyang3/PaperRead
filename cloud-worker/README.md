# PaperFlow 公开资料后台任务

这是可选的 Linux 服务，和 [MCP](../mcp-server/README.md) 分开部署。它没有 HTTP 端口。桌面端默认仍可单独工作。开启后，Mac 关机期间服务器继续发现论文、检查版本、更新公开清单及处理已经收到的获准发布任务。

| 任务 | 时间 | 输入和输出 |
| --- | --- | --- |
| `pf-plan` | 每 5 分钟 | 匿名核对公开 ReadPaper 身份和 main。仅提交变化时重建清单。每篇根据目录树和目录项生成标识，带 MCP 记录的论文优先。 |
| `pf-discovery` | 北京时间每天 09:15 起，错峰最多 2 分钟 | 用公开目录查询 arXiv 的版本和机器人学习方向的候选论文。只生成建议，保留在读版本。 |
| `pf-bridge` | 客户端主动连接 | 一次 SSH 请求处理一份限定结构的 JSON。进度文件只含随机设备代号对应的公开提交和已完成、暂停、待处理标识。 |
| `pf-turns` | 每分钟检查队列 | 用既有独立发布账户处理一轮已获准的 GPT Pro 追问。限定目标仓库、工作流、目录、版本和索引。确认提交后返回回执，客户端领取终态回执时清理排队正文。 |
| `pf-snapshot.path` | 公开目录文件变化时 | 通知原有 `paperflow-refresh.service` 刷新 MCP 公开快照。保留发布后的刷新通知和定时兜底。 |
| `pf-journal-check` | 每 15 分钟 | 以只读方式对比 MCP 修订编号、发件文件和发布回执，仅输出状态计数。异常时本轮服务返回失败，等待复核。 |

**数据边界**　自动同步不发送附件、书库、个人笔记、浏览器会话、绝对路径、失败详情或私有论文信息。接收进程无权使用发布密钥。只有在本机已开启自动公开追问时，公开目录内的论文才可提交一轮经检查的公开问答及关联字段。公开授权与云端绑定两个时间点之前的内容、未公开论文和无法核实的信息需要人工复核。过滤规则不能判断文字是否涉及个人隐私，请只在适合公开的对话中开启自动发布。MCP 自身的授权与预览流程不变。

## 初次部署

需要 Linux、systemd、Python 3.12、Git、OpenSSH，以及按 MCP 发布说明准备好的专用发布账户、主机信任和仓库部署密钥。所有机密留在原发布账户的受限目录中。不要将凭据、生产状态或含问答的队列打包进发布物。以下操作在本项目根目录进行。

1. 离线验证。测试使用合成输入和本地 Git。
   ```sh
   PYTHONPATH=mcp-server/src:src/paperflow python3 -B -m unittest discover -s cloud-worker
   PYTHONPATH=mcp-server/src python3 -B -m unittest discover -s mcp-server/tests -p 'test_publisher*.py'
   ```
2. 仅首次运行 `sudo sh cloud-worker/ops/prepare.sh`，创建独立用户组和数据目录。检查系统服务里的路径和资源限制。发布程序需要一份独立审核的 ReadPaper 构建脚本，其 SHA-256 必须匹配 `mcp-server/src/archive_edit.py` 中的固定值。勿执行从论文资料中取出的脚本。
3. 先按下文说明确认 MCP 发布进程也使用 1.8 的 `publisher.py`，再安装经过测试的文件。此例使用已有 MCP 发行目录中的构建脚本，先核对其摘要。部署时应使用受信、只读的发行副本。
   ```sh
   set -eu
   builder=/opt/paperflow-write/build_catalog.py
   test "$(sha256sum "$builder" | cut -d' ' -f1)" = ea32ea4f7396d92fa9a249ffcc84a1bab4d0ac4a3527fc888092707db28997d8
   sudo install -m 0644 cloud-worker/planner.py cloud-worker/discovery.py cloud-worker/bridge.py cloud-worker/turns.py cloud-worker/journal_health.py \
       src/paperflow/cloud_turn.py mcp-server/src/snapshot.py mcp-server/src/library.py /opt/pf-cloud/bin/
   sudo install -g paperflow-publish -m 0640 mcp-server/src/publisher.py mcp-server/src/archive_edit.py \
       mcp-server/src/library.py "$builder" /opt/pf-cloud/publish/
   sudo install -m 0644 cloud-worker/ops/*.service cloud-worker/ops/*.timer cloud-worker/ops/*.path /etc/systemd/system/
   sudo systemd-analyze verify cloud-worker/ops/*.service cloud-worker/ops/*.timer cloud-worker/ops/*.path
   sudo systemctl daemon-reload
   sudo systemctl start pf-plan.service
   sudo systemctl start pf-discovery.service
   sudo systemctl start pf-journal-check.service
   sudo systemctl enable --now pf-plan.timer pf-discovery.timer pf-turns.timer pf-journal-check.timer pf-snapshot.path
   ```
4. 让已有的受信 SSH 账户能以 `pf-bridge` 身份无交互执行 `sudo -n -u pf-bridge /usr/bin/python3 -IB /opt/pf-cloud/bin/bridge.py`。只需这一条命令。无需开放网络监听、启用代理转发或给接收账户 Git 权限。
5. 在使用 OpenSSH 的 POSIX 桌面上，用新版 Core 的 Python 绑定已初始化的 Vault。先确认本机 SSH 配置已有主机别名、已核验主机指纹，且后台可免交互登录。绑定前先让 ReadPaper 指向干净的公开 HTTPS `origin/main`，并开启[自动同步](../docs/readpaper.md)。
   ```sh
   python -m paperflow.cloud_bridge --vault "<Vault>" --host "<SSH alias>"
   ```
   绑定保存在本机用户配置目录 `~/.config/paperflow/cloud/` 下，文件名是 Vault 绝对路径的 SHA-256，权限为 0600。绑定不授予公开发布权限。Core 每约五分钟检查，空闲时跳过 Git 拉取和批量文件校验。首次同步和调度可分轮完成，发现报告位于 Dashboard 的 `PaperFlow Discovery.md`。该页若有手动修改，Core 会保留原文件。

## 1.8 升级顺序

1. 停止发起新的公开写入，核对两端没有在途任务。备份应用版本、授权库、修订库、待发布任务和回执。暂停 `pf-turns.timer`，确认 `pf-turns.service` 已退出。已经部署的主机无需再次运行 `prepare.sh`。
2. 两份 `publisher.py` 必须来自同一构建，分别部署到 `/opt/paperflow-write/` 和 `/opt/pf-cloud/publish/`。安装前核对文件摘要，保留原有权限，以同目录暂存后重命名的方式替换。仅重启 `paperflow-publish.service`，确认其运行正常。服务启动会创建 `/var/lib/paperflow-publish/repository.lock`，所有者应为 `paperflow-publish`，模式 0600。两个发布进程沿用专用发布账户和各自独立的工作目录，在准备 Git 工作树之前取得同一个仓库锁。请勿删除、截断或替换运行中的锁文件。第二个发布器只读打开此文件，锁缺失时停止该笔发布。
3. 以相同方式替换 `/opt/pf-cloud/bin/` 中的 `turns.py`、`bridge.py`，添加 `journal_health.py`。检查并安装 `pf-journal-check.service`、`pf-journal-check.timer` 和 `pf-snapshot.path`。按上面的步骤重新加载 systemd、验证一次对账结果并启动定时器。无需变更 MCP 授权、反向代理或网站进程。
4. 通过 `systemctl is-active paperflow-publish.service pf-snapshot.path pf-journal-check.timer pf-turns.timer` 和 `journalctl -u pf-journal-check.service -n 5` 检查状态。恢复客户端前先核对其协议与版本。若需回退，先停止投递，保存终态、重试记录和授权配置。旧版不理解 1.8 的显式重试标记，禁止在未确认的队列上直接混用两个版本。

## 发布故障恢复

- 公开写入采用正常快进推送。若推送响应丢失，先查询分支头。主分支已前移时，最多检查最近 8 层提交历史是否包含目标提交。无法确认时交给人工复核，不会强推。核对时区分修订已提交与当前正文是否已被后续修订更新。
- **MCP 网页写入**　每轮对账只读取修订编号与元数据。计数 `unqueued` 表示已保存、缺发件文件和回执，`stalled` 表示待发布超过一小时，`invalid` 表示文件或回执异常。请在已授权的 MCP 入口查询 `publication_status`。确认内容、最新修订和远端状态并获得明确授权后，再对可重试的记录使用 `retry_publication`。单个损坏回执会阻止该记录继续发布，其他记录仍可处理。先保留损坏文件，再按真实提交和备份恢复，切勿为消除告警批量重发。
- **桌面追问**　失败后服务器等 180 秒再试一次。最终失败时保留回执和本机待复核记录，客户端停止轮询。检查 `paperflow readpaper publication status --vault "<Vault>"`，核对远端与原问答，确认仍应公开后可执行 `paperflow readpaper retry-turn "<任务编号>" --vault "<Vault>" --confirm-public`。必须沿用原编号和相同内容摘要，且通过当前的授权检查。普通重新投递不能解除失败，重复查询成功回执不创建新提交。

## 排查与停用

- 查看 `systemctl list-timers 'pf-*'` 和各后台任务的最近运行结果。无问答时发布任务的启动条件不成立是正常状态。检查磁盘空间及目录权限，日志不要输出请求正文。
- 检查 `paperflow readpaper auto-sync status --vault "<Vault>"`。清单超过一小时、主分支不一致、SSH 不可用或工作副本有本地修改时，保留最后成功的资料。请先核对本地修改，避免强制重置。新版本不会自动覆盖旧 PDF。
- 如需停用，先暂停发布和自动同步，核对在途任务与回执。暂停客户端无法撤销服务器已经接收的任务。本机移走对应绑定文件后可以恢复原有的只读自动同步。已绑定云端的发布任务不会自动切回本机 Git 写入。切换发布目标需要重新明确启用并复核待发项。升级或回退前保留数据目录及回执。
- 停止 `pf-plan.timer`、`pf-discovery.timer` 与 `pf-turns.timer` 即可暂停对应的清单、发现与追问发布任务，无需重启网站或 MCP。旧版 Core 不认识云端回执，回退前应暂停发布并确认两端队列均已排空。

### 四端版本核对

在有权读取服务器上两份公开索引的维护会话中运行下列命令。用 ReadPaper 公开仓库 main 的完整提交号替换第一个参数，第二个参数取自客户端 `paperflow readpaper health --summary --vault "<Vault>"` 的 `revision`。切勿使用应用仓库的提交号。

```sh
python3 -IB cloud-worker/revision_health.py --public "<ReadPaper main>" --desktop "<PaperFlow revision>"
```

命令只读取计划清单与 MCP 快照，输出各端提交号、服务器两份索引的时间和异常项。任何一端提交不一致、清单超过 15 分钟或快照超过 7 小时未核验都会返回非零状态。两个参数均可省略，省略后只比较已知版本，无法推断缺席一端的实际状态。发现差异先检查相应的刷新任务，避免重复保存资料。
