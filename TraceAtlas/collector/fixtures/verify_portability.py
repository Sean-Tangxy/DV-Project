"""Exercise the installed CLI against a disposable project and save the results."""

import argparse
import json
import locale
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time


def wait_for_change(ta, path):
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        changes = ta("events", "--type", "file.modified")
        if any(event["payload"]["path"] == path for event in changes):
            return
        time.sleep(0.2)
    raise AssertionError(f"Monitor did not observe {path}")


def run(scratch, output):
    fixture = Path(__file__).with_name("pytest_project")
    project = scratch / "样例 project"
    state = scratch / "证据 state"
    shutil.copytree(fixture, project)
    env = dict(os.environ, PYTHONUTF8="0", PYTHONIOENCODING="utf-8",
               PYTEST_DISABLE_PLUGIN_AUTOLOAD="1")
    for key in ("PYTEST_ADDOPTS", "PYTEST_PLUGINS"):
        env.pop(key, None)

    def ta(command, *args, expected=0, json_output=True):
        result = subprocess.run(
            [sys.executable, "-m", "traceatlas", command, "--project", str(project),
             "--state", str(state), *args],
            cwd=project, env=env, capture_output=True, encoding="utf-8", timeout=45,
        )
        accepted = (expected,) if isinstance(expected, int) else expected
        if result.returncode not in accepted:
            raise AssertionError(f"{command}: exit {result.returncode}\n{result.stdout}\n{result.stderr}")
        return json.loads(result.stdout) if json_output else result

    # Write an actual BOM and CRLF to test byte-for-byte version preservation.
    unicode_path = "说明.py"
    before = b"\xef\xbb\xbfVALUE = 1\r\n"
    after = b"\xef\xbb\xbfVALUE = 2\r\n"
    (project / unicode_path).write_bytes(before)
    started = ta("start")
    try:
        assert started["status"] == "running" and ta("status")["monitor"]["active"]
        staging = project / "pending.tmp"
        staging.write_bytes(after)
        os.replace(staging, project / unicode_path)
        wait_for_change(ta, unicode_path)
        ta("write", unicode_path, "--text", after.decode("utf-8").replace("2", "3"))
    finally:
        stopped = ta("stop")
    assert stopped["status"] == "stopped" and not ta("status")["monitor"]["active"]

    edits = [e["payload"] for e in ta("events", "--type", "file.modified")
             if e["payload"]["path"] == unicode_path]
    assert len(edits) == 2
    assert edits[0]["after_version_id"] == edits[1]["before_version_id"]
    assert [e["before_quality"] for e in edits] == ["last_observed", "captured_prewrite"]
    for event, expected_bytes in ((edits[0], after), (edits[1], after.replace(b"2", b"3"))):
        assert (state / "objects" / event["blob_hash"]).read_bytes() == expected_bytes

    selection = ("test_cases.py::test_choose[negative]", "test_cases.py::test_injected",
                 "test_cases.py::test_unknown")
    for _ in range(2):
        ta("pytest", "--", "-q", *selection, json_output=False)

    atlas = ta("atlas")
    assert len(atlas["runs"]) == 2 and len(atlas["executions"]) == 6
    assert atlas["stats"]["depths"] == {"D1": 2, "D2": 2, "unknown": 2}
    assert len({event["execution_id"] for event in atlas["executions"]}) == 6
    assert {len(run["executions"]) for run in atlas["runs"]} == {3}
    covered = [r for r in atlas["relations"]
               if r["target_path"] == "engine.py" and r["phase"] == "call"]
    assert {r["execution_id"] for r in covered} == {e["execution_id"] for e in atlas["executions"]}, covered
    assert all(r["verified"] and r["lines"] for r in covered), covered
    assert len({r["version_id"] for r in covered}) == 1

    (project / "test_slow.py").write_text(
        "import time\n\ndef test_slow():\n    time.sleep(25)\n", encoding="utf-8",
    )
    ta("pytest", "--timeout", "8", "--", "-q", "test_slow.py", expected=(1, 128, 143),
       json_output=False)
    timed_out = [e for e in ta("events", "--type", "run.ended")
                 if e["payload"]["status"] == "timed_out"]
    assert len(timed_out) == 1
    interrupted = [e for e in ta("atlas")["executions"] if e["run_id"] == timed_out[0]["run_id"]]
    assert len(interrupted) == 1 and interrupted[0]["outcome"] in {"interrupted", "unknown"}

    review = output / "review.html"
    ta("export", "--output", str(review))
    html = review.read_text(encoding="utf-8")
    snapshot = re.search(r'<script type="application/json" id="traceatlas-snapshot">(.*?)</script>',
                         html, re.DOTALL)
    assert snapshot and json.loads(snapshot[1])["atlas"]["stats"]["outcomes"]["passed"] == 6
    assert unicode_path in html and "\ufffd" not in html
    verified = ta("verify")
    assert verified["ok"] and verified["referenced"] >= 3
    return {
        "platform": platform.platform(),
        "python": sys.version.split()[0],
        "locale_encoding": locale.getencoding() if hasattr(locale, "getencoding") else locale.getpreferredencoding(),
        "files": {"backend": started["backend"], "edits": len(edits), "path": unicode_path},
        "tests": {"runs": len(atlas["runs"]), "stats": atlas["stats"], "verified_engine_links": len(covered)},
        "timeout": {"phase": timed_out[0]["payload"]["status"], "outcome": interrupted[0]["outcome"]},
        "export": review.name,
        "store": verified,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="new evidence directory")
    options = parser.parse_args()
    output = options.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(prefix="traceatlas-portability-") as temporary:
        report = run(Path(temporary), output)
    content = json.dumps(report, ensure_ascii=False, indent=2)
    (output / "results.json").write_text(content + "\n", encoding="utf-8")
    print(content)
