# pytest 实测与版本证据

2026-12-02 在 macOS 27.3 arm64、CPython 3.11.15、pytest 9.0.2、coverage.py 7.13.1 上运行。每次验证使用临时无 Git 工作区。主场景先固定输入和期望，再检查采集结果。三组共启动 22 个真实 pytest 进程，含一个有意关闭探针的对照进程，参照场景的两个测试运行在同一个进程中。

| 规范场景 | 实测结论 |
| --- | --- |
| C　收集、阶段和结果 | 固定样例收集 11 项，筛掉 1 项，启动 10 个实例。互斥结局为 3 passed、1 failed、2 error、1 skipped、1 xfailed 和 2 xpassed。其中一次 strict XPASS 令 pytest 计为失败，teardown 错误使 pytest 的终端汇总同时出现 call 通过和 teardown 错误。实例通过率按 3 ÷ (3 + 1 + 2) 得 50%。stdout、stderr、失败堆栈、阶段时刻和报告状态可逐项核查。 |
| C　未执行和中断 | collect-only 收集 11 项，启动 0 项。语法错误保留收集错误，启动 0 项。第一项主动退出后，第二项仅被收集。SIGTERM 和 3 秒超时各留一条已开始实例和一个采集缺口，两者的进程码为 −15，CLI 返回 143。 |
| C　重复、并行、重试 | 两次运行同一 nodeid 产生不同 execution_id。xdist 3.8.0 的两个本机 worker 共执行四个参数项，四个执行均能回指各自的收集项。pytest-rerunfailures 16.1 在同次运行内先失败再通过，两次尝试各有 ID、阶段、分支覆盖和 attempt。 |
| D　版本、分支、代码位置 | 两个参数项都到达 engine.py 第 5 行，负数走向 6，正数走向 7。记录包含相应分支弧、符号 ID、源码版本及字节哈希。运行内改写磁盘后，已加载旧函数的覆盖继续归于旧版。运行内重新加载另一份源码后，路径级聚合同时看到两个哈希，保留行信息，版本为空。 |
| D　静态引用和替代覆盖工具 | 基于已保存的测试定义和普通绝对导入，为函数体中的名称使用保存静态候选，附源行、目标版本和可定位的符号。当前进程启用 pytest-cov 7.0.0 时保留其自身测量，另记 TraceAtlas 逐实例覆盖缺口。 |
| E　D1、D2 与未知 | 两个走不同分支的纯函数等值检查为 D1。其中一个检查按设计失败。实际调用 Mock 并核对参数的一项为 D2。剩余 7 项无足够的项目断言证据，标为 unknown。回放已保存的原始检查得到相同分类。 |
| E　命名目标的 D3/D4 参照 | SQLite 3.53.4 参照用例识别真实数据库连接，建表、插入、提交并校验读回值。原 TraceAtlas 提交页参照在 Chrome 158.0.8127.89 中离线运行，浏览器界面从 STS2 切至 SSZX，向时间轴首项发送 Enter，见到 858 条、运行详情 R001，外部请求 0 次。它们分别验证 SQLite D3 和 TraceAtlas 网页 D4。原游戏客户端及药水场景的自动化和实机验证资料尚缺。 |
| G　探针开销 | 同一份源码、同一通过用例，用有/无 coverage 控制器各启动三个独立 pytest 进程。总耗时包括清单、进程启动、入库、输出和结束。关闭和开启的中位数分别为 0.588 秒与 0.617 秒，相差 29 毫秒。确切样本在 results.json 的 timing_samples。 |

项目参照规则为 `project-checks/2`。D1 探针同时约束 Python 函数字节码、输入类型、局部常量和已加载版本。D2 检查标准库 Mock 的真实调用历史。D3/D4 探针对本文列出的明确目标作专门验证。为其他引擎和界面分类时，需要为对应目标提供可验证的适配器与规则。

## 证据

- [主场景及计时明细](../evidence/pytest/results.json) 和 [原始事件、进程输出与源码对象](../evidence/pytest/raw-evidence.zip)
- [并行、重试及 pytest-cov 样本](../evidence/pytest/extension-results.json) 和 [扩展原始记录](../evidence/pytest/extension-raw.zip)
- [SQLite 与提交页的动作、身份、断言和关联 ID](../evidence/pytest/reference-results.json) 和 [参照原始记录](../evidence/pytest/reference-raw.zip)
- [普通项目、fixture 和固定期望](../fixtures/pytest_project)，[主场景复现实验](../fixtures/verify_pytest.py)，[扩展实验](../fixtures/verify_extensions.py) 和 [D3/D4 实验](../fixtures/verify_reference.py)

