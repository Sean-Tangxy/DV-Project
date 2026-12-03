"""Explicit pytest plugin. Configure TRACEATLAS_PROJECT and TRACEATLAS_STATE."""
import datetime
import dis
import types
from unittest.mock import Mock
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import threading
import uuid
from collections import Counter, defaultdict

import pytest

from .depth import classify
from .pytest_static import StaticIndex
from .store import Store


def new_id(prefix):
    return prefix + "_" + uuid.uuid4().hex


def timestamp(seconds):
    return datetime.datetime.fromtimestamp(seconds, datetime.timezone.utc).isoformat()


def clipped(value, limit=32768):
    value = str(value)
    return {"text": value[:limit], "characters": len(value), "truncated": len(value) > limit}


def classify_outcome(reports):
    if any(p["outcome"] == "failed" for k, p in reports.items() if k != "call"):
        return "error"
    for phase in ("call", "setup", "teardown"):
        p = reports.get(phase, {})
        result = p.get("outcome")
        if result == "rerun":
            return "unknown"
        if p.get("wasxfail") is not None or p.get("strict_xpass"):
            return {"passed": "xpassed", "failed": "xpassed", "skipped": "xfailed"}.get(result, "unknown")
        if result == "skipped":
            return "skipped"
        if phase == "call" and result == "failed":
            return "failed"
    return "passed" if all(reports.get(k, {}).get("outcome") == "passed"
                           for k in ("setup", "call", "teardown")) else "unknown"


class LoadedSources:
    """Match actual CPython compiler input to module execution in supported loaders."""

    def __init__(self, project, rows):
        self.paths = {str(project / r["path"]): r for r in rows}
        self.pending = {}
        self.loads = defaultdict(set)
        self.enabled = True
        for module in tuple(sys.modules.values()):
            path = vars(module).get("__file__") if isinstance(module, types.ModuleType) else None
            if isinstance(path, str) and path in self.paths:
                self.loads[path].add(None)
        sys.addaudithook(self.observe)

    def observe(self, event, args):
        if not self.enabled:
            return
        if event == "compile":
            source, filename = args
            if not isinstance(source, bytes) or filename not in self.paths:
                return
            frame = sys._getframe(1)
            source_loader = False
            for _ in range(14):
                if not frame:
                    break
                name = frame.f_code.co_name
                module = frame.f_globals.get("__name__", "")
                recognised = module in ("_frozen_importlib_external", "importlib._bootstrap_external",
                                        "_pytest.assertion.rewrite")
                if recognised and name in ("source_to_code", "_rewrite_test"):
                    source_loader = True
                if source_loader and recognised and name == "exec_module":
                    self.pending[threading.get_ident(), id(frame), filename] = hashlib.sha256(source).hexdigest()
                    break
                frame = frame.f_back
        elif event == "exec":
            code, = args
            path = code.co_filename
            if path in self.paths and code.co_name == "<module>":
                frame = sys._getframe(1)
                digest = None
                for _ in range(5):
                    if not frame:
                        break
                    if frame.f_code.co_name == "exec_module":
                        digest = self.pending.pop((threading.get_ident(), id(frame), path), None)
                        break
                    frame = frame.f_back
                self.loads[path].add(digest)

    def evidence(self, filename):
        row = self.paths.get(filename)
        observed = self.loads.get(filename, set())
        if row and observed == {row["blob_hash"]}:
            return {"path": row["path"], "file_id": row["file_id"], "version_id": row["version_id"],
                    "loaded_hash": row["blob_hash"], "version_status": "compiler_input"}
        return {"path": row["path"] if row else None, "file_id": row["file_id"] if row else None,
                "version_id": None, "version_status": "unproven",
                "observed_hashes": sorted(h for h in observed if h)}


