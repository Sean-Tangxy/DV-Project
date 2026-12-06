"""Evidence regressions shared by offline imports and live command events."""
import json

import pytest

from traceatlas.bundle_adapter import build_group3_bundle, filter_bundle_by_subdir
from traceatlas.files import allowed, scan
from traceatlas.pytest_static import analyze_test_file
from traceatlas.store import Store
from traceatlas.verification import command_checks, parse_junit_xml, parse_unittest_output


def test_unittest_results_are_observed_not_reconstructed_from_current_source(tmp_path):
    project = tmp_path / "app"
    (project / "tests").mkdir(parents=True)
    (project / "engine.py").write_text("def choose(x):\n return x\n", encoding="utf-8")
    (project / "tests/test_engine.py").write_text(
        "import unittest\nfrom engine import choose\nclass EngineChecks(unittest.TestCase):\n"
        " def test_old(self):\n  self.assertEqual(choose(1),1)\n"
        " def test_new(self):\n  self.assertEqual(choose(2),2)\n", encoding="utf-8")
    store = Store(project, project / ".traceatlas")
    scan(store)
    output = "test_old (test_engine.EngineChecks.test_old) ... ok\nRan 1 test in 0.01s\nOK\n"
    store.emit("tool.ended", {"tool_type": "commandExecution", "command": "python -m unittest discover -s tests -v",
                              "cwd": str(project), "output": output, "exit_code": 0},
               session_id="s", turn_id="t", tool_call_id="call-test", timestamp="2026-12-01T10:00:00Z")
    bundle = build_group3_bundle(store)
    depth = bundle["pytestDepth"]
    assert len(depth["runs"]) == 1
    run = next(iter(depth["runs"].values()))
    assert len(run[2]) == 1
    item = depth["catalog"][run[2][0][0]]
    assert item[0] == "tests/test_engine.py::EngineChecks::test_old"
    assert "engine.py" in item[2]
    assert item[4]["target_basis"] == "static_reference"
    assert item[4]["version_basis"] == "snapshot_candidate"
    assert run[7]["unit"] == "instance"
    # Do not add the newly-written definition to an older run.
    assert all("test_new" not in row[0] for row in depth["catalog"])


@pytest.mark.parametrize("owner", ["test_mod.ExampleTests", "test_mod.ExampleTests.test_a"])
def test_unittest_python_versions_and_failure_status(owner):
    output = f"test_a ({owner}) ... FAIL\ntest_b (test_mod.ExampleTests.test_b) ... skipped 'no engine'\nRan 2 tests in 0.03s\nFAILED (failures=1, skipped=1)\n"
    result = parse_unittest_output(output)[0]
    assert result["outcomes"] == {"failed": 1, "skipped": 1, "passed": 0}
    assert result["items"][0]["identity"] == "test_mod.ExampleTests.test_a"
    assert result["items"][1]["result"] == "skipped"


def test_summary_never_invents_cases_and_compound_exit_is_not_per_step():
    checks = command_checks("python tests/gui_smoke.py; python -m unittest discover -s tests -v",
                            "Ran 19 tests in 0.5s\nOK\n", 0)
    assert checks[0]["status"] == "unknown"
    assert checks[0]["exit_code"] is None
    assert checks[1]["status"] == "pass"
    assert checks[1]["total"] == 19
    assert checks[1]["items"] == []


def test_only_actual_invocations_are_classified():
    assert command_checks('rg "pytest|unittest" README.md', "19 passed", 0) == []
    assert command_checks('python -c "print(\'pytest -q\')"', "19 passed", 0) == []
    assert command_checks("Get-Content tests/gui_smoke.py", "", 0) == []
    assert command_checks('python "tests/gui_smoke.py"', "", 0)[0]["status"] == "completed"


def test_static_compile_targets_and_nested_working_directory(tmp_path):
    sub = tmp_path / "backend"
    sub.mkdir()
    check = command_checks('python -m py_compile "engine.py" api.py', "", 0, cwd=str(sub), project=tmp_path)[0]
    assert check["paths"] == ["backend/engine.py", "backend/api.py"]
    assert check["kind"] == "static"
    assert check["status"] == "pass"
    via_uri = command_checks('python -u tests/smoke.py', '', 0, cwd=sub.as_uri(), project=tmp_path, test_paths={"backend/tests/smoke.py"})
    assert via_uri[0]["paths"] == ["backend/tests/smoke.py"]


def test_generated_outputs_are_configurable_and_build_source_survives(tmp_path):
    (tmp_path / "build").mkdir()
    (tmp_path / "build/tasks.py").write_text("print('source')", encoding="utf-8")
    store = Store(tmp_path, tmp_path / ".traceatlas")
    assert allowed(store, "build/tasks.py")  # No build ecosystem marker.
    (tmp_path / "app.spec").write_text("# PyInstaller", encoding="utf-8")
    assert not allowed(store, "build/tasks.py")
    assert allowed(store, "build.ps1")
    assert allowed(store, "build/tasks.py", {"include_generated": True})
    assert not allowed(store, ".git/config", {"include_generated": True})


