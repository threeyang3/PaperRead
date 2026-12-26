# PaperFlow 公开资料后台任务

这是可选的 Linux 服务，和 [MCP](../mcp-server/README.md) 分开部署。它没有 HTTP 端口。桌面端默认仍可单独工作。开启后，Mac 关机期间服务器继续发现论文、检查版本、更新公开清单及处理已经收到的获准发布任务。

| 任务 | 时间 | 输入和输出 |
| --- | --- | --- |
| `pf-plan` | 每 5 分钟 | 匿名核对公开 ReadPaper 身份和 main。仅提交变化时重建清单。每篇根据目录树和目录项生成标识，带 MCP 记录的论文优先。 |
| `pf-discovery` | 北京时间每天 09:15 起，错峰最多 2 分钟 | 用公开目录查询 arXiv 的版本和机器人学习方向的候选论文。只生成建议，保留在读版本。 |
| `pf-bridge` | 客户端主动连接 | 一次 SSH 请求处理一份限定结构的 JSON。进度文件只含随机设备代号对应的公开提交和已完成、暂停、待处理标识。 |
| `pf-turns` | 每分钟检查队列 | 用既有独立发布账户处理一轮已获准的 GPT Pro 追问。限定目标仓库、工作流、目录、版本和索引。确认提交后返回回执，客户端领取时清掉已发布正文。 |

**数据边界**　自动同步不发送附件、书库、个人笔记、浏览器会话、绝对路径、失败详情或私有论文信息。接收进程无权使用发布密钥。只有在本机已开启自动公开追问时，公开目录内的论文才可提交一轮经检查的公开问答及关联字段。公开授权与云端绑定两个时间点之前的内容、未公开论文和无法核实的信息需要人工复核。过滤规则不能判断文字是否涉及个人隐私，请只在适合公开的对话中开启自动发布。MCP 自身的授权与预览流程不变。

## 初次部署

需要 Linux、systemd、Python 3.12、Git、OpenSSH，以及按 MCP 发布说明准备好的专用发布账户、主机信任和仓库部署密钥。所有机密留在原发布账户的受限目录中。不要将凭据、生产状态或含问答的队列打包进发布物。以下操作在本项目根目录进行。

1. 离线验证。测试使用合成输入和本地 Git。
   ```sh
   PYTHONPATH=mcp-server/src:src/paperflow python3 -B -m unittest discover -s cloud-worker
   ```
2. 仅首次运行 `sudo sh cloud-worker/ops/prepare.sh`，创建独立用户组和数据目录。检查系统服务里的路径和资源限制。发布程序需要一份独立审核的 ReadPaper 构建脚本，其 SHA-256 必须匹配 `mcp-server/src/archive_edit.py` 中的固定值。勿执行从论文资料中取出的脚本。
3. 安装经过测试的文件。此例使用已有 MCP 发行目录中的构建脚本，先核对其摘要。部署时应使用受信、只读的发行副本。
   ```sh
   set -eu
   builder=/opt/paperflow-write/build_catalog.py
   test "$(sha256sum "$builder" | cut -d' ' -f1)" = ea32ea4f7396d92fa9a249ffcc84a1bab4d0ac4a3527fc888092707db28997d8
   sudo install -m 0644 cloud-worker/planner.py cloud-worker/discovery.py cloud-worker/bridge.py cloud-worker/turns.py \
       src/paperflow/cloud_turn.py mcp-server/src/snapshot.py mcp-server/src/library.py /opt/pf-cloud/bin/
   sudo install -g paperflow-publish -m 0640 mcp-server/src/publisher.py mcp-server/src/archive_edit.py \
       mcp-server/src/library.py "$builder" /opt/pf-cloud/publish/
   sudo install -m 0644 cloud-worker/ops/*.service cloud-worker/ops/*.timer /etc/systemd/system/
   sudo systemd-analyze verify cloud-worker/ops/*.service cloud-worker/ops/*.timer
   sudo systemctl daemon-reload
   sudo systemctl start pf-plan.service
   sudo systemctl start pf-discovery.service
   sudo systemctl enable --now pf-plan.timer pf-discovery.timer pf-turns.timer
   ```
4. 让已有的受信 SSH 账户能以 `pf-bridge` 身份无交互执行 `sudo -n -u pf-bridge /usr/bin/python3 -IB /opt/pf-cloud/bin/bridge.py`。只需这一条命令。无需开放网络监听、启用代理转发或给接收账户 Git 权限。
5. 在使用 OpenSSH 的 POSIX 桌面上，用新版 Core 的 Python 绑定已初始化的 Vault。先确认本机 SSH 配置已有主机别名、已核验主机指纹，且后台可免交互登录。绑定前先让 ReadPaper 指向干净的公开 HTTPS `origin/main`，并开启[自动同步](../docs/readpaper.md)。
   ```sh
   python -m paperflow.cloud_bridge --vault "<Vault>" --host "<SSH alias>"
   ```
   绑定保存在本机用户配置目录 `~/.config/paperflow/cloud/` 下，文件名是 Vault 绝对路径的 SHA-256，权限为 0600。绑定不授予公开发布权限。Core 每约五分钟检查，空闲时跳过 Git 拉取和批量文件校验。首次同步和调度可分轮完成，发现报告位于 Dashboard 的 `PaperFlow Discovery.md`。该页若有手动修改，Core 会保留原文件。

## 排查与停用

- 查看 `systemctl list-timers 'pf-*'` 和三个后台任务的最近运行结果。无问答时发布任务的启动条件不成立是正常状态。检查磁盘空间及目录权限，日志不要输出请求正文。
- 检查 `paperflow readpaper auto-sync status --vault "<Vault>"`。清单超过一小时、主分支不一致、SSH 不可用或工作副本有本地修改时，保留最后成功的资料。请先核对本地修改，避免强制重置。新版本不会自动覆盖旧 PDF。
- 如需停用，先暂停发布和自动同步，核对在途任务与回执。暂停客户端无法撤销服务器已经接收的任务。本机移走对应绑定文件后可以恢复原有的只读自动同步。已绑定云端的发布任务不会自动切回本机 Git 写入。切换发布目标需要重新明确启用并复核待发项。升级或回退前保留数据目录及回执。
- 只停止这里的三个 timer 即可暂停生成清单、发现和发布，无需重启网站或 MCP。旧版 Core 不认识云端回执，回退前应暂停发布并确认两端队列均已排空。