class Plugin:
    def __init__(self, config, store, ids, direct):
        self.config, self.store, self.ids, self.direct = config, store, ids, direct
        self.symbols = {}
        self.static_seen = set()
        self.items = {}
        self.seen_items = set()
        self.attempts = Counter()
        self.item_occurrences = Counter()
        self.active = None
        self.coverage = None
        self.thread_seen = False
        self.loads = None
        self.worker = os.environ.get("PYTEST_XDIST_WORKER", "main")
        self.partial = False
        self.disabled = False

    def emit(self, name, payload, **fields):
        if self.disabled:
            return None
        try:
            return self.store.emit(name, payload, source="pytest_plugin", **self.ids, **fields)
        except Exception as exc:
            self.disabled = True
            print("TraceAtlas probe disabled after storage error: " + str(exc), file=sys.__stderr__)
            return None

    def gap(self, reason, scope):
        return self.emit("capture.gap", {"reason": reason, "scope": scope},
                         provenance={"kind": "observed", "completeness": "partial", "evidence_ids": []})

    def pytest_sessionstart(self, session):
        from .files import scan
        if self.direct:
            self.emit("run.started", {"argv": list(sys.argv), "cwd": str(Path.cwd()), "launcher": "explicit_plugin"})
            rows = [r for r in scan(self.store) if r["path"].endswith(".py")]
            self.emit("run.sources", {"files": rows, "version_status": "start_observation"})
        else:
            manifests = self.store.events(run_id=self.ids["run_id"], event_type="run.sources")
            rows = manifests[-1]["payload"]["files"] if manifests else []
        self.loads = LoadedSources(self.store.project, rows)
        self.static = StaticIndex(self.store, rows)
        pm = self.config.pluginmanager
        packages = {d.project_name: d.version for _, d in pm.list_plugin_distinfo()}
        self.emit("pytest.session", {"stage": "start", "pid": os.getpid(), "python": sys.version,
                                    "executable": sys.executable, "prefix": sys.prefix,
                                    "pytest": pytest.__version__, "plugins": packages, "worker_id": self.worker})
        self.partial = bool(self.worker != "main" or getattr(self.config.option, "numprocesses", 0))
        if self.partial:
            self.gap("xdist enabled; coverage attribution and worker restarts are outside this probe", "parallel coverage and cross-worker retries")
        try:
            import coverage
        except ImportError:
            self.gap("coverage.py unavailable", "per-instance line and branch coverage")
            return
        if self.partial or coverage.Coverage.current() or getattr(self.config.option, "cov_source", None):
            self.gap("another coverage controller or unsupported scheduling mode", "per-instance line and branch coverage")
            return
        if os.environ.get("TRACEATLAS_COVERAGE") == "0":
            self.gap("coverage disabled by configuration", "per-instance line and branch coverage")
            return
        # Record only files in the run manifest. New files need a subsequent run.
        if not self.loads.paths:
            self.gap("empty source manifest", "per-instance coverage")
            return
        self.coverage = coverage.Coverage(data_file=None, branch=True, config_file=False,
                                          include=list(self.loads.paths))
        self.coverage.start()
        self.original_start = threading.Thread.start

        def observed_thread_start(thread, *args, **kwargs):
            self.thread_seen = True
            return self.original_start(thread, *args, **kwargs)

        threading.Thread.start = observed_thread_start
        self.emit("environment.observed", {"kind": "coverage_config", "coverage": coverage.__version__,
                                          "branches": True, "contexts": "execution_id|phase",
                                          "scope": "current process, manifest files"})

    def item_data(self, item):
        key = id(item)
        if key not in self.items:
            file = str(Path(item.path).resolve())
            row = self.loads.evidence(file)
            definition = item.nodeid
            if getattr(item, "originalname", None):
                definition = item.nodeid.rsplit("::", 1)[0] + "::" + item.originalname
            self.item_occurrences[item.nodeid] += 1
            identity = [self.ids["run_id"], item.nodeid, self.item_occurrences[item.nodeid]]
            collection_id = "item_" + hashlib.sha256(json.dumps(identity).encode()).hexdigest()[:32]
            self.items[key] = {"collection_item_id": collection_id, "nodeid": item.nodeid,
                               "path": row["path"], "file_id": row["file_id"],
                               "test_version_id": row["version_id"], "version_status": row["version_status"],
                               "test_id": "test_" + hashlib.sha256(definition.encode()).hexdigest()[:24],
                               "parameter_id": getattr(getattr(item, "callspec", None), "id", None),
                               "definition": definition, "line": item.location[1] + 1 if item.location[1] is not None else None,
                               "fixtures_declared": list(getattr(item, "fixturenames", []))}
        return self.items[key]

    def collected(self, item, selected):
        if id(item) not in self.seen_items:
            self.seen_items.add(id(item))
            kind = "pytest.collected" if self.worker in ("main", "gw0") else "pytest.worker_collection"
            meta = self.item_data(item)
            collected = self.emit(kind, {**meta, "selected": selected, "worker_id": self.worker})
            marker = (meta["test_id"], meta["test_version_id"])
            if collected and kind == "pytest.collected" and marker not in self.static_seen:
                self.static_seen.add(marker)
                name = getattr(item, "originalname", None) or getattr(item, "name", "")
                for candidate in self.static.candidates(meta, name):
                    self.emit("code.static_reference", candidate, provenance={"kind": "derived",
                              "completeness": "partial", "evidence_ids": [collected["event_id"]]})

    def pytest_collection_finish(self, session):
        for item in session.items:
            self.collected(item, True)

    def pytest_deselected(self, items):
        for item in items:
            self.collected(item, False)
            if self.worker in ("main", "gw0"):
                self.emit("pytest.deselected", self.item_data(item))

    def pytest_collectreport(self, report):
        if report.failed and self.worker in ("main", "gw0"):
            self.emit("pytest.collection_error", {"nodeid": report.nodeid, "error": clipped(report.longrepr)})

    def start_execution(self, item):
        eid = new_id("exec")
        self.attempts[item.nodeid] += 1
        self.active = {"id": eid, "reports": {}, "phase_ids": [], "evidence": [], "phase": None,
                       "entered_call": False, "item": item}
        attempt = getattr(item, "execution_count", None) or self.attempts[item.nodeid]
        self.emit("execution.started", {**self.item_data(item), "attempt": attempt, "worker_id": self.worker,
                                       "grouping": "worker_setup" if self.partial else "single_process_setup"},
                  execution_id=eid)

    def finish_execution(self, *, interrupted=False):
        active = self.active
        self.active = None
        value = "interrupted" if interrupted else classify_outcome(active["reports"])
        self.emit("execution.ended", {**self.item_data(active["item"]), "outcome": value,
                  "entered_call": active["entered_call"], "reported_phases": list(active["reports"])},
                  execution_id=active["id"], provenance={"kind": "derived",
                  "completeness": "partial" if value in ("unknown", "interrupted") else "complete",
                  "evidence_ids": active["phase_ids"]})
        depth = classify(active["evidence"])
        self.emit("depth.classified", depth, execution_id=active["id"], provenance={
                  "kind": "derived", "completeness": "partial" if depth["depth"] == "unknown" else "complete",
                  "evidence_ids": depth["evidence_ids"]})

    @pytest.hookimpl(hookwrapper=True, tryfirst=True)
    def pytest_runtest_protocol(self, item, nextitem):
        outcome = yield
        if self.active:
            self.finish_execution(interrupted=bool(outcome.excinfo))

    def set_phase(self, phase):
        if self.active:
            self.active["phase"] = phase
            if self.coverage:
                self.coverage.switch_context(self.active["id"] + "|" + phase if phase else "")

    @pytest.hookimpl(hookwrapper=True, tryfirst=True)
    def pytest_runtest_setup(self, item):
        if self.active:
            self.finish_execution(interrupted=True)
        self.start_execution(item)
        self.set_phase("setup")
        try:
            yield
        finally:
            self.set_phase(None)

    @pytest.hookimpl(hookwrapper=True, tryfirst=True)
    def pytest_runtest_call(self, item):
        if self.active:
            self.active["entered_call"] = True
        self.set_phase("call")
        try:
            yield
        finally:
            self.set_phase(None)

    @pytest.hookimpl(hookwrapper=True, tryfirst=True)
    def pytest_runtest_teardown(self, item, nextitem):
        self.set_phase("teardown")
        try:
            yield
        finally:
            self.set_phase(None)

    @pytest.hookimpl(hookwrapper=True)
    def pytest_fixture_setup(self, fixturedef, request):
        result = yield
        if self.active:
            self.emit("environment.observed", {"kind": "fixture_setup", "fixture": fixturedef.argname,
                       "scope": fixturedef.scope, "phase": self.active["phase"], "success": not bool(result.excinfo)},
                      execution_id=self.active["id"])

    @pytest.hookimpl(hookwrapper=True, tryfirst=True)
    def pytest_runtest_makereport(self, item, call):
        outcome = yield
        r = outcome.get_result()
        if not self.active:
            return
        error = str(r.longrepr) if r.longrepr else ""
        p = {"phase": r.when, "outcome": r.outcome, "nodeid": r.nodeid, "start": timestamp(r.start),
             "end": timestamp(r.stop), "duration_seconds": r.duration, "wasxfail": getattr(r, "wasxfail", None),
             "strict_xpass": r.when == "call" and r.failed and error.startswith("[XPASS(strict)]"),
             "longrepr": clipped(error), "sections": [{"name": k, **clipped(v)} for k, v in r.sections]}
        self.active["reports"][r.when] = p
        sent = self.emit("execution.phase", p, execution_id=self.active["id"])
        if sent:
            self.active["phase_ids"].append(sent["event_id"])
        if r.when == "teardown":
            self.finish_execution()

    def symbol_hits(self, evidence, lines):
        from .files import decode, location, symbols
        version = evidence["version_id"]
        if not version:
            return []
        if version not in self.symbols:
            text, _ = decode(self.store.read_blob(evidence["loaded_hash"]))
            self.symbols[version] = symbols(evidence["path"], text, version)
        hits = defaultdict(list)
        for line in lines:
            hit = location(self.symbols[version], line)
            if hit:
                hits[hit["symbol_id"]].append(line)
        return [{"symbol_id": sid, "lines": touched} for sid, touched in hits.items()]

    def report_coverage(self):
        self.coverage.stop()
        threading.Thread.start = self.original_start
        data = self.coverage.get_data()
        if self.thread_seen:
            self.gap("thread started during run; contexts may cross instance boundaries", "all per-instance coverage")
        for context in sorted(data.measured_contexts()):
            data.set_query_contexts(["^" + re.escape(context) + "$"])
            eid, _, phase = context.partition("|")
            for filename in sorted(data.measured_files()):
                lines = sorted(data.lines(filename) or [])
                if not lines or filename not in self.loads.paths:
                    continue
                payload = {**self.loads.evidence(filename), "phase": phase or None, "lines": lines,
                           "arcs": sorted(data.arcs(filename) or []), "relation_type": "dynamic_coverage"}
                payload["symbols"] = self.symbol_hits(payload, lines)
                if eid and phase and not self.thread_seen:
                    self.emit("coverage.recorded", payload, execution_id=eid)
                else:
                    self.emit("coverage.unassigned", payload)

    def pytest_sessionfinish(self, session, exitstatus):
        if self.coverage:
            self.report_coverage()
        if self.loads:
            self.loads.enabled = False
            for filename in sorted(self.loads.loads):
                self.emit("environment.observed", {"kind": "module_load", **self.loads.evidence(filename)})
        self.emit("pytest.session", {"stage": "finish", "exit_code": int(exitstatus), "worker_id": self.worker})
        if self.direct:
            self.emit("run.ended", {"exit_code": int(exitstatus), "status": "pytest_sessionfinish",
                                   "process_exit_observed": False, "stdout": None, "stderr": None})


