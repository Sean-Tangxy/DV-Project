"""Explicit pytest plugin. Configure TRACEATLAS_PROJECT and TRACEATLAS_STATE."""
import datetime
import dis
import types
from unittest.mock import Mock, NonCallableMock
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

from .depth import classify, classify_test_ast
from .files import decode, settings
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

    def __init__(self, project, rows, on_signal=None, allow_disk_fallback=False, ignore_state_dir=None):
        self.paths = {}
        self.norm_to_canon = {}
        for r in rows:
            canon = str((project / r["path"]).resolve())
            norm = os.path.normcase(canon)
            self.paths[canon] = r
            self.norm_to_canon[norm] = canon
        self.pending = {}
        self.loads = defaultdict(set)
        self.enabled = True
        self.on_signal = on_signal
        self.allow_disk_fallback = allow_disk_fallback
        self.ignore_state_norm = os.path.normcase(str(Path(ignore_state_dir).resolve())) if ignore_state_dir else None
        for module in tuple(sys.modules.values()):
            path = vars(module).get("__file__") if isinstance(module, types.ModuleType) else None
            canon = self._canon(path)
            if canon:
                self.loads[canon].add(None)
        sys.addaudithook(self.observe)

    def _canon(self, filename):
        if not isinstance(filename, str) or not filename:
            return None
        if filename in self.paths:
            return filename
        try:
            norm = os.path.normcase(str(Path(filename).resolve()))
        except OSError:
            norm = os.path.normcase(filename)
        return self.norm_to_canon.get(norm)

    def observe(self, event, args):
        if not self.enabled:
            return
        if self.on_signal:
            if event == "sqlite3.connect":
                db_arg = str(args[0]) if args else ""
                if not (self.ignore_state_norm and self.ignore_state_norm in os.path.normcase(db_arg)):
                    self.on_signal("sqlite_used")
            elif event == "subprocess.Popen":
                self.on_signal("subprocess_used")
            elif event in ("socket.connect", "socket.bind"):
                self.on_signal("socket_used")
        if event == "compile":
            source, filename = args
            canon = self._canon(filename)
            if not isinstance(source, bytes) or not canon:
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
                    self.pending[threading.get_ident(), id(frame), canon] = hashlib.sha256(source).hexdigest()
                    break
                frame = frame.f_back
        elif event == "exec":
            code, = args
            canon = self._canon(code.co_filename)
            if canon and code.co_name == "<module>":
                frame = sys._getframe(1)
                digest = None
                for _ in range(5):
                    if not frame:
                        break
                    if frame.f_code.co_name == "exec_module":
                        digest = self.pending.pop((threading.get_ident(), id(frame), canon), None)
                        break
                    frame = frame.f_back
                self.loads[canon].add(digest)

    def evidence(self, filename):
        canon = self._canon(filename)
        row = self.paths.get(canon) if canon else None
        observed = self.loads.get(canon, set()) if canon else set()
        if row and observed == {row["blob_hash"]}:
            return {"path": row["path"], "file_id": row["file_id"], "version_id": row["version_id"],
                    "loaded_hash": row["blob_hash"], "version_status": "compiler_input"}
        if row and self.allow_disk_fallback and not (observed - {None, row["blob_hash"]}):
            try:
                if hashlib.sha256(Path(canon).read_bytes()).hexdigest() == row["blob_hash"]:
                    return {"path": row["path"], "file_id": row["file_id"], "version_id": row["version_id"],
                            "loaded_hash": row["blob_hash"], "version_status": "disk_verified"}
            except OSError:
                pass
        return {"path": row["path"] if row else None, "file_id": row["file_id"] if row else None,
                "version_id": None, "version_status": "unproven",
                "observed_hashes": sorted(h for h in observed if h)}


