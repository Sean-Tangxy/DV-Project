"""Launch an isolated stdio App Server thread, observe its public protocol and preserve IDs."""
import contextlib
import json
import os
from pathlib import Path
import queue
import subprocess
import tempfile
import threading
import time

from .codex_client import extract_claims,scrub


def run_app_server(store,prompt,interaction,*,model=None,timeout=180,executable="codex",
                   on_tool_start=None,persistent=False,session_id=None):
    if timeout<=0 or not prompt.strip():
        raise ValueError("A non-empty prompt and a positive timeout are required")
    errlog=tempfile.TemporaryFile()
    try:
        p=subprocess.Popen([executable,"app-server","--listen","stdio://"],cwd=store.project,stdin=subprocess.PIPE,
                       stdout=subprocess.PIPE,stderr=errlog,text=True,encoding="utf-8",start_new_session=os.name!="nt")
    except OSError:
        errlog.close()
        raise
    q=queue.Queue()
    def read():
        for line in p.stdout:
            q.put(line)
        q.put(None)
    threading.Thread(target=read,daemon=True).start()
    def send(method,params,request_id=None):
        obj={"method":method,"params":params}
        if request_id is not None:
            obj["id"]=request_id
        p.stdin.write(json.dumps(obj)+"\n")
        p.stdin.flush()
    wire=[]
    thread=turn=answer=None
    deadline=time.monotonic()+timeout
    done=False
    status="failed"
    diagnostics=[]
    def emit(kind,content,**other):
        return store.emit(kind,dict(content,interaction_id=interaction),timestamp=None,source="codex_app_server",
                          session_id=thread,turn_id=turn,**other)
    try:
        send("initialize",{"clientInfo":{"name":"traceatlas","version":"1"}},1)
        while not done:
            left=deadline-time.monotonic()
            if left<=0:
                raise TimeoutError("App Server scenario timeout")
            try:
                line=q.get(timeout=min(1,left))
            except queue.Empty:
                continue
            if line is None:
                raise RuntimeError("App Server disconnected")
            msg=json.loads(line)
            method=msg.get("method")
            params=msg.get("params",{})
            if not method:
                if "error" in msg:
                    raise RuntimeError(str(msg["error"].get("message","RPC failure")))
                response=msg.get("result",{})
                if msg.get("id")==1:
                    send("initialized",{})
                    workspace = {"cwd":str(store.project), "approvalPolicy":"never", "sandbox":"workspace-write"}
                    if session_id:
                        send("thread/resume", {"threadId":session_id, "excludeTurns":True, **workspace}, 2)
                    else:
                        send("thread/start", {"model":model,"ephemeral":not persistent, **workspace}, 2)
                elif msg.get("id")==2:
                    selected = response["thread"]
                    reported_cwd = selected.get("cwd") or response.get("cwd")
                    if reported_cwd and Path(reported_cwd).resolve() != store.project:
                        raise ValueError("Codex returned a different project directory.")
                    thread=selected["id"]
                    if session_id and thread != session_id:
                        raise ValueError("Codex returned a different conversation.")
                    emit("session.resumed" if session_id else "session.started",
                         {"client":"codex app-server","model":response.get("model"),
                          "cwd":str(store.project),"persistent":persistent})
                    send("turn/start",{"threadId":thread,"input":[{"type":"text","text":prompt,"text_elements":[]}],"effort":"low"},3)
                elif msg.get("id")==3:
                    turn=response["turn"]["id"]
                    emit("turn.started",{"protocol":"turn/start response"})
                    if interaction:
                        emit("interaction.accepted",{"status":"accepted"})
                continue
            if msg.get("id") is not None:
                # No approval/grant workflow is part of this fixture.
                p.stdin.write(json.dumps({"id":msg["id"],"error":{"code":-32601,"message":"Unsupported fixture request"}})+"\n")
                p.stdin.flush()
                continue
            if params.get("threadId") not in (None,thread) or (turn and params.get("turnId") not in (None,turn)):
                continue
            if not turn and params.get("turnId"):
                turn=params["turnId"]
            if method in ("item/started","item/completed"):
                item=params.get("item",{})
                cat=item.get("type")
                itemid=item.get("id")
                wire.append({"method":method,"threadId":params.get("threadId"),"turnId":params.get("turnId"),
                             "item_id":itemid,"item_type":cat})
                if cat=="commandExecution":
                    detail={k:item.get(k) for k in ("command","status","exitCode","aggregatedOutput")}
                    detail["source_item_id"]=itemid
                    for field in ("command","aggregatedOutput"):
                        if isinstance(detail[field],str):
                            detail[field]=scrub(detail[field])[:65536]
                            detail[field+"_truncated"]=len(item[field])>65536
                    event=emit("tool.started" if method=="item/started" else "tool.ended", detail,tool_call_id=itemid)
                    if method=="item/started" and on_tool_start:
                        on_tool_start(event)
                elif cat=="fileChange":
                    event_type="tool.started" if method=="item/started" else "tool.ended"
                    emit(event_type,{"source_item_id":itemid,"tool_type":cat,"status":item.get("status"),"paths":[x.get("path") for x in item.get("changes",[]) if isinstance(x,dict)]},tool_call_id=itemid)
                elif cat=="userMessage" and method=="item/completed":
                    text="\n".join(x["text"] for x in item.get("content",[]) if x.get("type")=="text")
                    emit("message.received",{"role":"user","message_id":itemid,"text":scrub(text)})
                elif cat=="agentMessage" and method=="item/completed":
                    answer=emit("message.completed",{"role":"assistant","message_id":itemid,"text":scrub(item.get("text","")),"phase":item.get("phase")})
                    extract_claims(store,answer)
            elif method=="item/agentMessage/delta":
                emit("message.delta",{"role":"assistant","message_id":params.get("itemId"),"text":scrub(params.get("delta",""))})
            elif method=="item/commandExecution/outputDelta":
                output=params.get("delta","")
                emit("tool.output",{"source_item_id":params.get("itemId"),"text":scrub(output)[:65536],
                    "truncated":len(output)>65536},tool_call_id=params.get("itemId"))
            elif method=="turn/completed":
                status=params["turn"].get("status")
                emit("turn.ended",{"status":status,"error":params["turn"].get("error")})
                done=True
            elif method=="error":
                diagnostics.append(str(params.get("error",{}).get("message","error"))[:512])
    except Exception as err:
        diagnostics.append(type(err).__name__+": "+str(err))
        emit("capture.gap",{"reason":"scenario_interrupted","scope":"app_server","details":diagnostics[-1]})
    finally:
        with contextlib.suppress(ProcessLookupError):
            p.terminate()
        try: p.wait(timeout=3)
        except subprocess.TimeoutExpired: p.kill(); p.wait()
        p.stdout.close()
        p.stdin.close()
        errlog.seek(0,2)
        size=errlog.tell()
        errlog.seek(0)
        err=scrub(errlog.read(65536).decode("utf-8","replace"))
        errlog.close()
        emit("codex.process_ended",{"transport":"app_server_stdio","exit_code":p.returncode,
             "stderr":err,"received_bytes":size,"truncated":size>65536})
    if interaction:
        emit("interaction.resolved",{"status":"completed" if status=="completed" and answer else "failed","answer_event_id":(answer or {}).get("event_id")})
    if thread:
        emit("session.detached" if persistent else "session.ended",{"reason":"provider_process_closed"})
    return status,thread,turn,answer,diagnostics,wire