def test_old_generated_baselines_do_not_reappear_in_map(tmp_path):
    (tmp_path / "build").mkdir()
    (tmp_path / "build/output.txt").write_text("generated", encoding="utf-8")
    (tmp_path / "engine.py").write_text("x=1", encoding="utf-8")
    store = Store(tmp_path, tmp_path / ".traceatlas")
    scan(store)
    assert "build/output.txt" in build_group3_bundle(store)["dataset"]["mapFiles"]
    (tmp_path / "app.spec").write_text("# generated output marker", encoding="utf-8")
    bundle = build_group3_bundle(store)
    assert "build/output.txt" not in bundle["dataset"]["mapFiles"]
    assert bundle["dataset"]["captureSummary"]["excludedFiles"] == 1


def test_duplicate_test_names_are_not_arbitrarily_mapped(tmp_path):
    for folder in ("a", "b"):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "test_same.py").write_text("import unittest\nclass Checks(unittest.TestCase):\n def test_x(self):\n  self.assertTrue(True)\n", encoding="utf-8")
    store = Store(tmp_path, tmp_path / ".traceatlas")
    scan(store)
    store.emit("tool.ended", {"tool_type": "commandExecution", "command": "python -m unittest discover -v",
                              "output": "test_x (test_same.Checks.test_x) ... ok\nRan 1 test in 0.01s\nOK\n", "exit_code": 0}, session_id="s", turn_id="t")
    item = build_group3_bundle(store)["pytestDepth"]["catalog"][0]
    assert item[4]["file"] == ""
    assert item[2] == {}


def test_junit_adapter_uses_supplied_results_and_rejects_entities():
    report = parse_junit_xml('<testsuite><testcase classname="Checks" name="a"/><testcase name="b"><failure/></testcase><testcase name="c"><skipped/></testcase></testsuite>')
    assert report["outcomes"] == {"passed": 1, "failed": 1, "skipped": 1}
    assert parse_junit_xml('<!DOCTYPE x [<!ENTITY x "bad">]><testsuite/>') is None


def test_unittest_alias_and_inherited_classes_are_discovered():
    text = "from unittest import TestCase as Base\nclass Common(Base):\n pass\nclass Checks(Common):\n def test_ok(self):\n  self.assertTrue(True)\n"
    assert analyze_test_file("tests/test_x.py", text, {})[0]["nodeid"].endswith("::Checks::test_ok")


def test_pytest_plugin_and_command_are_not_counted_twice(tmp_path):
    store = Store(tmp_path, tmp_path / ".traceatlas")
    args = dict(session_id="s", turn_id="t", tool_call_id="call-1")
    store.emit("run.started", {"argv": ["pytest", "-q"], "cwd": str(tmp_path)},
               run_id="plugin", timestamp="2026-12-01T10:00:01Z", **args)
    store.emit("execution.started", {"nodeid": "tests/test_a.py::test_ok"}, run_id="plugin", execution_id="x", **args)
    store.emit("execution.ended", {"outcome": "passed"}, run_id="plugin", execution_id="x", **args)
    store.emit("run.ended", {"exit_code": 0}, run_id="plugin", timestamp="2026-12-01T10:00:02Z", **args)
    payload = {"tool_type": "commandExecution", "command": "pytest -q", "cwd": str(tmp_path),
               "output": "1 passed in 0.01s", "exit_code": 0, "started_at": "2026-12-01T10:00:00Z"}
    store.emit("tool.ended", payload, timestamp="2026-12-01T10:00:03Z", **args)
    store.emit("codex.pytest_observed", {**payload, "outcomes": {"passed": 1}}, run_id="transcript", timestamp="2026-12-01T10:00:03Z", **args)
    # A second run nearby is still a separate run, despite the same result.
    store.emit("tool.ended", {**payload, "started_at": "2026-12-01T10:00:04Z"},
               timestamp="2026-12-01T10:00:05Z", session_id="s", turn_id="t", tool_call_id="call-2")
    bundle = build_group3_bundle(store)
    assert len(bundle["pytestDepth"]["runs"]) == 2
    plugin = bundle["pytestDepth"]["runs"]["plugin"]
    assert plugin[7]["association"] == "call_id"
    command = next(e for e in bundle["dataset"]["events"] if e["id"] == plugin[6])
    assert command["tool_call_id"] == "call-1"


def test_pytest_summary_has_no_invented_current_cases(tmp_path):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests/test_x.py").write_text("def test_a():\n assert True\ndef test_b():\n assert True\n", encoding="utf-8")
    store = Store(tmp_path, tmp_path / ".traceatlas")
    scan(store)
    store.emit("codex.pytest_observed", {"command": "pytest -q", "outcomes": {"passed": 2}, "output": "2 passed"}, session_id="s", turn_id="t", run_id="r")
    run = build_group3_bundle(store)["pytestDepth"]["runs"]["r"]
    assert run[2] == []
    assert run[3] == 2