class StdlibCoverageTracer:
    """Zero-dependency per-context line tracer (`sys.settrace`) used when `coverage.py` is absent."""

    def __init__(self, loads: LoadedSources):
        self.loads = loads
        self.context = ""
        self.hits = defaultdict(lambda: defaultdict(set))
        self.prev_trace = None

    def start(self):
        self.prev_trace = sys.gettrace()
        sys.settrace(self._trace_call)

    def stop(self):
        sys.settrace(self.prev_trace)

    def switch_context(self, ctx: str):
        self.context = ctx or ""

    def _trace_call(self, frame, event, arg):
        if event != "call":
            return None
        canon = self.loads._canon(frame.f_code.co_filename)
        if not canon:
            return None
        ctx = self.context
        if ctx:
            self.hits[ctx][canon].add(frame.f_lineno)

        def _trace_line(f, ev, _a):
            if ev == "line" and self.context:
                self.hits[self.context][canon].add(f.f_lineno)
            return _trace_line

        return _trace_line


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
        self.stdlib_tracer = None
        self.original_start = None
        self.orig_mock_call = None
        self.thread_seen = False
        self.loads = None
        self.product_modules = []
        self.engine_modules = ()
        self.conftest_text = None
        self.test_texts = {}
        self.worker = os.environ.get("PYTEST_XDIST_WORKER", "main")
        self.partial = False
        self.disabled = False

    def emit(self, name, payload, **fields):
        if self.disabled:
            return None
        prev_emitting = getattr(self, "_emitting", False)
        self._emitting = True
        try:
            return self.store.emit(name, payload, source="pytest_plugin", **self.ids, **fields)
        except Exception as exc:
            self.disabled = True
            print("TraceAtlas probe disabled after storage error: " + str(exc), file=sys.__stderr__)
            return None
        finally:
            self._emitting = prev_emitting

    def gap(self, reason, scope):
        return self.emit("capture.gap", {"reason": reason, "scope": scope},
                         provenance={"kind": "observed", "completeness": "partial", "evidence_ids": []})

    def _install_thread_and_mock_hooks(self):
        if self.original_start is None:
            self.original_start = threading.Thread.start

            def observed_thread_start(thread, *args, **kwargs):
                self.thread_seen = True
                return self.original_start(thread, *args, **kwargs)

            threading.Thread.start = observed_thread_start

        if self.orig_mock_call is None:
            orig_call = Mock._mock_call
            self.orig_mock_call = orig_call
            plugin_self = self

            def observed_mock_call(mock_self, *args, **kwargs):
                plugin_self._record_signal("mocks_used")
                return orig_call(mock_self, *args, **kwargs)

            Mock._mock_call = observed_mock_call

    def _restore_thread_and_mock_hooks(self):
        if self.original_start is not None:
            threading.Thread.start = self.original_start
            self.original_start = None
        if self.orig_mock_call is not None:
            Mock._mock_call = self.orig_mock_call
            self.orig_mock_call = None

    def pytest_sessionstart(self, session):
        from .files import scan
        if self.direct:
            self.emit("run.started", {"argv": list(sys.argv), "cwd": str(Path.cwd()), "launcher": "explicit_plugin"})
            rows = [r for r in scan(self.store) if r["path"].endswith(".py")]
            self.emit("run.sources", {"files": rows, "version_status": "start_observation"})
        else:
            manifests = self.store.events(run_id=self.ids["run_id"], event_type="run.sources")
            rows = manifests[-1]["payload"]["files"] if manifests else []
        self.loads = LoadedSources(
            self.store.project,
            rows,
            on_signal=self._record_signal,
            allow_disk_fallback=self.direct,
            ignore_state_dir=self.store.state,
        )
        self.static = StaticIndex(self.store, rows)
        self.engine_modules = tuple(settings(self.store).get("engine_modules") or ())
        self.product_modules = []
        for r in rows:
            rel_p = r["path"].replace("\\", "/")
            fname = rel_p.rsplit("/", 1)[-1].lower()
            is_test = fname == "conftest.py" or fname.startswith("test_") or fname.endswith("_test.py") or "/tests/" in ("/" + rel_p)
            if fname == "conftest.py" and self.conftest_text is None:
                try:
                    self.conftest_text, _ = decode(self.store.read_blob(r["blob_hash"]))
                except Exception:
                    pass
            elif not is_test and rel_p.endswith(".py"):
                self.product_modules.append(rel_p[:-3].replace("/", "."))

        self._install_thread_and_mock_hooks()
        pm = self.config.pluginmanager
        packages = {d.project_name: d.version for _, d in pm.list_plugin_distinfo()}
        self.emit("pytest.session", {"stage": "start", "pid": os.getpid(), "python": sys.version,
                                    "executable": sys.executable, "prefix": sys.prefix,
                                    "pytest": pytest.__version__, "plugins": packages, "worker_id": self.worker})
        self.partial = bool(self.worker != "main" or getattr(self.config.option, "numprocesses", 0))
        if self.partial:
            self.gap("xdist enabled; coverage attribution and worker restarts are outside this probe", "parallel coverage and cross-worker retries")
            return
        if os.environ.get("TRACEATLAS_COVERAGE") == "0":
            self.gap("coverage disabled by configuration", "per-instance line and branch coverage")
            return
        if not self.loads.paths:
            self.gap("empty source manifest", "per-instance coverage")
            return

        try:
            import coverage
        except ImportError:
            self.stdlib_tracer = StdlibCoverageTracer(self.loads)
            self.stdlib_tracer.start()
            self.emit("environment.observed", {"kind": "coverage_config", "coverage": "stdlib_settrace",
                                              "branches": False, "contexts": "execution_id|phase",
                                              "scope": "current process, manifest files"})
            return

        if coverage.Coverage.current() or getattr(self.config.option, "cov_source", None):
            self.gap("another coverage controller or unsupported scheduling mode", "per-instance line and branch coverage")
            return
        self.coverage = coverage.Coverage(data_file=None, branch=True, config_file=False,
                                          include=list(self.loads.paths))
        # Python 3.14 can default to sysmon, which can lose repeated hits across
        # manually switched contexts. Use the tracing cores that support them.
        try:
            self.coverage.set_option("run:core", "ctrace")
        except coverage.exceptions.ConfigError:
            self.coverage.set_option("run:timid", True)
        self.coverage.start()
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

    def _record_signal(self, signal_name):
        if getattr(self, "_emitting", False):
            return
        if self.active and self.active.get("phase") in ("setup", "call"):
            self.active["signals"].add(signal_name)

    def start_execution(self, item):
        eid = new_id("exec")
        self.attempts[item.nodeid] += 1
        fixtures = set(getattr(item, "fixturenames", ()))
        signals = set()
        if fixtures & {"monkeypatch", "mocker", "respx_mock", "httpx_mock", "requests_mock"}:
            signals.add("mocks_used")
        if fixtures & {"page", "browser", "context", "selenium", "qtbot"}:
            signals.add("ui_used")
        self.active = {"id": eid, "reports": {}, "phase_ids": [], "evidence": [], "phase": None,
                       "entered_call": False, "item": item, "signals": signals}
        attempt = getattr(item, "execution_count", None) or self.attempts[item.nodeid]
        self.emit("execution.started", {**self.item_data(item), "attempt": attempt, "worker_id": self.worker,
                                       "grouping": "worker_setup" if self.partial else "single_process_setup"},
                  execution_id=eid)

    def _load_test_source(self, item, meta):
        path_key = str(Path(item.path).resolve())
        if path_key not in self.test_texts:
            txt = None
            canon = self.loads._canon(path_key) if self.loads else None
            row = self.loads.paths.get(canon) if canon else None
            if row and row.get("blob_hash"):
                try:
                    txt, _ = decode(self.store.read_blob(row["blob_hash"]))
                except Exception:
                    txt = None
            if txt is None:
                try:
                    txt = Path(path_key).read_text(encoding="utf-8", errors="replace")
                except OSError:
                    txt = ""
            self.test_texts[path_key] = txt
        return self.test_texts[path_key]

    def finish_execution(self, *, interrupted=False):
        active = self.active
        self.active = None
        probe_ev = None
        if active.get("signals"):
            probe_ev = self.emit("environment.observed", {"kind": "runtime_probe", "verified": False,
                                 "signals": sorted(active["signals"])}, execution_id=active["id"])
        meta = self.item_data(active["item"])
        value = "interrupted" if interrupted else classify_outcome(active["reports"])
        self.emit("execution.ended", {**meta, "outcome": value,
                  "entered_call": active["entered_call"], "reported_phases": list(active["reports"])},
                  execution_id=active["id"], provenance={"kind": "derived",
                  "completeness": "partial" if value in ("unknown", "interrupted") else "complete",
                  "evidence_ids": active["phase_ids"]})
        depth = classify(active["evidence"])
        if depth["depth"] == "unknown":
            test_txt = self._load_test_source(active["item"], meta)
            rt_signals = {sig: True for sig in active.get("signals", ())}
            ast_res = classify_test_ast(
                test_txt,
                nodeid=meta["nodeid"],
                product_modules=self.product_modules,
                engine_modules=self.engine_modules,
                conftest_text=self.conftest_text,
                runtime_signals=rt_signals,
            )
            ev_ids = list(active["phase_ids"])
            if probe_ev:
                ev_ids.append(probe_ev["event_id"])
            depth = {
                "depth": ast_res["depth"],
                "reason": ast_res["reason"],
                "rule_version": ast_res["rule_version"],
                "evidence_ids": ev_ids,
            }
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
            ctx = self.active["id"] + "|" + phase if phase else ""
            if self.coverage:
                self.coverage.switch_context(ctx)
            elif self.stdlib_tracer:
                self.stdlib_tracer.switch_context(ctx)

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
        data = self.coverage.get_data()
        if self.thread_seen:
            self.gap("thread started during run; contexts may cross instance boundaries", "all per-instance coverage")
        for context in sorted(data.measured_contexts()):
            data.set_query_contexts(["^" + re.escape(context) + "$"])
            eid, _, phase = context.partition("|")
            for filename in sorted(data.measured_files()):
                canon = self.loads._canon(filename)
                lines = sorted(data.lines(filename) or [])
                if not lines or not canon:
                    continue
                payload = {**self.loads.evidence(canon), "phase": phase or None, "lines": lines,
                           "arcs": sorted(data.arcs(filename) or []), "relation_type": "dynamic_coverage"}
                payload["symbols"] = self.symbol_hits(payload, lines)
                if eid and phase and not self.thread_seen:
                    self.emit("coverage.recorded", payload, execution_id=eid)
                else:
                    self.emit("coverage.unassigned", payload)

    def report_stdlib_coverage(self):
        self.stdlib_tracer.stop()
        if self.thread_seen:
            self.gap("thread started during run; contexts may cross instance boundaries", "all per-instance coverage")
        for context in sorted(self.stdlib_tracer.hits):
            eid, _, phase = context.partition("|")
            by_file = self.stdlib_tracer.hits[context]
            for canon in sorted(by_file):
                lines = sorted(by_file[canon])
                if not lines or canon not in self.loads.paths:
                    continue
                payload = {**self.loads.evidence(canon), "phase": phase or None, "lines": lines,
                           "arcs": [], "relation_type": "dynamic_coverage"}
                payload["symbols"] = self.symbol_hits(payload, lines)
                if eid and phase and not self.thread_seen:
                    self.emit("coverage.recorded", payload, execution_id=eid)
                else:
                    self.emit("coverage.unassigned", payload)

    def pytest_sessionfinish(self, session, exitstatus):
        try:
            if self.coverage:
                self.report_coverage()
            elif self.stdlib_tracer:
                self.report_stdlib_coverage()
        finally:
            self._restore_thread_and_mock_hooks()
        if self.loads:
            self.loads.enabled = False
            for filename in sorted(self.loads.loads):
                self.emit("environment.observed", {"kind": "module_load", **self.loads.evidence(filename)})
        self.emit("pytest.session", {"stage": "finish", "exit_code": int(exitstatus), "worker_id": self.worker})
        if self.direct:
            self.emit("run.ended", {"exit_code": int(exitstatus), "status": "pytest_sessionfinish",
                                   "process_exit_observed": False, "stdout": None, "stderr": None})


