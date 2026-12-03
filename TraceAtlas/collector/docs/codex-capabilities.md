# Codex 采集能力与 A、F 场景实测

2026-12-02（北京时间），macOS 27.3 / Darwin 27.3.0，Apple Silicon，APFS。测试在新建的无 Git 临时目录进行。PATH 指向 ChatGPT.app 内的 Codex CLI，二进制自报 `0.166.0-alpha.6`，ChatGPT.app 版本为 `26.1029.61003`。工作区写入、测试执行、可见消息和声明核验已在自控的 App Server 线程中贯通。桌面当前聊天的被动订阅和原生 hook 触发保留独立验收状态。[A、F 实测汇总](../evidence/codex/A-F-summary.json)

| 能力 | 状态 | 实际观察与范围 |
| --- | --- | --- |
| CLI 真实 JSONL 会话 | verified | 两个新会话均获得 thread.started、turn.started、item.started/completed、工具命令、返回码、可见回复和 turn.completed。实测写出 `atlas-probe`，其中一次终端还输出 `123`。当前版本的 turn.started 仅带事件类型。包装器透传到 stdin 的原始提示有自己的请求 ID，工具原始 item ID 保留在会话作用域内。参见 [CLI 样例](../evidence/codex/cli-smoke.jsonl)。 |
| CLI 恢复、取消及写前语义 | partial | 本版默认新开 ephemeral 会话。超时和非法 JSONL 用受控进程验证。真实 CLI 的 resume、取消协议及事件早于落盘的保证尚未验证。CLI 进程退出、stderr 和消息终态分别记录。 |
| App Server 本机 stdio | verified | 标准握手、model/list 和 hooks/list 实测可用。导出该版本的 321 份 schema，再实际执行 thread/start、turn/start，取得 threadId、turnId、itemId、用户消息、可见回复增量、工具执行和完成状态。重跑时收到 51 条可见回复增量。参见 [握手](../evidence/codex/app-server-handshake.json)、[schema 字段](../evidence/codex/schema-inventory.json)、[实测协议 ID](../evidence/codex/A-protocol.jsonl)。 |
| 独立 App Server 中的补丁、失败命令和子进程 | verified | 正式 interact 入口提交含文件 ID 和证据 ID 的请求。fileChange 成功产生 patch-probe.txt，随后命令真实退出 7，另一条终端命令启动延迟 0.2 秒的子进程并核对 post-script.txt。磁盘分别读回 patch-ok 和 child-ok。第一次因模型容量不足超时，失败回执和第二次成功回执均保留。参见 [P1 实测](../evidence/codex/P1-live.json)。 |
| 原生 hook 的发现及信任 | partial | `features list` 报告 hooks 启用。普通隔离项目的项目级 .codex/hooks.json 在该环境中返回零条 hook。另在单次启动参数里声明一个 /usr/bin/true 的 SessionStart，hooks/list 将此条列为 sessionFlags / untrusted。测试保留该信任状态。参见 [项目级结果](../evidence/codex/project-hooks.json)、[内联结果](../evidence/codex/hook-trust.json)。 |
| 原生 PreToolUse、PostToolUse、UserPromptSubmit、Stop、中断及子任务 | not_tested | 当前隔离配置下未取得真实触发回执。实现提供只读接收器、项目范围检查和可审核的配置生成器。原生 hook 的重复、后台工具、前镜像、超时语义和移动归因尚待经用户审核的目标客户端验证。 |
| 现有桌面会话、断线重连、子 Agent 的上下文 | not_tested | 本次实际控制的是自建 stdio 进程与新线程，未订阅已有桌面会话。中断或模型超时记录缺口。生产环境恢复旧线程和跨 Agent 关系仍待目标客户端验证。 |

## 场景 A

