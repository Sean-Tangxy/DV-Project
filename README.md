# TraceAtlas · 验证图谱（DV-Project）

**TraceAtlas** 是一个面向编码智能体（Codex）的多轮修改与测试深度（`D0–D4`）可视化分析系统。它将 AI 对话轮次、文件与函数级改动、pytest 实测执行循环与覆盖深度映射到同一联动工作台，帮助开发者看清“测试通过”背后的真实覆盖范围、测试深度与未验证边界。

---

## 1. 快速开始（Windows 开箱即用）

### 环境要求
- Windows 10 / 11
- **Python 3.10+**（支持 `python` 或 `py -3`，无需提前手动安装第三方依赖）
- （可选）本地安装 Codex App / Codex CLI 时，系统会自动发现侧栏项目与本地会话日志（`%USERPROFILE%\.codex`）

### 一键启动（在线实时模式）
1. 克隆仓库后，直接双击运行 [TraceAtlas/Start TraceAtlas.cmd](TraceAtlas/Start%20TraceAtlas.cmd)。
2. 首次运行会自动完成：
   - 检测本机 Python 3.10+ 并创建局部虚拟环境 `TraceAtlas/collector/.venv`；
   - 安装可选的 `pytest` / `coverage`（离线环境下跳过安装仍可正常启动 UI）；
   - 自动注册 `pytest11` 采集钩子（`traceatlas_autoload`），无需改动被测项目代码；
   - 若旧的 TraceAtlas 服务仍在运行，自动安全关闭旧进程并拉起新服务；
   - 自动打开浏览器访问 `http://127.0.0.1:8765/`。

### 离线演示模式
无需启动任何服务，直接用浏览器打开 [TraceAtlas/index.html](TraceAtlas/index.html) 即可浏览内置的两套演示数据集（`STS2 Agent` 与 `sszx_vs_zz`）。

---

## 2. 设计稿与技术规范（二次开发必读）

为避免后续迭代偏离既定视觉规范或重复返工，所有权威设计稿与数据契约均已随仓库纳入 `docs/`：

| 文档 / 设计稿 | 路径 | 说明 |
| --- | --- | --- |
| **权威视觉设计稿（Submission）** | [docs/design/TraceAtlas-Submission.zip](docs/design/TraceAtlas-Submission.zip) | 包含定稿交互原型 `index.html` 以及 `selected-island.svg`、`selected-file.svg` 视觉基准 |
| **Stage 2 视觉设计规范** | [docs/design/STAGE2_VISUAL_SPEC.md](docs/design/STAGE2_VISUAL_SPEC.md) | Stage 1 锁定基线、正交配色、修改–测试耦合与静态/在线一致性要求 |
| **Stage 2 总览耦合蓝图** | [docs/design/blueprint-overview-coupling.svg](docs/design/blueprint-overview-coupling.svg) | 四视图工作台、固定槽群岛与三态耦合编码 |
| **Stage 2 右栏语义缩放蓝图** | [docs/design/blueprint-right-panel-zoom.svg](docs/design/blueprint-right-panel-zoom.svg) | 群岛 → 文件 → 函数，复用摘要 / 镜像柱 / 明细模板 |
| **Stage 2 交替同心圆蓝图** | [docs/design/blueprint-concentric-edit-test.svg](docs/design/blueprint-concentric-edit-test.svg) | 修改细带 × 测试圆环、相位对齐与未测诊断 |
| **采集器架构与事件口径规范** | [docs/design/TRACEATLAS_COLLECTOR_SPEC.md](docs/design/TRACEATLAS_COLLECTOR_SPEC.md) | 采集范围、文件版本、pytest 钩子与 `D0–D4` 深度判定边界 |
| **前后端数据契约** | [TraceAtlas/collector/docs/data-contract.md](TraceAtlas/collector/docs/data-contract.md) | `/api/bundle`、`/api/bundle-stream` 与视图字段约定 |
| **测试深度与验证文档** | [TraceAtlas/collector/docs/pytest-validation.md](TraceAtlas/collector/docs/pytest-validation.md) | `D0–D4` 静态 AST + 动态覆盖双层判定与钩子校验 |
| **Codex 能力与接入说明** | [TraceAtlas/collector/docs/codex-capabilities.md](TraceAtlas/collector/docs/codex-capabilities.md) | Codex 侧栏项目发现、本地 `.jsonl` 与云端执行器口径 |
| **前端基线与实时预览说明** | [TraceAtlas/collector/docs/frontend-baseline.md](TraceAtlas/collector/docs/frontend-baseline.md)、[live-preview.md](TraceAtlas/collector/docs/live-preview.md) | Group3 基线四视图结构与无刷新实时并入机制 |

