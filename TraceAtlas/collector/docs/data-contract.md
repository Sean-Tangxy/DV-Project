# TraceAtlas 数据契约 v1

每条记录由 `event_id` 唯一标识，`event_type` 决定 `payload` 的含义。项目、工作区、会话、轮次、工具、运行和执行实例的 ID 放在信封顶层。来源没有提供的关联可取 `null`。生产者保留 `source_instance_id + source_seq`，接收端分配提交游标 `sequence` 和 `ingested_at`。展示时间优先取发生时刻 `timestamp`，再取观察时刻 `observed_at`。观测、派生、历史和合成记录由 `provenance.kind` 区分，完整性及其依据分别在 `completeness` 和 `evidence_ids`。[事件 JSON Schema](event-schema.json) · [运行时校验与持久化](../traceatlas/store.py)

## 十类数据

| 规格类别 | 实际事件、标识及查询含义 |
| --- | --- |
| 01 项目与工作区 | `meta` 保存授权根目录、project_id、workspace_id。project.baseline、file.observed 建立初次可见基线。文件树可从存储的相对路径生成。采集前创建时间未知。 |
| 02 会话与轮次 | session、turn、message、tool 事件串联可见提示、回复、工具和真实客户端标识。App Server 返回 threadId、turnId 和 itemId。CLI JSONL 未返回的轮次 ID 留空。原生 hook 与桌面现有会话的验证范围见[能力报告](codex-capabilities.md)。 |
| 03 文件修改 | file.modified 保存 edit_id、file_id、旧新路径、前后版本、变更类型和行差。write.prepared 记录受控写入前状态。相同字节可复用 blob_hash，每次有效转换仍产生独立编辑。受控移动延续文件 ID，外部变化的作者和遗漏的中间状态可未知。[文件生命周期](../traceatlas/files.py) |
| 04 代码位置 | symbols() 按已存版本解析函数、类、导入、赋值、模块或文件行范围。symbol_id 的作用域含 version_id。diff.hunks 为一基、右端开区间，删除行定位到旧版本，新增行定位到新版本。跨版本重构匹配尚无通用证明。[位置解析](../traceatlas/files.py) |
| 05 测试定义与版本 | pytest.collected、pytest.deselected 保存 test_id、test_version_id、collection_item_id、nodeid、parameter_id、定义行及声明的 fixtures。test_id 按逻辑定义生成，重命名后的连续身份尚未建立。静态导入或断言线索见[静态分析器](../traceatlas/pytest_static.py)。 |
| 06 运行与实例 | run.started/sources/ended 保存命令、解释器、源码清单、退出码和输出对象。execution.started/phase/ended 保存 execution_id、收集项、worker、attempt、setup/call/teardown 与结果。收集错误、筛除和 collect-only 单列，实际开始的执行才产生实例。[运行器](../traceatlas/pytest_runner.py) · [pytest 插件](../traceatlas/pytest_plugin.py) |
| 07 环境与深度 | environment.observed 记录加载来源、fixture setup、覆盖配置及项目适配器提供的证据。depth.classified 根据每个实例的依据给出深度、理由、规则版本；证据不充分时为 unknown。D3/D4 的实测目标分别为 SQLite、TraceAtlas 离线网页。原游戏客户端仍待验证。[规则](../traceatlas/depth.py) · [环境实测](pytest-validation.md) |
| 08 测试与代码映射 | code.static_reference 以测试定义版本关联候选源码。coverage.recorded 记录执行及阶段触及的行、可得的分支和版本，coverage.unassigned 保存无法归属的线索。明确观察的断言目标以 environment.observed 中的 behavior_check 表示。通用函数调用次数及完整跨进程调用链仍缺。[映射投影](../traceatlas/query.py) |
| 09 声明与证据 | claim.extracted 引用可见回复及原文跨度，规则抽取通过项数量。claim.linked 保存正式关联依据、可比范围、声明数、实测数和判断。尚未关联的声明保持 unverified，通用“已修复”语义抽取未实现。[声明抽取](../traceatlas/codex_client.py) · [数量核对](../traceatlas/query.py) |
| 10 Agent 介入与反馈 | interaction.queued/submitted/accepted/resolved 记录选区、证据 ID、请求及实际线程和回答。manual.feedback 保存明确录入的步骤、结果和选区。基准样本中的手工观察标注 synthetic，附件上传未实现。[App Server 回执](../traceatlas/codex_server.py) · [页面操作](live-preview.md) |

## SQLite 与对象

`events.sqlite3` 的 `events.raw` 保存事件信封，常用 ID、类型、时间及来源序号另列用于检索。`file_versions`、`file_heads` 是文件版本与当前状态投影，`pending_file_events` 保存尚待前置版本的转换。`schema_migrations` 和 `projection_checkpoints` 保存结构版本与投影进度，`conflicts` 记录冲突。同一运行的阶段、声明和环境证据均从事件按 ID 查询。源码、差异及大体积输出位于 `objects/<SHA-256>`。状态目录另有持久化入库队列。缺失对象在查询中显示 object_error。[物理表与投影维护](../traceatlas/store.py) · [校验与恢复](../traceatlas/service.py)

## 查询与导出

- `GET /v1/events` 按提交游标分页。传入 after 和 limit，读取 items、next_cursor、has_more。可按会话、轮次、运行、执行、类型和时间范围筛选。`GET /v1/status` 查看本地状态。
- `GET /v1/atlas` 返回选定提交前缀的 as_of_sequence、范围、规则版本、汇总和缺口。窗口为 [from, to)，按运行开始时间纳入整次运行。显式选择 run_id 时包含该次运行在游标前已收到的所有阶段。岛、文件及位置按 execution_id 去重；深度均值只纳入已分类实例，默认通过率为 passed / (passed + failed + error)。[聚合规则](../traceatlas/query.py)
- 逐层下钻使用 `/v1/runs/{id}`、`/v1/executions/{id}`、`/v1/files/{id}/history`、`/v1/versions/{id}`、`/v1/edits/{id}`、`/v1/claims/{id}/evidence`。明细返回匹配该 ID 的当前已存记录。回环服务默认提供只读查询，显式启用交互后才接受提问和反馈。生产者经本地持久化队列写入。[接口实现](../traceatlas/service.py)
- `export` 生成与 atlas 共用投影规则的 JSON。开启 `--with-details` 时附加该游标前**整个工作区**的事件、版本文字及差异，导出范围筛选只作用于 atlas 概览。`pack` 保存 manifest.json、events.jsonl 和内容对象，可使用 `import` 导入新状态目录并校验哈希。[导出入口](../traceatlas/__main__.py) · [可回放样本](../evidence/codex/A-F.atlas.json)
