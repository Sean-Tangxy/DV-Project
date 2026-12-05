"""Dual-layer D0-D4 test depth classification (runtime probes + AST structure)."""
from __future__ import annotations

import ast
import re

RULE_VERSION = "project-checks/2"
AST_RULE_VERSION = "traceatlas-depth/3"

UI_MODULES = {
    "playwright", "selenium", "pyautogui", "pywinauto", "appium",
    "cypress", "puppeteer", "pywebview", "pytestqt",
}
UI_ATTRS = {
    "goto", "locator", "get_by_role", "get_by_text", "get_by_label",
    "find_element", "find_elements", "new_page", "wait_for_selector",
}
UI_RECEIVERS = {"page", "browser", "context", "driver", "webview", "qtbot", "pilot"}

MOCK_MODULES = {
    "unittest.mock", "mock", "pytest_mock", "responses", "respx",
    "httpretty", "freezegun", "fakeredis", "mongomock",
}
MOCK_NAMES = {
    "Mock", "MagicMock", "AsyncMock", "NonCallableMock", "PropertyMock",
    "patch", "monkeypatch", "mocker", "MockTransport",
}
MOCK_FIXTURES = {"monkeypatch", "mocker", "respx_mock", "httpx_mock", "requests_mock"}
DOUBLE_RE = re.compile(r"^(?:Fake|Stub|Dummy|Mock|Spy)[A-Z_a-z0-9]*$")

SUBPROCESS_MODULES = {"subprocess", "pty", "pexpect"}
SUBPROCESS_CALLS = {
    "Popen", "run", "check_output", "check_call",
    "create_subprocess_exec", "create_subprocess_shell", "CliRunner",
}

ENGINE_MODULES = {
    "sqlite3", "psycopg", "psycopg2", "asyncpg", "pymysql", "sqlalchemy",
    "redis", "pymongo", "motor", " socket".strip(), "http.client", "http.server",
    "urllib.request", "httpx", "requests", "aiohttp", "fastapi.testclient",
    "starlette.testclient", "werkzeug.test", "godot", "unity",
}
ENGINE_CALLS = {
    "TestClient", "AsyncClient", "ThreadingHTTPServer", "HTTPServer",
    "create_engine", "Sts2CliAdapter",
}

STATIC_CALLS = {
    "read_text", "read_bytes", "getsource", "parse", "iter_child_nodes",
    "compile", "dis", "get_instructions",
}
SOURCE_EXT_RE = re.compile(r"\.(?:py|cs|js|ts|tsx|jsx|html|css|json|toml|yaml|yml|md|sql|sh|cmd)\b", re.I)


def classify(evidence):
    """Preserve exact contract for explicit verified runtime checks (project-checks/2)."""
    verified = [e for e in evidence if e["payload"].get("verified") is True]
    kinds = {e["payload"].get("kind") for e in verified}
    if "mock_call_check" in kinds and ("traceatlas_ui_check" in kinds or "sqlite_engine_check" in kinds):
        level, reason = "unknown", "multiple checked boundaries; split checks into separately scoped executions"
    elif "traceatlas_ui_check" in kinds:
        level, reason = "D4", "TraceAtlas UI reference: actual browser input changed the project and visible result"
    elif "sqlite_engine_check" in kinds:
        level, reason = "D3", "SQLite reference: identified native SQLite and verified an SQL write/read round trip"
    elif "mock_call_check" in kinds:
        level, reason = "D2", "project adapter observed a called mock and verified its arguments"
    elif "pure_value_check" in kinds:
        level, reason = "D1", "reference adapter verified local value for its bounded pure function"
    else:
        level, reason = "unknown", "no supported project adapter established the checked path"
    return {
        "depth": level,
        "reason": reason,
        "rule_version": RULE_VERSION,
        "evidence_ids": [e["event_id"] for e in verified],
        "scope": "project-adapter checks",
    }


def reclassify(events):
    """Recompute from recorded checks even if an old classification already exists."""
    by_execution = {}
    for e in events:
        eid = e.get("execution_id")
        if eid and e["event_type"] == "execution.started":
            by_execution.setdefault(eid, [])
        if eid and e["event_type"] == "environment.observed":
            by_execution.setdefault(eid, []).append(e)
    return {eid: classify(checks) for eid, checks in by_execution.items()}