def pytest_configure(config):
    project, state = os.environ.get("TRACEATLAS_PROJECT"), os.environ.get("TRACEATLAS_STATE")
    if not project or not state:
        return
    ids = json.loads(os.environ.get("TRACEATLAS_IDS", "{}"))
    parent_pid = os.environ.get("TRACEATLAS_LAUNCH_PARENT_PID")
    if parent_pid and str(os.getppid()) != parent_pid and not hasattr(config, "workerinput"):
        ids = {}
    direct = not ids.get("run_id")
    if direct:
        ids["run_id"] = new_id("run")
    config.pluginmanager.register(Plugin(config, Store(project, state), ids, direct), "traceatlas-probe")


# These bytecodes can only use the supplied primitive arguments and constants.
# Restrict exact input types to avoid overloaded user operations. Unrecognised
# bytecode or values still run the test, with no claim about its depth.
PURE_OPS = {"RESUME", "LOAD_FAST", "LOAD_FAST_BORROW", "LOAD_CONST", "COMPARE_OP", "BINARY_OP",
            "POP_JUMP_FORWARD_IF_FALSE", "POP_JUMP_IF_FALSE", "POP_JUMP_FORWARD_IF_TRUE",
            "POP_JUMP_IF_TRUE", "RETURN_VALUE", "RETURN_CONST", "UNARY_NEGATIVE", "NOP"}
