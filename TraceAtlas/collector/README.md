# TraceAtlas 本地采集器

TraceAtlas 将原始可见消息、磁盘版本和 pytest 阶段报告写入本机事件库。打开交付根目录的 [真实 Codex 轮次](../01_真实Codex轮次回放.html) 或 [pytest 逐实例与版本](../02_pytest逐实例与版本.html) 即可离线查看实测结果。原作品在 [TraceAtlas-Submission/index.html](../TraceAtlas-Submission/index.html)。验收范围见[总报告](../00_验收报告.md)。

## 安装与首次采集

在本目录打开终端。以下示例使用临时目录复制随包小项目，启动监听并执行预期通过的单项测试。实测环境为 macOS 27.3、CPython 3.11.15、pytest 9.0.2、coverage.py 7.13.1。

```sh
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install '.[test]' 'pytest==9.0.2' 'coverage==7.13.1'
sample_dir="$(mktemp -d)"
cp -R fixtures/pytest_project "$sample_dir/project"
traceatlas start --project "$sample_dir/project" --state "$sample_dir/state"
traceatlas pytest --project "$sample_dir/project" --state "$sample_dir/state" -- -q 'test_cases.py::test_choose[negative]'
traceatlas status --project "$sample_dir/project" --state "$sample_dir/state"
traceatlas stop --project "$sample_dir/project" --state "$sample_dir/state"
traceatlas export --project "$sample_dir/project" --state "$sample_dir/state" --output "$sample_dir/review.html"
```

把测试选择改为 `-q -k 'not excluded'` 可运行含预期失败、错误、跳过和 XPASS 的全套样例，预期进程退出码为 1。面向自己的项目时，将 `--project` 指向授权的项目目录。省略 `--state` 默认写入项目下的 `.traceatlas/`。将状态库置于项目外可便于独立备份。运行时进程使用传给 `pytest --python` 的解释器，默认使用当前入口的 Python。

## 回放已有证据

以下命令把真实 Codex 样本导入空目录。每次导入需要一个新的状态目录。项目源码、版本差异和测试输出均可从证据对象中读取。

```sh
replay_dir="$(mktemp -d)"
mkdir "$replay_dir/project"
traceatlas import --project "$replay_dir/project" --state "$replay_dir/state" evidence/codex/A-F.traceatlas.zip
traceatlas verify --project "$replay_dir/project" --state "$replay_dir/state"
traceatlas serve --project "$replay_dir/project" --state "$replay_dir/state" --port 8765
```

在同一台电脑打开 [本机预览](http://127.0.0.1:8765/)。Ctrl-C 结束该服务。启动预览与启动文件监听是两个独立操作。pytest 示例的便携证据包为 [pytest-demo.traceatlas.zip](evidence/demo/pytest-demo.traceatlas.zip)。示例中已经生成的 SQLite 库绑定其原项目路径，换机器或目录时使用便携包导入。

## Codex、提问与反馈

`traceatlas codex --prompt '…'` 包装由采集器新启动的 CLI。预览中选择对象后，保存 `selection.json`，再用 `traceatlas interact --context-file selection.json --prompt '…'` 经 App Server 新建真实线程。两个命令均支持 `--project`、`--state`、`--model` 和 `--timeout`。此次参照运行使用模型 `gpt-6.2-sol`。账号需要能在本机启动相应 Codex 客户端。可见的消息、工具及失败状态按来源写入数据库。

也可在本机预览命令末尾添加 `--enable-interactions --model gpt-6.2-sol`，选择项目对象后显式点击提交。页面返回介入 ID，可查回执、回答和证据。反馈表单单独记录步骤与观察结果。原生 hook 的配置发现、信任状态、实测命令和桌面端边界见[客户端能力报告](docs/codex-capabilities.md)。

## 操作速查

| 命令 | 用途 |
| --- | --- |
| `start / status / stop` | 开始工作区监听、查看心跳和提交游标、停止监听。macOS 采用 kqueue；无该接口的平台回退扫描。 |
| `scan` | 对当前允许范围做一次核对。规则可存于状态目录的 `capture.json`，例如 `{"exclude":["assets/**"],"max_bytes":4194304}`。默认忽略缓存、依赖、常见凭据及采集器目录。 |
| `write PATH --text TEXT`、`move OLD NEW` | 在授权工作区内执行受控写入和移动，保存状态与版本。外部编辑另记观察粒度。 |
| `atlas / events / detail` | 查询聚合、稳定分页事件、指定版本或运行。时间范围用带时区的 ISO 8601，支持 `--from-time`、`--to-time` 和 `--run-id` 等筛选。 |
| `link CLAIM_ID RUN_ID --comparable` | 人工确认声明、运行版本和范围可比后，比较声明数字与已关联执行。 |
| `export --output FILE.json` | 输出同一游标的聚合快照。加 `--with-details` 可带出该工作区的原始事件与版本。输出 `.html` 自动内嵌明细并可双击阅读。 |
| `pack --output FILE.zip / import FILE.zip` | 移交原始事件及不可变二进制对象，并在新状态目录中重建数据库。 |
| `verify / rebuild` | 校验 SQLite 与内容哈希，从原始事件重建文件投影。 |

移除时先 `stop`，结束预览，然后在安装环境运行 `python -m pip uninstall traceatlas-collector`。状态目录中的证据可独立保留。若自行启用过项目 hook，移除对应 hook 配置即可。此交付的采集器只在明确启动或加载时运行。

[十类数据与 API](docs/data-contract.md) · [事件 Schema](docs/event-schema.json) · [pytest 验收](docs/pytest-validation.md) · [在线及离线界面](docs/live-preview.md)
