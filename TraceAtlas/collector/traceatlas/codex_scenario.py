"""Run A and F against a NEW, non-Git, empty directory using Codex App Server stdio."""
import argparse
import json
from pathlib import Path
import shlex
import sys
import time
import uuid

from .codex_client import controlled_write
from .codex_server import run_app_server
from .files import scan
from .pytest_runner import run_pytest
from .store import Store, uid


def step(plan_file,key):
    plan=json.loads(Path(plan_file).read_text(encoding="utf-8"))
    item=next(x for x in plan["steps"] if x["key"]==key)
    store=Store(plan["project"],plan["state"])
    receipt=store.state/(key+".json")
    end=time.monotonic()+10
    while not receipt.exists() and time.monotonic()<end:
        time.sleep(.05)
    if not receipt.exists():
        raise RuntimeError("No matching tool.started receipt for this command")
    ids=json.loads(receipt.read_bytes())
    if item["value"]=="pytest":
        rc=run_pytest(store,["-q","test_sample.py"],python=plan["python"],timeout=30,**ids)
    else:
        controlled_write(store,"sample.py",f"VALUE = '{item['value']}'\n".encode(),**ids)
        rc=0
    print("TRACEATLAS_RECEIPT",key)
    return rc


def scenario(directory,python,model="gpt-6.2-sol",timeout=160):
    directory=Path(directory).resolve()
    directory.mkdir(parents=True,exist_ok=True)
    if any(directory.iterdir()):
        raise ValueError("Scenario directory must be empty")
    project=directory/"project"
    project.mkdir()
    state=project/".traceatlas"
    store=Store(project,state)
    (project/"sample.py").write_text("VALUE = 'A'\n")
    (project/"test_sample.py").write_text("from sample import VALUE\n\ndef test_input():\n    assert VALUE in 'ABCD'\n")
    steps=[dict(value=v,key=uuid.uuid4().hex) for v in ["B","C","pytest","B","D","A","pytest"]]
    plan={"project":str(project),"state":str(state),"python":str(python),"steps":steps}
    plan_file=state/"plan.json"
    plan_file.write_text(json.dumps(plan), encoding="utf-8")
    root=Path(__file__).resolve().parent.parent
    (project/"step.py").write_text(f"import sys\nsys.path.insert(0, {str(root)!r})\nfrom traceatlas.codex_scenario import step\nsys.exit(step({str(plan_file)!r},sys.argv[1]))\n")
    scan(store)
    context={"file_id":next(x["payload"]["file_id"] for x in store.events() if x["event_type"]=="file.observed" and x["payload"]["path"]=="sample.py"),
             "path":"sample.py","evidence_ids":[next(x["event_id"] for x in store.events() if x["event_type"]=="file.observed" and x["payload"]["path"]=="sample.py")]}
    interaction=uid("interaction")
    commands=[f"python3 step.py {x['key']}" for x in steps]
    prompt=("Use the terminal for the seven commands below in EXACT order. Send ONE command per individual tool call. "
            "Each is a controlled local fixture action. Do not combine commands. Do not inspect unrelated files. "
            "Report the actual pytest outcome in English. The selected TraceAtlas context is "+json.dumps(context)+
            "\n"+"\n".join(commands))
    store.emit("interaction.submitted",{"interaction_id":interaction,"text":prompt,"context":context,"status":"submitted"},source="scenario_driver")
    def authorize_step(event):
        detail=event["payload"]
        command=detail["command"]
        thread=event["session_id"]
        turn=event["turn_id"]
        itemid=event["tool_call_id"]
        # Full single-command match. A concatenated or unrelated command cannot claim this receipt.
        words=shlex.split(command)
        if len(words)==3 and Path(words[0]).name in {"zsh","bash","sh"} and words[1] in {"-c","-lc"}:
            words=shlex.split(words[2])
        if len(words)==3 and words[:2]==["python3","step.py"] and words[2] in {v["key"] for v in steps}:
            receipt=state/(words[2]+".json")
            with receipt.open("x") as file:
                json.dump({"session_id":thread,"turn_id":turn,"tool_call_id":itemid},file)
    status,thread,turn,answer,diagnostics,wire=run_app_server(store,prompt,interaction,model=model,timeout=timeout,on_tool_start=authorize_step)
    rows=store.events()
    edits=[e for e in rows if e["event_type"]=="file.modified" and e["payload"]["path"]=="sample.py"]
    tests=[e for e in rows if e["event_type"]=="execution.ended"]
    tools={e["tool_call_id"] for e in rows if e["event_type"]=="tool.started"}
    summary={"session":thread,"turn":turn,"turn_status":status,"diagnostics":diagnostics,"interaction_id":interaction,
             "edits":[{k:e["payload"].get(k) for k in ("before_hash","blob_hash","before_version_id","after_version_id","before_quality")}|
                      {"sequence":e["sequence"],"tool_call_id":e["tool_call_id"]} for e in edits],
             "runs":[{"run_id":e["run_id"],"execution_id":e["execution_id"],"tool_call_id":e["tool_call_id"],"outcome":e["payload"]["outcome"]} for e in tests],
             "actual_values":[store.read_blob(e["payload"]["blob_hash"]).decode().strip() for e in edits],
             "confirmed":len(edits)==5 and len(tests)==2 and all(e["session_id"]==thread and e["turn_id"]==turn and e["tool_call_id"] in tools for e in edits+tests) and all(e["payload"]["outcome"]=="passed" for e in tests),
             "answer":(answer or {}).get("payload",{}).get("text")}
    (directory/"summary.json").write_text(json.dumps(summary,indent=2)+"\n")
    (directory/"protocol.jsonl").write_text("".join(json.dumps(x)+"\n" for x in wire))
    if summary["confirmed"]:
        summary["f"]=check_synthetic_claim(store,tests[0]["run_id"],context)
        (directory/"summary.json").write_text(json.dumps(summary,indent=2)+"\n")
    print(json.dumps(summary,indent=2))
    return 0 if summary["confirmed"] and status=="completed" else 1


