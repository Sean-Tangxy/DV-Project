"""Reproduce C/D/E in a disposable Git-free workspace; retain source and raw facts."""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import signal
import sys
import tempfile
import zipfile

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))
from traceatlas.depth import reclassify
from traceatlas.files import scan
from traceatlas.pytest_runner import run_pytest
from traceatlas.store import Store, utcnow


def by_type(events, kind):
    return [e for e in events if e["event_type"] == kind]


def data(events, kind):
    return [e["payload"] for e in by_type(events, kind)]


def verify(base, output):
    project = Path(shutil.copytree(BASE / "fixtures" / "pytest_project", base / "workspace")).resolve()
    state = base / "state"
    store = Store(project, state)
    expected = json.loads((project / "expected.json").read_text())
    cases = {}
    output.mkdir(parents=True, exist_ok=True)

    def run(label, args, **kw):
        before = store.events()
        after = before[-1]["sequence"] if before else 0
        code = run_pytest(store, args, **kw)
        events = [e for e in store.events(after=after) if e.get("run_id")]
        run_id = events[0]["run_id"]
        ends = by_type(events, "execution.ended")
        cases[label] = {"run_id": run_id, "argv": data(events, "run.started")[0]["argv"],
                        "process_code": code, "run_end": data(events, "run.ended")[-1],
                        "selected": sum(e["selected"] for e in data(events, "pytest.collected")),
                        "deselected": len(by_type(events, "pytest.deselected")),
                        "started": len(by_type(events, "execution.started")), "ended": len(ends),
                        "outcomes": dict(Counter(e["payload"]["outcome"] for e in ends)),
                        "depths": dict(Counter(p["depth"] for p in data(events, "depth.classified"))),
                        "gaps": data(events, "capture.gap")}
        return events

    full = run("fixture", expected["args"])
    summary = cases["fixture"]
    assert summary["process_code"] == expected["exit_code"]
    assert summary["outcomes"] == expected["outcomes"] and summary["depths"] == expected["depths"], summary
    assert summary["started"] == summary["ended"] == expected["executions"]
    assert summary["deselected"] == expected["deselected"]
    assert len(by_type(full, "pytest.collected")) == expected["collected"]
    ids = {e["payload"]["nodeid"].split("::")[-1]: e["execution_id"] for e in by_type(full, "execution.started")}
    assert len(ids) == len(set(ids.values())) == 10
    for item in ("test_choose[negative]", "test_choose[positive]"):
        phase = next(e["payload"] for e in by_type(full, "execution.phase")
                     if e["execution_id"] == ids[item] and e["payload"]["phase"] == "call")
        assert any("stdout" in x["name"] and "case stdout" in x["text"] for x in phase["sections"])
        assert any("stderr" in x["name"] and "case stderr" in x["text"] for x in phase["sections"])
    phases = [e for e in by_type(full, "execution.phase") if e["execution_id"] == ids["test_setup"]]
    assert [p["payload"]["phase"] for p in phases] == ["setup", "teardown"]
    assert all(p["test_version_id"] for p in data(full, "execution.started"))
    static = data(full, "code.static_reference")
    assert any(p["target_path"] == "engine.py" and p["name"] == "choose" and p["symbol_id"] for p in static)
    assert all(p["status"] == "candidate" for p in static)
    assert sum(e["payload"]["strict_xpass"] for e in by_type(full, "execution.phase")) == 1
    computed = reclassify(full)
    assert computed == {e["execution_id"]: e["payload"] for e in by_type(full, "depth.classified")}

    def coverage_for(events, eid):
        return next(e for e in by_type(events, "coverage.recorded")
                    if e["execution_id"] == eid and e["payload"]["path"] == "engine.py" and
                    e["payload"]["phase"] == "call")
    negative = coverage_for(full, ids["test_choose[negative]"])
    positive = coverage_for(full, ids["test_choose[positive]"])
    for e in (negative, positive):
        assert e["payload"]["version_id"] and e["payload"]["symbols"] and e["payload"]["arcs"]
        assert hashlib.sha256(store.read_blob(e["payload"]["loaded_hash"])).hexdigest() == e["payload"]["loaded_hash"]
    assert set(negative["payload"]["lines"]) != set(positive["payload"]["lines"])
    repeated = run("same_nodeid", ["-q", "test_cases.py::test_choose[negative]"])
    assert data(repeated, "execution.started")[0]["nodeid"] == "test_cases.py::test_choose[negative]"
    assert by_type(repeated, "execution.started")[0]["execution_id"] != ids["test_choose[negative]"]
    only = run("collect_only", ["-q", "--collect-only"])
    assert len(data(only, "pytest.collected")) == expected["collected"] and not by_type(only, "execution.started")

    broken = project / "test_invalid.py"
    broken.write_text("def test_syntax(\n")
    invalid = run("collection_error", ["-q", broken.name])
    assert by_type(invalid, "pytest.collection_error") and not by_type(invalid, "execution.started")
    broken.unlink()
    special = project / "test_scenario.py"
    special.write_text("import pytest\ndef test_first():\n    pytest.exit('fixture early exit')\ndef test_later():\n    pass\n")
    cancelled = run("pytest_early_exit", ["-q", special.name])
    assert len(data(cancelled, "pytest.collected")) == 2
    assert [p["nodeid"] for p in data(cancelled,"execution.started")] == ["test_scenario.py::test_first"]
    special.write_text("import os,signal\ndef test_abrupt():\n    os.kill(os.getpid(),signal.SIGTERM)\n")
    killed = run("process_terminated", ["-q", special.name])
    assert data(killed, "run.ended")[0]["signal"] == signal.SIGTERM
    assert len(by_type(killed,"execution.started")) == 1 and not by_type(killed,"execution.ended")
    assert by_type(killed, "capture.gap")

    special.write_text("import time\ndef test_timeout():\n    time.sleep(30)\n")
    timed = run("timeout", ["-q", special.name], timeout=3)
    assert data(timed, "run.ended")[0]["status"] == "timed_out" and by_type(timed, "execution.started")
    assert not by_type(timed, "execution.ended") and by_type(timed, "capture.gap")

    # Run a loaded function after changing its file. The disk version differs
    # from the bytes used by the loader previously in this same process.
    special.write_text("from pathlib import Path\nimport engine\ndef test_edit():\n"
                       "    p=Path(engine.__file__)\n"
                       "    p.write_text(p.read_text().replace('return -number', 'return -number + 12'))\n"
                       "    assert engine.choose(-3)==3\n")
    changed = run("source_rewritten_during_run", ["-q", special.name])
    loaded = coverage_for(changed, by_type(changed, "execution.started")[0]["execution_id"])["payload"]
    disk = next(r for r in scan(store) if r["path"] == "engine.py")
    assert loaded["version_id"] == negative["payload"]["version_id"] != disk["version_id"]
    assert disk["blob_hash"] != loaded["loaded_hash"]
    assert not [e for e in by_type(changed, "coverage.recorded") if e["payload"]["version_id"] == disk["version_id"]]
    # Two source loads under the same filename: coverage.py aggregates by
    # filename, so suppress its version when the two hashes disagree.
    special.write_text("from pathlib import Path\nimport importlib,engine\ndef test_reload():\n"
                       "    assert engine.choose(-3)==15\n    p=Path(engine.__file__)\n"
                       "    p.write_text(p.read_text().replace('return -number + 12', 'return -number + 270'))\n"
                       "    importlib.reload(engine)\n    assert engine.choose(-3)==273\n")
    reloaded = run("multiple_loaded_versions", ["-q", special.name])
    assert data(reloaded, "run.ended")[0]["exit_code"] == 0
    uncertain = coverage_for(reloaded,by_type(reloaded, "execution.started")[0]["execution_id"])["payload"]
    assert uncertain["version_id"] is None and len(uncertain["observed_hashes"]) == 2
    assert uncertain["symbols"] == []
    source_check = {"negative": negative["payload"], "positive": positive["payload"], "confirmed_after_disk_edit": loaded,
                    "future_disk_version": disk, "two_loaded_versions": uncertain}

    special.write_text("from threading import Thread\nfrom engine import choose\ndef test_thread():\n"
                       "    t=Thread(target=choose,args=(-1,))\n    t.start()\n    t.join()\n")
    threaded = run("thread_partial", ["-q", special.name])
    assert by_type(threaded, "capture.gap") and not by_type(threaded, "coverage.recorded")
    assert by_type(threaded, "coverage.unassigned")

    shutil.copyfile(BASE / "fixtures" / "pytest_project" / "engine.py", project / "engine.py")
    measure = []
    for probe in ("0","1","1","0","0","1"):
        previous = os.environ.get("TRACEATLAS_COVERAGE")
        os.environ["TRACEATLAS_COVERAGE"] = probe
        try:
            sample = run("probe_timing_" + str(len(measure)), ["-q", "test_cases.py::test_unknown"])
        finally:
            if previous is None:
                os.environ.pop("TRACEATLAS_COVERAGE")
            else:
                os.environ["TRACEATLAS_COVERAGE"] = previous
        assert data(sample, "run.ended")[0]["exit_code"] == 0
        measure.append({"coverage": probe == "1", "duration_seconds": data(sample, "run.ended")[0]["duration_seconds"]})
    events = store.events()
    results = {"date_utc": utcnow(), "platform": platform.platform(), "python": sys.version,
               "pytest": data(full, "pytest.session")[0]["pytest"],
               "coverage": next(p["coverage"] for p in data(full, "environment.observed") if p.get("kind")=="coverage_config"),
               "fixture_expected": expected, "cases": cases, "version_checks": source_check, "timing_samples": measure,
               "git_present": (project / ".git").exists()}
    (output / "results.json").write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n")
    with zipfile.ZipFile(output / "raw-evidence.zip","w",zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("events.jsonl", "".join(json.dumps(e, ensure_ascii=False)+"\n" for e in events))
        for obj in sorted((state/"objects").iterdir()):
            archive.write(obj,"objects/"+obj.name)
    print(f"validated {len(cases)} real runs; evidence {output}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--evidence",type=Path,required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="traceatlas-verify-") as scratch:
        verify(Path(scratch), args.evidence)
