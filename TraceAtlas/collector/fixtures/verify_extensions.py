"""Validate pytest-cov coexistence, two local xdist workers and rerun IDs."""
import json
import os
import subprocess
from pathlib import Path
import sys
import tempfile
import zipfile

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0,str(BASE))
from traceatlas.pytest_runner import run_pytest
from traceatlas.store import Store, utcnow


def main(output):
    # Load exactly the target extension in each real process.
    os.environ["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    cases = {}
    with tempfile.TemporaryDirectory(prefix="traceatlas-extensions-") as scratch:
        project = Path(scratch)/"project"
        project.mkdir()
        (project/"units.py").write_text("def plus(x):\n    return x + 1\n")
        (project/"test_units.py").write_text("import pytest\nfrom units import plus\n"
                                            "@pytest.mark.parametrize('x',[1,2,3,4])\n"
                                            "def test_plus(x):\n    assert plus(x)==x+1\n")
        (project/"test_retry.py").write_text("from pathlib import Path\n"
                                            "def test_retry():\n    p=Path('attempt.txt')\n    if not p.exists():\n"
                                            "        p.write_text('seen')\n        assert False\n    assert p.read_text()=='seen'\n")
        store = Store(project,Path(scratch)/"state")
        for label,args in (("pytest_cov",["-p","pytest_cov.plugin","--cov=units","test_units.py"]),
                           ("xdist",["-p","xdist.plugin","-n","2","test_units.py"]),
                           ("rerun",["-p","pytest_rerunfailures","--reruns","1","test_retry.py"])):
            code = run_pytest(store,["-q","--basetemp",str(Path(scratch)/f"pytest-{label}"),*args])
            rid = store.events(event_type="run.started")[-1]["run_id"]
            es = store.events(run_id=rid)
            sel = lambda kind: [e for e in es if e["event_type"]==kind]
            cases[label] = {"code":code, "run_id":rid, "args":args, "collection_ids":[e["payload"]["collection_item_id"] for e in sel("pytest.collected")],
                            "executions":[(e["execution_id"],e["payload"]["collection_item_id"],e["payload"]["worker_id"], e["payload"]["attempt"]) for e in sel("execution.started")],
                            "outcomes":[e["payload"]["outcome"] for e in sel("execution.ended")],
                            "gaps":[e["payload"] for e in sel("capture.gap")],"coverage_events":len(sel("coverage.recorded"))}
            assert code == 0, label
            if label != "rerun":
                assert len(sel("pytest.collected")) == len(sel("execution.started")) == 4
                assert cases[label]["outcomes"] == ["passed"]*4
                assert not sel("coverage.recorded") and sel("capture.gap")
            if label == "xdist":
                assert {e["payload"]["worker_id"] for e in sel("execution.started")} == {"gw0","gw1"}
                assert {e["payload"]["collection_item_id"] for e in sel("execution.started")} == set(cases[label]["collection_ids"])
            if label == "rerun":
                assert len(sel("pytest.collected")) == 1 and len(sel("execution.started")) == 2
                assert cases[label]["outcomes"] == ["failed","passed"]
                assert [e["payload"]["attempt"] for e in sel("execution.started")] == [1,2]
                assert len({e["execution_id"] for e in sel("coverage.recorded")}) == 2
        after = store.events()[-1]["sequence"]
        env = dict(os.environ, TRACEATLAS_PROJECT=str(project), TRACEATLAS_STATE=str(store.state))
        env["PYTHONPATH"] = os.pathsep.join([str(BASE), env.get("PYTHONPATH", "")])
        env.pop("TRACEATLAS_IDS", None)
        env.pop("TRACEATLAS_PYTEST_ROOT_PID", None)
        for label, flags in (("direct_plugin", ["-p", "traceatlas.pytest_plugin"]), ("unloaded_pytest", [])):
            argv = [sys.executable, "-m", "pytest", *flags, "-q", "test_units.py"]
            proc = subprocess.run(argv, cwd=project, env=env, capture_output=True, text=True)
            new = store.events(after=after)
            assert proc.returncode == 0 and "4 passed" in proc.stdout
            if label == "direct_plugin":
                starts = [e for e in new if e["event_type"] == "execution.started"]
                ends = [e for e in new if e["event_type"] == "run.ended"]
                assert len(starts) == 4 and len(ends) == 1
                assert ends[0]["payload"]["process_exit_observed"] is False
                after = new[-1]["sequence"]
            else:
                assert not new
            cases[label] = {"argv":argv, "actual_test_driver_exit_code":proc.returncode,
                            "driver_stdout":proc.stdout.strip(), "collector_events":len(new)}
        output.mkdir(parents=True,exist_ok=True)
        (output/"extension-results.json").write_text(json.dumps({"recorded_utc":utcnow(),"cases":cases},indent=2)+"\n")
        with zipfile.ZipFile(output/"extension-raw.zip","w",zipfile.ZIP_DEFLATED) as z:
            z.writestr("events.jsonl","".join(json.dumps(e)+"\n" for e in store.events()))
            for f in (store.state/"objects").iterdir():
                z.write(f,"objects/"+f.name)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
