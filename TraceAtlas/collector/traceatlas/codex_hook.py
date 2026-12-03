"""Produce a project hook definition, or observe one hook invocation on stdin."""
import argparse
import json
from pathlib import Path
import re
import shlex
import sys

from .codex_client import extract_claims, scrub
from .files import safe_target, snapshot
from .store import Store, uid

EVENTS={"SessionStart":"session.started","SessionEnd":"session.ended","UserPromptSubmit":"message.received",
        "PreToolUse":"tool.started","PostToolUse":"tool.ended","Stop":"turn.ended","Interrupt":"turn.interrupted",
        "SubagentStart":"agent.started","SubagentStop":"agent.ended"}
CAP=1<<20


def config(project,state):
    command=shlex.join([sys.executable,"-m","traceatlas.codex_hook","receive",
                        "--project",str(Path(project).resolve()),"--state",str(Path(state).resolve())])
    return {"hooks":{event:[{"hooks":[{"type":"command","command":command,"timeout":3}]}] for event in EVENTS}}


def capture_hook(store, record):
    cwd=Path(record["cwd"]).resolve()
    if cwd!=store.project and not cwd.is_relative_to(store.project):
        return
    event=record.get("hook_event_name")
    if event not in EVENTS:
        return
    ids={"session_id":record.get("session_id"),"turn_id":record.get("turn_id"),"tool_call_id":record.get("tool_use_id")}
    p={"hook_event_name":event,"cwd":str(cwd),"tool_name":record.get("tool_name"),
       "agent_id":record.get("agent_id"),"agent_type":record.get("agent_type"),"source_keys":sorted(record)}
    if event=="UserPromptSubmit":
        p.update(role="user",text=scrub(str(record.get("prompt",""))),message_id=uid("message"))
    tool_input=record.get("tool_input") or {}
    if event in ("PreToolUse","PostToolUse") and p["tool_name"] in ("Bash","apply_patch") and isinstance(tool_input,dict):
        command=scrub(str(tool_input.get("command",tool_input.get("cmd",tool_input.get("input",tool_input.get("patch",""))))))
        p.update(command=command[:65536],command_truncated=len(command)>65536)
        if event=="PostToolUse":
            output=scrub(json.dumps(record.get("tool_response"),ensure_ascii=False))
            p.update(tool_response=output[:65536],response_truncated=len(output)>65536)
    ev=store.emit(EVENTS[event],p,source="codex_hook",timestamp=None,**ids)
    if event in ("Stop","SubagentStop") and isinstance(record.get("last_assistant_message"),str):
        text=scrub(record["last_assistant_message"])
        msg=store.emit("message.completed",{"role":"assistant","text":text,"message_id":uid("message"),
                       "source_event_id":ev["event_id"]},source="codex_hook",timestamp=None,**ids)
        extract_claims(store,msg)
    if event in ("PreToolUse","PostToolUse") and p["tool_name"]=="apply_patch":
        # Only explicit patch header paths. A shell command cannot establish its write targets.
        for path in dict.fromkeys(re.findall(r"^\*\*\* (?:Add File|Update File|Delete File|Move to): (.+?)\r?$",
                                              p.get("command",""),re.MULTILINE)):
            absolute=cwd/path
            try:
                rel=absolute.relative_to(store.project).as_posix()
                safe_target(store,rel)
            except ValueError:
                continue
            snap=snapshot(store,rel,source="native_hook_observer")
            store.emit("hook.path_observed",{"path":rel,"position":event,"version_id":(snap or {}).get("version_id"),
                       "hook_event_id":ev["event_id"]},source="codex_hook",timestamp=None,**ids)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=["config","receive"])
    parser.add_argument("--project",required=True)
    parser.add_argument("--state",required=True)
    args=parser.parse_args()
    if args.action=="config":
        print(json.dumps(config(args.project,args.state),indent=2))
        return
    try:
        store=Store(args.project,args.state)
        data=sys.stdin.buffer.read(CAP+1)
        if len(data)>CAP:
            store.emit("capture.gap",{"reason":"hook_input_oversize","limit":CAP},source="codex_hook")
        else:
            capture_hook(store,json.loads(data))
    except (KeyError,OSError,ValueError) as err:
        # A collector failure must not change the originating tool's acceptance or output.
        print("TraceAtlas hook observation failed: "+type(err).__name__,file=sys.stderr)
    print("{}")


if __name__=="__main__":
    main()