每个原始包包含 `events.jsonl` 和按 SHA-256 命名的 `objects/`。以 JSON 中的 run_id、execution_id 或 evidence_ids 查询。上层导出的运行结果中 stdout/stderr 字段分别保存字节数、保留前缀和对象哈希，单流上限 2 MiB。pytest 阶段报告保留各自的 sections 及截断标记，单段最多 32,768 字符。所有计数从真实报告聚合。

## 复现

从 collector 目录运行，推荐在虚拟环境中使用上述版本。普通核验和参考项目都创建独立临时目录，结果可写到新的路径。

```sh
python -m pip install 'pytest==9.0.2' 'coverage==7.13.1'
python fixtures/verify_pytest.py --evidence /tmp/atlas-pytest-results
python fixtures/verify_reference.py --evidence /tmp/atlas-sqlite-result
```

D4 需要本机 Chrome、Node 和 Playwright。设置可访问的 Playwright 包位置后执行。使用 headless Chrome 的真实键盘输入接口，浏览器配置为离线并阻断非页面请求。

```sh
TRACEATLAS_PLAYWRIGHT_MODULE=/absolute/path/to/node_modules/playwright \
python fixtures/verify_reference.py --ui-html ../TraceAtlas-Submission/index.html --evidence /tmp/atlas-reference-results
```

扩展实验可用另一虚拟环境安装以下包，脚本仅显式加载被测扩展。

```sh
python -m pip install 'pytest-cov==7.0.0' 'pytest-xdist==3.8.0' 'pytest-rerunfailures==16.1'
python fixtures/verify_extensions.py /tmp/atlas-extension-results
```

受控 CLI 的 pytest 子命令从被测解释器启动 `-m pytest -p traceatlas.pytest_plugin`，保留用户参数和子进程退出状态。独立加载探针时，从目标项目运行以下命令，将已安装的采集器放入目标解释器的导入路径。显式加载模式可观察 pytest 会话的退出报告，独立进程退出码与分离的完整进程输出由包装器提供。

```sh
TRACEATLAS_PROJECT="$PWD" TRACEATLAS_STATE=/tmp/atlas-state \
python -m pytest -p traceatlas.pytest_plugin -q
python -m traceatlas.depth --project "$PWD" --state /tmp/atlas-state
```

## 观测边界

- 被测解释器如果没有加载插件，普通 pytest 调用只会留下其他已启用探针能观察到的事实。显式加载探针的普通 pytest 命令记录四项执行，关闭探针运行同四项，采集事件增量为零。受控入口使用独立 pycache 前缀，增加读取真实源码的机会。加载时将 CPython 标准源加载器或 pytest 断言重写器实际交给编译器的字节与对应模块执行和起始清单核对。预先加载、仅有旧字节码、路径不符和多个加载哈希均可导致版本未知。
- coverage.py 按执行与阶段切换上下文，由此保存逐实例覆盖。开始和阶段结果随运行写入，行及分支在 pytest 会话收尾时入库。早停进程可能只有已提交的阶段。已观测到 Python Thread 启动时，整个运行的行数据降为进程级；xdist 分工和外部 pytest-cov 明确标注逐实例覆盖盲区。子进程和原生线程的逐实例传播、worker 崩溃迁移、全部第三方重试插件均未验收。
- 本次验证了有明确目标的 fixture 初始化、检查函数、Mock 调用和两个项目参照路径。普通项目任意断言对象、所有替身、完整函数调用图和外部引擎请求需要各自的探针。静态候选目前支持简单绝对导入和函数体名称，项目外模块、动态导入和属性分派会保留缺口。
- 本报告覆盖本机运行器。真实 Codex 客户端对会话、轮次和工具的归因见同目录客户端能力报告。pytest 探针的接口依据见 [pytest 钩子参考](https://docs.pytest.org/en/stable/reference/reference.html) 和 [coverage.py 测量上下文](https://coverage.readthedocs.io/en/latest/contexts.html)。
