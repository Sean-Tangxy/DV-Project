"""Launch the target Python in its workspace and preserve the process outcome."""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import uuid

OUTPUT_LIMIT = 2 * 1024 * 1024


def _close_group(process):
    try:
        if os.name == "posix":
            os.killpg(process.pid, signal.SIGTERM)
        else:
            process.terminate()
        process.wait(timeout=2)
    except subprocess.TimeoutExpired:
        if os.name == "posix":
            os.killpg(process.pid, signal.SIGKILL)
        else:
            process.kill()
        process.wait()
    except ProcessLookupError:
        process.wait()


def _output(store, stream, console):
    total = stream.tell()
    stream.seek(0)
    kept = stream.read(OUTPUT_LIMIT)
    if kept:
        if getattr(console, "buffer", None):
            console.buffer.write(kept)
            console.buffer.flush()
        else:
            console.write(kept.decode("utf-8", "replace"))
    return {"blob_hash": store.blob(kept), "bytes": total, "retained_bytes": len(kept),
            "truncated": len(kept) < total, "retention": "prefix"}


def run_pytest(store, args, *, python=None, timeout=None, session_id=None,
               turn_id=None, tool_call_id=None):
    from .files import scan
    identity = {"run_id": "run_" + uuid.uuid4().hex, "session_id": session_id,
                "turn_id": turn_id, "tool_call_id": tool_call_id}
    interpreter = str(python or sys.executable)
    argv = [interpreter, "-m", "pytest", "-p", "traceatlas.pytest_plugin", *args]
    start = time.monotonic()
    store.emit("run.started", {"argv": argv, "cwd": str(store.project), "python": interpreter,
                               "selection_args": list(args), "launcher": "controlled"},
               source="pytest_runner", **identity)
    environment = os.environ.copy()
    environment.update(TRACEATLAS_PROJECT=str(store.project), TRACEATLAS_STATE=str(store.state),
                       TRACEATLAS_IDS=json.dumps(identity), TRACEATLAS_LAUNCH_PARENT_PID=str(os.getpid()))
    environment["PYTHONPATH"] = os.pathsep.join(
        p for p in [str(Path(__file__).resolve().parent.parent), environment.get("PYTHONPATH")] if p)
    end = {"status": "launch_failed", "exit_code": None}
    code = 127
    try:
        manifest = [s for s in scan(store) if s["path"].endswith(".py")]
        store.emit("run.sources", {"files": manifest, "version_status": "start_observation"},
                   source="pytest_runner", **identity)
        with tempfile.TemporaryDirectory(prefix="traceatlas-import-") as cache, \
             tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
            # Fresh cache causes standard loaders to read project source bytes.
            # Keep user-supplied interpreter flags and bytecode policy otherwise.
            environment["PYTHONPYCACHEPREFIX"] = cache
            process = subprocess.Popen(argv, cwd=store.project, env=environment,
                                       stdout=out, stderr=err, start_new_session=os.name == "posix")
            status = "exited"
            try:
                process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                status = "timed_out"
                _close_group(process)
            except KeyboardInterrupt:
                status = "cancelled"
                _close_group(process)
            code = process.returncode
            if code < 0 and status == "exited":
                status = "signalled"
            end = {"status": status, "exit_code": code, "pid": process.pid,
                   "signal": -code if code < 0 else None,
                   "stdout": _output(store, out, sys.stdout),
                   "stderr": _output(store, err, sys.stderr)}
    except OSError as exc:
        end["error"] = str(exc)
    finally:
        end["duration_seconds"] = time.monotonic() - start
        store.emit("run.ended", end, source="pytest_runner", **identity)
        records = store.events(run_id=identity["run_id"], event_type="pytest.session")
        if not any(e["event_type"] == "pytest.session" and e["payload"].get("stage") == "finish"
                   for e in records):
            store.emit("capture.gap", {"reason": "pytest plugin did not report session finish",
                                       "scope": "session and any open executions"}, source="pytest_runner",
                       provenance={"kind": "observed", "completeness": "partial", "evidence_ids": []}, **identity)
    return code if code >= 0 else 128 - code
