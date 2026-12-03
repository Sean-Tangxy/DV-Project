"""Run only the named, real reference engines; preserve all records and stdout."""
import argparse
import json
from pathlib import Path
import shutil
import sys
import tempfile
import zipfile

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))
from traceatlas.pytest_runner import run_pytest
from traceatlas.store import Store, utcnow


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--ui-html", type=Path, help="original TraceAtlas submission index")
    parser.add_argument("--evidence", type=Path, required=True)
    options = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="traceatlas-reference-") as scratch:
        project = Path(shutil.copytree(BASE / "fixtures" / "runtime_reference", Path(scratch)/"workspace"))
        state = Path(scratch)/"state"
        store = Store(project,state)
        if options.ui_html:
            shutil.copyfile(options.ui_html, project/"index.html")
        # The reference copies a 26 MB page for actual UI rendering. Capture its
        # digest in the adapter and keep the unchanged delivered original as the source.
        (state/"capture.json").write_text('{"exclude":["index.html"]}')
        target = "reference_checks.py" if options.ui_html else "reference_checks.py::test_sqlite_engine"
        code = run_pytest(store,["-q",target])
        events = store.events()
        checks = [e for e in events if e["event_type"]=="environment.observed" and e["payload"].get("kind") in ("sqlite_engine_check","traceatlas_ui_check")]
        depths = {e["execution_id"]:e["payload"]["depth"] for e in events if e["event_type"]=="depth.classified"}
        expected = {"D3","D4"} if options.ui_html else {"D3"}
        assert code == 0 and set(depths.values()) == expected
        options.evidence.mkdir(parents=True,exist_ok=True)
        (options.evidence / "reference-results.json").write_text(json.dumps({"recorded_utc":utcnow(),
              "checks":checks,"depths":depths},ensure_ascii=False,indent=2)+"\n")
        with zipfile.ZipFile(options.evidence/"reference-raw.zip","w",zipfile.ZIP_DEFLATED) as z:
            z.writestr("events.jsonl","".join(json.dumps(e,ensure_ascii=False)+"\n" for e in events))
            for obj in (state/"objects").iterdir():
                z.write(obj, "objects/"+obj.name)


if __name__ == "__main__":
    main()
