"""Capture one explicitly launched Codex process and its public event stream."""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import queue
import re
import signal
import stat
import subprocess
import threading
import time
from pathlib import Path

from .store import uid


MAX_LINE = 1 << 20
MAX_STDERR = 65536
CLAIM = re.compile(
    r"\b([0-9]+)\s+(?:tests?|cases?|items?|specs?)?\s*passed\b"
    r"|(?:通过(?:了)?|共通过)\s*([0-9]+)\s*(?:个|项|条)?\s*(?:自动化)?(?:测试|用例|检查)"
    r"|([0-9]+)\s*(?:个|项|条)\s*(?:自动化)?(?:测试|用例|检查)\s*(?:均已|全部|都|均)?通过",
    re.I,
)
SECRET = re.compile(r"(?i)(Bearer\s+)[^\s]+|\bsk-(?:proj-)?[a-zA-Z0-9_-]{12,}|\b([\w-]*(?:api[_-]?key|access[_-]?token|password|secret))([=:]\s*)[^\s,]+")
CONTEXT_KEYS = {"project_id","island_id","file_id","version_id","symbol_id","execution_id","run_id","time_range","evidence_ids","path"}


def scrub(text):
    def hide(m):
        if m.group(1):
            return m.group(1) + "[REDACTED]"
        if m.group(2):
            return m.group(2) + m.group(3) + "[REDACTED]"
        return "[REDACTED]"
    return SECRET.sub(hide, text)


def checked_context(context):
    if not isinstance(context, dict) or set(context)-CONTEXT_KEYS:
        raise ValueError(f"Context keys must come from {sorted(CONTEXT_KEYS)}")
    result = json.dumps(context, ensure_ascii=False, allow_nan=False)
    if len(result.encode()) > 16384:
        raise ValueError("Selection context exceeds 16 KiB")
    return json.loads(result)


def extract_claims(store, message):
    payload = message["payload"]
    if payload.get("role") != "assistant":
        return []
    output = []
    for match in CLAIM.finditer(payload["text"]):
        count = int(next(value for value in match.groups() if value is not None))
        digest = hashlib.sha256(f"{message['event_id']}/{match.start()}/{match.end()}".encode()).hexdigest()
        claim = dict(claim_id="claim_"+digest[:32], message_id=payload["message_id"],
                     text=match.group(0), span=list(match.span()), claimed_passed=count,
                     status="unverified", rule_version="passed-count/1")
        origin = message["provenance"]["kind"]
        kind = "derived" if origin=="observed" else origin
        provenance = {"kind":kind,"completeness":"partial","evidence_ids":[message["event_id"]]}
        # Extraction is performed on first observation, with the source ID retained for replay.
        output.append(store.emit("claim.extracted",claim,source="claim_extractor",
                                 timestamp=message.get("timestamp"),
                                 provenance=provenance,session_id=message.get("session_id"),
                                 turn_id=message.get("turn_id")))
    return output


def record_feedback(store, steps, result, context):
    if not steps.strip() or not result.strip():
        raise ValueError("Both manual steps and observed result are required")
    return store.emit("manual.feedback", {"feedback_id":uid("feedback"),"steps":scrub(steps),
                      "result":scrub(result),"context":checked_context(context)}, source="manual_entry")


def submit_interaction(store, prompt, context, *, interaction_id=None, timeout=180, executable="codex",
                       model=None, persistent=False, session_id=None):
    context = checked_context(context)
    if not prompt.strip() or timeout<=0:
        raise ValueError("A non-empty prompt and a positive timeout are required")
    iid = interaction_id or uid("interaction")
    if not isinstance(iid,str) or len(iid)>256:
        raise ValueError("Invalid interaction_id")
    submit_id = "interaction_submission_" + hashlib.sha256(iid.encode()).hexdigest()
    with store.connection() as connection:
        if connection.execute("SELECT 1 FROM events WHERE event_id=?",(submit_id,)).fetchone():
            raise ValueError("Interaction was already submitted")
    # The event ID's unique constraint also rejects concurrent attempts before client launch.
    store.emit("interaction.submitted",{"interaction_id":iid,"text":scrub(prompt),
               "context":context,"status":"submitted"}, source="interaction_cli",event_id=submit_id)
    request = prompt + "\n\nSelected TraceAtlas context (JSON):\n" + json.dumps(context,ensure_ascii=False)
    from .codex_server import run_app_server
    try:
        status, _, _, answer, _, _ = run_app_server(
            store, request, iid, timeout=timeout, executable=executable, model=model,
            persistent=persistent, session_id=session_id)
    except OSError as error:
        store.emit("interaction.resolved",{"interaction_id":iid,"status":"failed","error":str(error)},
                   source="interaction_cli")
        return 127
    if answer:
        print(answer["payload"]["text"])
    return 0 if status=="completed" and answer else 1