准备工作区时，sample.py 的值为 A。向真实 Codex 发出一次请求，在该轮中顺序运行七条独立终端命令。每条命令带一次性标识。接收器在真实 item/started 到达后核对完整命令，持久化该次服务端返回的线程、轮次、工具 ID，受控脚本取得对应回执才执行。pytest 插件和写入包装器都接收同一组 ID。每笔写入先持久化前版本、再落盘、重新读取并核对后版本。

| 顺序 | 观察 |
| --- | --- |
| 1、2 | A→B、B→C |
| 3 | pytest 执行单项测试通过 |
| 4、5、6 | C→B、B→D、D→A |
| 7 | pytest 再次执行同一项，通过，有新的 run_id 与 execution_id |

首轮服务端 turn ID 为 `01a235dc-9afb-78e1-9302-abe12b47a112`。五条编辑各有独立版本，重复出现的 B 和 A 各自复用内容哈希。两次运行各有 1 个执行实例。工具 ID 可从协议、编辑、运行和实例一路核对。关闭后校验 SQLite 和全部 13 个引用的内容对象通过。第二个干净工作区中，最终共用的 App Server 适配器独立重跑得到相同计数。测试解释器为 Python 3.11.15，pytest 9.0.2，coverage 7.13.1。[可导入的原始事件与对象](../evidence/codex/A-F.traceatlas.zip) · [离线界面数据](../evidence/codex/A-F.atlas.json) · [独立重跑](../evidence/codex/A-F-repeat.json)

`captured_prewrite` 的结论限于这些受控、串行的写入。一般 shell、编辑器及子进程造成的磁盘变化仍由独立文件探针观察。工具开始和结束只证明对应工具生命周期。对多个可能写者或中途改写不明的路径，需要保留独立观察与缺口。

## 场景 F

选中的文件及其原始证据 ID 随实际请求发送，随后保存了 accepted、真实回答事件 ID 和 completed 回执。对同一实测运行追加明确标为 synthetic 的“171 passed”样本。其 run_id 明确，范围已知。对照结果为 contradicted，插件实际报告该运行 1 项通过，全库真实执行总数在核验前后均为 2。示例手工观察拥有独立的 synthetic 反馈记录。真实用户尚未提供该夹具的实机反馈。[声明对照与来源](../evidence/codex/A-F-summary.json)

## 复现

在 collector 目录执行以下命令。安装本项目和 pytest/coverage 的 Python 解释器可用于参数 `--python`。每次验收使用一个新的空目录。App Server 需要目标机器上正常的 Codex CLI 登录及模型访问。

```bash
codex --version
codex exec --help
codex app-server generate-json-schema --out /tmp/traceatlas-schema
python -m traceatlas.codex_probe /path/to/empty-project --probe-hook
python -m traceatlas.codex_scenario /path/to/new-empty-directory --python /path/to/python --model gpt-6.2-sol
python -m unittest discover -s tests -p 'test_codex*.py' -v
```

场景命令固定创建独立 fixture 并写 summary.json、protocol.jsonl 及 project/.traceatlas。客户端适配器只接收显式启动的会话。普通 `traceatlas codex` 运行 CLI JSONL，`traceatlas interact` 在本机新建 App Server 线程并携带明确选区。新建会话的 shell 工具仅获得工作区写入权限。发生模型容量不足、连接受限、超时或回复缺失时，可以依据过程事件区分尝试、受理和完成。

原生 hook 可用 `python -m traceatlas.codex_hook config --project /absolute/project --state /absolute/state` 生成供审核的配置。实际接入需在使用该 Python 包的环境安装，按项目策略合并到 .codex/hooks.json，并通过客户端的 hook 审核界面信任具体定义。接收器限制在配置的工作区、对允许的可见字段做脱敏和截断。普通接收器对补丁按显式目标路径分别留存观察，受控实验模式另使用严格的写前确认。Windows 原生 hook、路径与锁的真实行为留待 Windows 验证。[OpenAI Docs 的 Hooks](https://developers.openai.com/codex/hooks) · [非交互模式](https://developers.openai.com/codex/noninteractive) · [App Server](https://developers.openai.com/codex/app-server)