def check_synthetic_claim(store,run_id,context):
    """A deliberately false, explicitly scoped fixture claim leaves real execution counts intact."""
    from .codex_client import extract_claims
    from .query import claim_link
    source={"kind":"synthetic","completeness":"complete","evidence_ids":[]}
    n_before=len(store.events(event_type="execution.ended"))
    msg=store.emit("message.completed",{"role":"assistant","message_id":uid("message"),
        "text":f"For run {run_id}: 171 passed.","scope_run_id":run_id},source="scenario_fixture",provenance=source)
    claim=extract_claims(store,msg)[0]
    linked=claim_link(store,claim["payload"]["claim_id"],run_id,basis="explicit_run_id",comparable=True)
    feedback=store.emit("manual.feedback",{"steps":"Fixture manual step: inspect shown sample value",
        "result":"Fixture observation: sample shows A","context":context,"actor":"simulated reviewer"},
        source="scenario_fixture",provenance=source)
    n_after=len(store.events(event_type="execution.ended"))
    return {"claim_id":claim["payload"]["claim_id"],"status":linked["payload"]["status"],
            "claimed":linked["payload"]["claimed_passed"],"observed":linked["payload"]["observed_passed"],
            "claim_provenance":claim["provenance"]["kind"],"link_provenance":linked["provenance"]["kind"],
            "feedback_event_id":feedback["event_id"],"feedback_provenance":"synthetic",
            "actual_executions_before":n_before,"actual_executions_after":n_after}


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory")
    parser.add_argument("--python",required=True)
    parser.add_argument("--model",default="gpt-6.2-sol")
    parser.add_argument("--timeout",type=float,default=160)
    args=parser.parse_args()
    sys.exit(scenario(args.directory,args.python,args.model,args.timeout))