class Capture:
    def __init__(self, store, prompt, interaction_id):
        self.store = store
        self.request = uid("request")
        self.iid = interaction_id
        self.session = self.turn = None
        self.turn_ended = False
        self.turn_status = None
        self.response = None
        self.prompt = self.send("message.received", {"message_id":uid("message"),"role":"user",
                                "text":scrub(prompt),"delivery":"submitted_to_wrapper"})

    def send(self, kind, payload, **ids):
        values = {"request_id":self.request}
        if self.iid:
            values["interaction_id"] = self.iid
        values.update(payload)
        return self.store.emit(kind,values,source="codex_exec",timestamp=None,
                               session_id=self.session,turn_id=self.turn,**ids)

    def consume(self, obj):
        kind = obj.get("type")
        if kind=="thread.started":
            self.session = obj.get("thread_id")
            self.send("session.started", {"protocol_type":kind,"client":"codex exec --json"})
        elif kind=="turn.started":
            self.turn = obj.get("turn_id")
            self.send("turn.started",{"protocol_type":kind,"prompt_event_id":self.prompt["event_id"],
                                     "turn_id_source":"protocol" if self.turn else "not_provided"})
            if self.iid:
                self.send("interaction.accepted",{"status":"accepted"})
        elif kind in ("turn.completed","turn.failed"):
            self.turn_ended = True
            self.turn_status = "completed" if kind=="turn.completed" else "failed"
            error = obj.get("error") or {}
            self.send("turn.ended",{"protocol_type":kind,"status":self.turn_status,
                      "error":scrub(str(error.get("message", "")))[:8192] or None})
        elif kind in ("item.started","item.updated","item.completed"):
            item = obj.get("item") or {}
            category = item.get("type")
            original = item.get("id")
            if category=="agent_message" and kind=="item.completed":
                # Keep the original item ID separate, since it can restart at item_0 in other sessions.
                self.response = self.send("message.completed",{"role":"assistant","message_id":uid("message"),
                                          "source_item_id":original,"text":scrub(str(item.get("text","")))})
                extract_claims(self.store,self.response)
            elif category in ("command_execution","file_change","mcp_tool_call","collab_tool_call"):
                key = self.request + "/" + str(original) if original is not None else None
                payload = {"source_item_id":original,"protocol_type":kind,"tool_type":category}
                for name in ("command","aggregated_output","exit_code","status","tool","server","changes"):
                    if name in item:
                        value = item[name]
                        payload[name] = scrub(value) if isinstance(value,str) else value
                event = {"item.started":"tool.started","item.updated":"tool.updated","item.completed":"tool.ended"}[kind]
                self.send(event,payload,tool_call_id=key)
            else:
                self.send("codex.item_meta",{"protocol_type":kind,"source_item_id":original,
                          "item_type":category,"content_omitted":"public-message/tool allowlist"})
        elif kind=="error":
            self.send("codex.error",{"message":scrub(str(obj.get("message","")))[:8192]})
        else:
            self.send("codex.stream_meta",{"protocol_type":kind,"keys":sorted(obj)})

    def finish(self, code, status, stderr, count):
        if not self.turn_ended:
            self.send("capture.gap",{"reason":"no_turn_end_observed","scope":"codex_stream","process_status":status})
        info = {"exit_code":code,"process_status":status,"received_bytes":count,
                "retained_bytes":len(stderr),"truncated":count>len(stderr),"redaction":"common-credentials/1",
                "stderr":scrub(stderr.decode("utf-8","replace"))}
        self.send("codex.process_ended",info)
        if self.session:
            self.send("session.ended",{"scope":"ephemeral_cli_process","exit_code":code,"process_status":status})
        if self.iid:
            succeeded = code==0 and self.turn_status=="completed" and self.response is not None
            self.send("interaction.resolved",{"status":"completed" if succeeded else "failed",
                      "answer_event_id":self.response["event_id"] if self.response else None,
                      "exit_code":code,"process_status":status})


def _drain_stdout(pipe, records):
    try:
        while True:
            line = pipe.readline(MAX_LINE+1)
            if not line:
                break
            if len(line)>MAX_LINE:
                size = len(line)
                while not line.endswith(b"\n"):
                    line = pipe.readline(MAX_LINE)
                    if not line:
                        break
                    size += len(line)
                records.put(("gap",size))
            else:
                records.put(("line",line))
    finally:
        records.put(("eof",None))