def _line_snippet(lines, lineno):
    if lineno and 1 <= lineno <= len(lines):
        return lines[lineno - 1].strip()[:220]
    return ""


def _dotted_name(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        head = _dotted_name(node.value)
        return f"{head}.{node.attr}" if head else node.attr
    return None


def _find_test_nodes(tree, func_name=None, class_name=None):
    """Locate target test FunctionDef/AsyncFunctionDef plus module/helper context."""
    helpers = {}
    targets = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            helpers[node.name] = node
            if class_name is None and (func_name is None and node.name.startswith("test_") or node.name == func_name):
                targets.append((None, node))
        elif isinstance(node, ast.ClassDef):
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    helpers[f"{node.name}.{item.name}"] = item
                    if (class_name == node.name or class_name is None) and (
                        func_name is None and item.name.startswith("test_") or item.name == func_name
                    ):
                        targets.append((node, item))
    return targets, helpers


def classify_test_ast(source_text, *, nodeid=None, product_modules=(), engine_modules=(), conftest_text=None, runtime_signals=None):
    """Classify a single test function (or file fallback) into D0-D4 / unknown with evidence hits."""
    if not source_text:
        return {"depth": "unknown", "level": None, "reason": "缺少可解析的测试源码", "hits": [], "rule_version": AST_RULE_VERSION}
    lines = source_text.splitlines()
    try:
        tree = ast.parse(source_text)
    except (SyntaxError, ValueError):
        return {"depth": "unknown", "level": None, "reason": "测试源码存在语法错误，无法解析", "hits": [], "rule_version": AST_RULE_VERSION}

    class_name = None
    func_name = None
    if nodeid and "::" in nodeid:
        parts = nodeid.split("::")[1:]
        raw_last = parts[-1].split("[", 1)[0]
        if len(parts) >= 2:
            class_name = parts[-2]
        func_name = raw_last

    targets, helpers = _find_test_nodes(tree, func_name=func_name, class_name=class_name)
    if not targets and func_name:
        targets, helpers = _find_test_nodes(tree, func_name=func_name, class_name=None)
    if not targets:
        return {"depth": "unknown", "level": None, "reason": "未定位到目标测试函数定义", "hits": [], "rule_version": AST_RULE_VERSION}

    custom_engines = {m.strip() for m in engine_modules if m and m.strip()}
    known_products = {m.strip() for m in product_modules if m and m.strip()}

    # Collect file-level imports & test-double class definitions
    imported_modules = {}
    double_classes = set()
    for stmt in ast.walk(tree):
        if isinstance(stmt, ast.Import):
            for alias in stmt.names:
                imported_modules[alias.asname or alias.name.split(".")[0]] = alias.name
        elif isinstance(stmt, ast.ImportFrom) and stmt.module:
            for alias in stmt.names:
                imported_modules[alias.asname or alias.name] = f"{stmt.module}.{alias.name}"
        elif isinstance(stmt, ast.ClassDef) and DOUBLE_RE.match(stmt.name):
            double_classes.add(stmt.name)

    conftest_fixtures = {}
    if conftest_text:
        try:
            ctree = ast.parse(conftest_text)
            for node in ctree.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    conftest_fixtures[node.name] = (node, conftest_text.splitlines())
        except (SyntaxError, ValueError):
            pass

    cls_node, fn_node = targets[0]
    inspect_scopes = [(fn_node, lines)]
    # Expand one hop of local helpers and fixtures declared as arguments
    arg_names = [a.arg for a in fn_node.args.args]
    for arg in arg_names:
        if arg in helpers and helpers[arg] is not fn_node:
            inspect_scopes.append((helpers[arg], lines))
        elif arg in conftest_fixtures:
            inspect_scopes.append(conftest_fixtures[arg])
    if cls_node is not None:
        for item in cls_node.body:
            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name in ("setup_method", "setUp"):
                inspect_scopes.append((item, lines))
    for sub in ast.walk(fn_node):
        if isinstance(sub, ast.Call):
            callee = _dotted_name(sub.func)
            if callee in helpers and helpers[callee] is not fn_node:
                inspect_scopes.append((helpers[callee], lines))
            elif cls_node and callee and callee.startswith("self."):
                mname = callee.split(".", 1)[1]
                key = f"{cls_node.name}.{mname}"
                if key in helpers and helpers[key] is not fn_node:
                    inspect_scopes.append((helpers[key], lines))

    hits = []
    def add_hit(src_lines, lineno):
        s = _line_snippet(src_lines, lineno)
        if s and s not in hits and len(hits) < 6:
            hits.append(s)

    has_assert = False
    has_ui = False
    has_mock = False
    has_subprocess = False
    has_engine = False
    has_static_read = False
    calls_product = False

    for arg in arg_names:
        if arg in MOCK_FIXTURES:
            has_mock = True
            add_hit(lines, fn_node.lineno)
        elif arg in {"page", "browser", "context", "selenium", "qtbot"}:
            has_ui = True
            add_hit(lines, fn_node.lineno)
        elif arg in {"client", "test_client", "async_client", "db_session", "sqlite_db"}:
            has_engine = True
            add_hit(lines, fn_node.lineno)

    for scope_node, scope_lines in inspect_scopes:
        for decorator in getattr(scope_node, "decorator_list", ()):
            dname = _dotted_name(decorator.func if isinstance(decorator, ast.Call) else decorator) or ""
            resolved = imported_modules.get(dname.split(".")[0], dname)
            if "patch" in dname or any(resolved.startswith(m) for m in MOCK_MODULES):
                has_mock = True
                add_hit(scope_lines, decorator.lineno)

        for node in ast.walk(scope_node):
            if isinstance(node, ast.Assert):
                has_assert = True
                add_hit(scope_lines, node.lineno)
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                mods = [a.name for a in node.names] if isinstance(node, ast.Import) else ([node.module] if node.module else [])
                for mod in mods:
                    if any(mod == m or mod.startswith(m + ".") for m in UI_MODULES):
                        has_ui = True
                        add_hit(scope_lines, node.lineno)
                    if any(mod == m or mod.startswith(m + ".") for m in MOCK_MODULES):
                        has_mock = True
                        add_hit(scope_lines, node.lineno)
                    if any(mod == m or mod.startswith(m + ".") for m in SUBPROCESS_MODULES):
                        has_subprocess = True
                        add_hit(scope_lines, node.lineno)
                    if any(mod == m or mod.startswith(m + ".") for m in (ENGINE_MODULES | custom_engines)):
                        has_engine = True
                        add_hit(scope_lines, node.lineno)
            elif isinstance(node, ast.Call):
                cname = _dotted_name(node.func) or ""
                parts = cname.split(".")
                head = parts[0]
                tail = parts[-1]
                resolved = imported_modules.get(head, cname)
                if head and len(parts) > 1 and head in imported_modules:
                    resolved = f"{imported_modules[head]}.{'.'.join(parts[1:])}"

                # Assertions
                if (
                    cname in ("pytest.raises", "pytest.warns", "pytest.approx", "expect")
                    or tail.startswith("assert")
                    or cname.startswith("self.assert")
                    or tail in ("assert_called", "assert_called_once", "assert_called_with", "assert_called_once_with")
                ):
                    has_assert = True
                    add_hit(scope_lines, node.lineno)

                # UI checks
                if (
                    any(resolved == m or resolved.startswith(m + ".") for m in UI_MODULES)
                    or (head in UI_RECEIVERS and tail in UI_ATTRS)
                    or tail in ("new_page", "launch_persistent_context")
                ):
                    has_ui = True
                    add_hit(scope_lines, node.lineno)

                # Mocks / test doubles
                if (
                    any(resolved == m or resolved.startswith(m + ".") for m in MOCK_MODULES)
                    or head in MOCK_NAMES or tail in MOCK_NAMES
                    or head in MOCK_FIXTURES
                    or DOUBLE_RE.match(tail) or tail in double_classes
                    or (head == "monkeypatch" and tail in ("setattr", "setitem", "setenv", "delenv", "chdir"))
                ):
                    has_mock = True
                    add_hit(scope_lines, node.lineno)

                # Subprocess / CLI runner
                if (
                    any(resolved == m or resolved.startswith(m + ".") for m in SUBPROCESS_MODULES)
                    or (tail in SUBPROCESS_CALLS and (head in ("subprocess", "asyncio", "") or "Runner" in tail))
                    or cname == "os.system"
                ):
                    has_subprocess = True
                    add_hit(scope_lines, node.lineno)

                # External engine / DB / server / HTTP client
                if (
                    any(resolved == m or resolved.startswith(m + ".") for m in (ENGINE_MODULES | custom_engines))
                    or tail in ENGINE_CALLS
                ):
                    has_engine = True
                    add_hit(scope_lines, node.lineno)

                # Static source / AST inspection
                if tail in STATIC_CALLS or resolved.startswith(("ast.", "inspect.", "dis.", "tokenize.")):
                    has_static_read = True
                    add_hit(scope_lines, node.lineno)
                elif tail == "open" and any(
                    isinstance(a, ast.Constant) and isinstance(a.value, str) and SOURCE_EXT_RE.search(a.value)
                    for a in node.args
                ):
                    has_static_read = True
                    add_hit(scope_lines, node.lineno)

                # Product module call check
                root_mod = resolved.split(".")[0]
                if (
                    any(resolved == pm or resolved.startswith(pm + ".") for pm in known_products)
                    or (root_mod in known_products)
                ):
                    calls_product = True

    # Fold in optional runtime probe observations (from pytest_plugin runtime_probe)
    rt = runtime_signals or {}
    if rt.get("mocks_used"):
        has_mock = True
    if rt.get("subprocess_used"):
        has_subprocess = True
    if rt.get("sqlite_used") or rt.get("socket_used") or rt.get("engine_used"):
        has_engine = True
    if rt.get("ui_used"):
        has_ui = True
    if rt.get("covered_product"):
        calls_product = True

    if not has_assert:
        return {
            "depth": "unknown",
            "level": None,
            "reason": "未识别到有效断言（assert / pytest.raises），无法确认行为验证",
            "hits": hits,
            "rule_version": AST_RULE_VERSION,
        }
    if has_ui and not has_mock:
        return {
            "depth": "D4",
            "level": 4,
            "reason": "界面自动化驱动调用与结果断言同时可见",
            "hits": hits,
            "rule_version": AST_RULE_VERSION,
        }
    if has_ui and has_mock:
        return {
            "depth": "D2",
            "level": 2,
            "reason": "含界面接口调用但关键依赖被 Mock／替身接管，按替身边界归为 D2",
            "hits": hits,
            "rule_version": AST_RULE_VERSION,
        }
    if has_engine and not has_mock:
        return {
            "depth": "D3",
            "level": 3,
            "reason": "真实引擎／数据库／外部服务往返调用与断言同时可见",
            "hits": hits,
            "rule_version": AST_RULE_VERSION,
        }
    if has_engine and has_mock:
        return {
            "depth": "D2",
            "level": 2,
            "reason": "触及外部引擎／服务接口但使用 Mock／monkeypatch 隔离依赖，归为 D2",
            "hits": hits,
            "rule_version": AST_RULE_VERSION,
        }
    if has_mock:
        return {
            "depth": "D2",
            "level": 2,
            "reason": "使用 Mock／monkeypatch／替身对象验证交互或分支逻辑",
            "hits": hits,
            "rule_version": AST_RULE_VERSION,
        }
    if has_subprocess:
        return {
            "depth": "D2",
            "level": 2,
            "reason": "启动子进程／CLI 管道并断言进程输入输出",
            "hits": hits,
            "rule_version": AST_RULE_VERSION,
        }
    if has_static_read and not calls_product:
        return {
            "depth": "D0",
            "level": 0,
            "reason": "读取源码／AST／配置文件做静态字面检查，未执行被测运行时逻辑",
            "hits": hits,
            "rule_version": AST_RULE_VERSION,
        }
    return {
        "depth": "D1",
        "level": 1,
        "reason": "进程内直接调用本地函数／类并执行结果断言",
        "hits": hits,
        "rule_version": AST_RULE_VERSION,
    }


if __name__ == "__main__":
    import argparse
    import json
    from .store import Store

    parser = argparse.ArgumentParser(description="Recompute project depth from durable raw events.")
    parser.add_argument("--project", required=True)
    parser.add_argument("--state", required=True)
    parser.add_argument("--run")
    options = parser.parse_args()
    events = Store(options.project, options.state).events(**({"run_id": options.run} if options.run else {}))
    print(json.dumps(reclassify(events), ensure_ascii=False, indent=2))