PRIMITIVES = {int, bool, float, str, type(None)}


class RuntimeChecks:
    def __init__(self, plugin):
        self.plugin = plugin

    def _record_check(self, kind, facts):
        if self.plugin and self.plugin.active:
            active = self.plugin.active
            record = self.plugin.emit("environment.observed", {"kind": kind, **facts, "phase": active["phase"]},
                                      execution_id=active["id"])
            if record:
                active["evidence"].append(record)

    def sqlite_engine(self):
        from .pytest_reference import sqlite_engine
        sqlite_engine(self)

    def traceatlas_ui(self):
        from .pytest_reference import traceatlas_ui
        traceatlas_ui(self)

    def pure_equal(self, function, args, expected):
        """Run and compare a bounded pure Python computation."""
        actual = function(*args)
        ok = actual == expected
        verified = (type(function) is types.FunctionType and not function.__closure__
                    and not function.__defaults__ and not function.__kwdefaults__
                    and all(type(x) in PRIMITIVES for x in (*args, actual, expected))
                    and all(type(x) in PRIMITIVES for x in function.__code__.co_consts)
                    and all(i.opname in PURE_OPS for i in dis.get_instructions(function)))
        origin = {}
        if type(function) is types.FunctionType and self.plugin:
            origin = self.plugin.loads.evidence(function.__code__.co_filename)
        self._record_check("pure_value_check", {"verified": bool(verified and origin.get("version_id")),
                     "assertion_passed": bool(ok), "relation_type": "behavior_check", **origin,
                     "target": getattr(function, "__qualname__", None)})
        assert ok, f"expected {expected!r}, observed {actual!r}"

    def mock_called_with(self, mock, *args, **kwargs):
        """Check actual Mock call history, preserving the pytest assertion result."""
        if not isinstance(mock, Mock):
            raise TypeError("mock_called_with needs unittest.mock.Mock")
        try:
            mock.assert_called_with(*args, **kwargs)
        except AssertionError:
            self._record_check("mock_call_check", {"verified": bool(mock.call_count), "assertion_passed": False,
                                             "call_count": mock.call_count, "target": "unittest.mock.Mock"})
            raise
        self._record_check("mock_call_check", {"verified": True, "assertion_passed": True,
                                         "call_count": mock.call_count, "target": "unittest.mock.Mock"})


@pytest.fixture
def traceatlas_check(request):
    return RuntimeChecks(request.config.pluginmanager.getplugin("traceatlas-probe"))
