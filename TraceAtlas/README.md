# TraceAtlas

用于追踪 AI 编程中的测试声明、执行记录、文件范围与版本证据。保留仓库原有界面与地图设计，并接入本地采集器和 AI 证据分析。

## 启动

在 `TraceAtlas` 目录双击 **启动系统.cmd**，或运行 `python server.py`，打开 **http://127.0.0.1:8900/**。Python ≥3.10；网页服务无额外依赖。

- `index.html`：基准页面。
- `review.html`：修改工作区。
- [完整使用说明](系统使用说明.md) · [网页使用说明](使用说明.html)。

截图所示独立 `island-flow.html` 二维流图页面及其入口已移除；原有地图模式保留。未引入海军蓝页面的布局和配色。

## 功能

- 完整 STS2 / sszx_vs_zz 历史数据，轮次、地图、时间轴、详情联动。
- 采集器工作区：hook 配置、文件监听、pytest 逐实例、版本和原始证据。
- 离线 JSON 导入与本机增量更新。
- OpenAI 兼容 AI 分析：选区摘要预览、连续提问、Markdown 排版、编号证据跳转。

AI 默认按站点指南配置为 `https://api.opentech.top`、`gpt-5.6-sol`、Responses。密钥由用户填入，仅保存在本机服务内存，不随仓库发布。

## GitHub Pages 与本机服务

GitHub Pages 支持静态展示和离线导入，不能运行 Python、安装 hook 或保管密钥。采集和 AI 功能请下载后本地启动；页面会明确提示。

Hook 不等于测试覆盖采集。逐实例和动态覆盖需通过 pytest 适配器运行；其他框架需另外适配。`runtime/`、`.traceatlas/`、虚拟环境和个人凭证不得提交。

## 数据边界

STS2：2,234 条记录、888 次相关运行；sszx_vs_zz：858 条记录、41 项识别检查。实例重复计数不等于不同用例数。源码引用不等于执行覆盖，覆盖不等于断言有效，测试通过不等于需求满足；未知信息保留未知。

新采集器首次使用的 2 次运行、11 个实例来自随包控制实验，非本次运行的真实工程。

## 验证

`python -m unittest discover -s tests -p test_integration.py -v` 检查本机采集、配置合并和模拟 AI 协议；浏览器测试脚本在 tests 中。具体验证范围见 [验证记录](验证记录.md)。原有地图算法说明见 `REVIEW_MAP_DESIGN.md`。