def pytest_configure(config):
    if config.pluginmanager.hasplugin("traceatlas-probe"):
        return
    project, state = os.environ.get("TRACEATLAS_PROJECT"), os.environ.get("TRACEATLAS_STATE")
    if not project or not state:
        return
    ids = json.loads(os.environ.get("TRACEATLAS_IDS", "{}"))
    root_pid = os.environ.get("TRACEATLAS_PYTEST_ROOT_PID")
    if root_pid and str(os.getpid()) != root_pid and not hasattr(config, "workerinput"):
        ids = {}
    direct = not ids.get("run_id")
    if direct:
        ids["run_id"] = new_id("run")
    config.pluginmanager.register(Plugin(config, Store(project, state), ids, direct), "traceatlas-probe")


# These bytecodes can only use the supplied primitive arguments and constants.
# Restrict exact input types to avoid overloaded user operations. Unrecognised
# bytecode or values still run the test, with no claim about its depth.
PURE_OPS = {"RESUME", "LOAD_FAST", "LOAD_FAST_BORROW", "LOAD_CONST", "LOAD_SMALL_INT",
            "COMPARE_OP", "BINARY_OP", "BINARY_ADD", "BINARY_SUBTRACT", "BINARY_MULTIPLY",
            "POP_JUMP_FORWARD_IF_FALSE", "POP_JUMP_IF_FALSE", "POP_JUMP_FORWARD_IF_TRUE",
            "POP_JUMP_IF_TRUE", "RETURN_VALUE", "RETURN_CONST", "UNARY_NEGATIVE", "NOP", "NOT_TAKEN"}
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