def run_codex(store, prompt, *, interaction_id=None, timeout=180, executable="codex", model=None):
    if not isinstance(prompt,str) or not prompt.strip() or timeout<=0:
        raise ValueError("A non-empty prompt and a positive timeout are required")
    capture = Capture(store,prompt,interaction_id)
    command = [executable,"exec","--ignore-user-config","--ephemeral","--skip-git-repo-check",
               "--sandbox","workspace-write","--cd",str(store.project),"--json"]
    if model:
        command.extend(["--model",model])
    command.append("-")
    capture.send("codex.process_started",{"argv":command,"cwd":str(store.project),"model_requested":model})
    try:
        p = subprocess.Popen(command, cwd=store.project, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE,start_new_session=os.name!="nt")
    except OSError as exc:
        capture.finish(127,"spawn_failed",str(exc).encode(),len(str(exc).encode()))
        return 127
    records = queue.Queue(maxsize=128)
    stderr = bytearray()
    count = [0]
    def read_stderr():
        for chunk in iter(lambda:p.stderr.read(8192),b""):
            count[0] += len(chunk)
            stderr.extend(chunk[:max(0,MAX_STDERR-len(stderr))])
    def send_prompt():
        try:
            p.stdin.write(prompt.encode())
            p.stdin.flush()
        except (BrokenPipeError,ValueError):
            pass
        finally:
            with contextlib.suppress(OSError):
                p.stdin.close()
    readers = [threading.Thread(target=_drain_stdout,args=(p.stdout,records),daemon=True),
               threading.Thread(target=read_stderr,daemon=True),
               threading.Thread(target=send_prompt,daemon=True)]
    for reader in readers:
        reader.start()
    end = time.monotonic()+timeout
    deadline_code = None
    process_status = "exited"
    try:
        while True:
            left = end-time.monotonic()
            if left<=0:
                raise subprocess.TimeoutExpired(command,timeout)
            try:
                item,data = records.get(timeout=min(left,0.2))
            except queue.Empty:
                continue
            if item=="eof":
                break
            if item=="gap":
                capture.send("capture.gap",{"reason":"jsonl_line_oversize","bytes":data})
                continue
            try:
                obj=json.loads(data)
                if not isinstance(obj,dict):
                    raise ValueError("Expected JSON object")
            except (ValueError,UnicodeError):
                capture.send("capture.gap",{"reason":"invalid_jsonl","bytes":len(data)})
                continue
            capture.consume(obj)
        p.wait(timeout=max(.01,end-time.monotonic()))
    except subprocess.TimeoutExpired:
        deadline_code,process_status = 124,"timeout"
    except KeyboardInterrupt:
        deadline_code,process_status = 130,"interrupted"
    finally:
        if p.poll() is None:
            with contextlib.suppress(ProcessLookupError):
                if os.name=="nt":
                    p.kill()
                else:
                    os.killpg(p.pid,signal.SIGKILL)
            p.wait()
        readers[1].join(timeout=2)
        p.stdout.close()
        p.stderr.close()
    result = deadline_code if deadline_code is not None else p.returncode
    capture.finish(result,process_status,bytes(stderr),count[0])
    return result


def controlled_write(store, relative_path, data, *, session_id=None, turn_id=None, tool_call_id=None):
    """Atomic regular-file replacement in the capture scope, with durable pre/post observations."""
    import tempfile
    from .files import head, safe_target, settings, stable_read, transition, writer_lock
    from .store import sync_dir
    if not isinstance(data,bytes) or len(data)>int(settings(store).get("max_bytes",4*1024*1024)):
        raise ValueError("Replacement must be bytes within the capture limit")
    path = Path(relative_path).as_posix()
    dst = safe_target(store,path)
    ids = dict(session_id=session_id,turn_id=turn_id,tool_call_id=tool_call_id)
    def read():
        try:
            return stable_read(store,path)
        except FileNotFoundError:
            return None
    with writer_lock(store):
        old = read()
        before = transition(store,path,old,head(store,path),"last_observed","controlled_precheck",{},
                            baseline=True)
        prep = store.emit("write.prepared",dict(path=path,before_exists=old is not None,
                          before_version_id=(before or {}).get("version_id"),before_hash=(before or {}).get("blob_hash")),
                          source="controlled_writer",**ids)
        temp = None
        try:
            with tempfile.NamedTemporaryFile(dir=dst.parent,prefix=".traceatlas-pending-",delete=False) as handle:
                temp = Path(handle.name)
                if old is not None:
                    mode=stat.S_IMODE(dst.stat(follow_symlinks=False).st_mode)
                    if hasattr(os,"fchmod"):
                        os.fchmod(handle.fileno(),mode)
                    else:
                        os.chmod(temp,mode)
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            if read()!=old:
                raise OSError("target changed after durable prewrite")
            os.replace(temp,dst)
            temp = None
            sync_dir(dst.parent)
            actual = read()
            if actual!=data:
                raise OSError("target changed before postwrite verification")
            record = transition(store,path,actual,before,"captured_prewrite","controlled_writer",ids)
            return store.emit("write.finished",dict(path=path,status="applied" if old!=data else "unchanged",
                              version_id=(record or {}).get("version_id"),preparation_id=prep["event_id"]),
                              source="controlled_writer",**ids)
        except (ValueError,OSError) as error:
            store.emit("capture.gap",dict(reason=str(error),path=path,preparation_id=prep["event_id"]),
                       source="controlled_writer",**ids)
            raise
        finally:
            if temp:
                temp.unlink(missing_ok=True)