---

## 3. 仓库结构与模块地图

```text
DV-Project/
├── README.md                          # 本文档（项目总览、启动、开发指南）
├── docs/
│   └── design/
│       ├── TraceAtlas-Submission.zip  # 权威视觉设计稿
│       └── TRACEATLAS_COLLECTOR_SPEC.md
└── TraceAtlas/
    ├── Start TraceAtlas.cmd           # Windows 一键启动脚本（自动建 venv + 关旧进程）
    ├── README.md                      # 前端功能与视图说明
    ├── index.html                     # 单页主界面（含离线演示数据）
    ├── online-bridge.js               # 在线 API 桥接、SSE 进度条、两级目录联动与 2s 轮询
    ├── review-previous-app.js         # 主控制器：合并时间轴、同心圆循环视图、详情联动
    ├── model.js / atlas.js            # 证据模型构建与岛屿布局计算
    ├── map-view.js / map-3d.js / map-depth-flow.js / test-island-clusters.js
    │                                  # 深度 2D（默认）与深度 3D 地图、避障航道与选中态原地复用
    └── collector/                     # Python 本地采集与服务后端（核心运行时仅依赖标准库）
        ├── pyproject.toml             # 包元信息与 pytest11 autoload 入口
        ├── traceatlas/
        │   ├── ui_server.py           # 本地 HTTP/SSE 服务、gzip、持久化缓存与后台大日志同步
        │   ├── bundle_adapter.py      # Group3 图谱组装、子目录路径重基、AST/覆盖映射恢复
        │   ├── codex_sessions.py      # Codex 侧栏项目发现与 .jsonl 增量同步
        │   ├── files.py               # 工作区快照与 (mtime_ns, size) 快速跳过缓存
        │   ├── pytest_plugin.py       # 一手 pytest 钩子、动态覆盖（含无 coverage 时的 stdlib 兜底）
        │   ├── pytest_autoload.py     # pytest11 自动加载入口
        │   └── store.py               # 每个项目独立的 .traceatlas/events.sqlite3 存储
        └── tests/                     # 47 项自动化单元测试
```

> **归档说明**：历史中期原型、旧截图与中间打包产物已归档至本机 `TraceAtlas/_archive/` 并由 `.gitignore` 排除，不再污染主开发目录与远端仓库；各项目的运行时采集状态 `.traceatlas/` 与本地 `.venv/` 同样已被 `.gitignore` 排除。

---

## 4. 核心功能与开发约束

后续在系统之上继续开发时，请保持以下已验证口径不被破坏：
1. **一级项目 → 二级子目录筛选**：顶部一级下拉严格展示 Codex 侧栏顶层项目（不混入子目录）；二级子目录下拉支持按子目录过滤并**自动重基路径与角色**（如 `test/cards/deck.py` → `cards/deck.py` 归为产品文件），同时重新解析 AST 映射并只读兼容子目录 `.traceatlas` 中的一手覆盖率。
2. **以“有效修改轮次”为主单位 + 同心圆循环**：默认按完成时间合并多会话时间轴（支持锁定单个会话）；无修改的纯讨论轮收纳至「历史讨论」折叠区；轮内多次修改-测试循环用相位对齐的同心圆呈现，支持点击单环隔离查看；有修改但未跑测试的轮次显式标注 `未测`。
3. **非阻塞加载与缓存**：`GET /api/bundle-stream` 推送 `0–85%` 真实百分比进度，前端分帧推进 `85–100%`；后端使用 `.traceatlas/scan_cache.json` + `.traceatlas/bundle_cache.json` + `gzip` + 大 `.jsonl` 后台线程同步。

---

## 5. 二次开发与测试验收命令

### 运行后端全量单元测试（47 项）
```powershell
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD="1"
$env:PYTHONPATH=(Resolve-Path .\TraceAtlas\collector).Path
.\TraceAtlas\collector\.venv\Scripts\python.exe -m pytest TraceAtlas\collector\tests -p no:cacheprovider
```

### 前端语法检查
```powershell
node --check TraceAtlas/online-bridge.js
node --check TraceAtlas/review-previous-app.js
node --check TraceAtlas/map-view.js
```

### 手动指定端口启动（调试时避免冲突）
```powershell
TraceAtlas\Start TraceAtlas.cmd --port 8769
```
