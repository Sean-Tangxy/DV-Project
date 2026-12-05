"""Validate the optional explicit UI submit endpoint in a clean, temporary project."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from urllib.request import Request,ProxyHandler,build_opener
from urllib.error import HTTPError

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from traceatlas.store import Store,utcnow
from traceatlas.files import scan
from traceatlas.service import portable


def verify(out,model):
    urlopen=build_opener(ProxyHandler({})).open
    out=Path(out)
    out.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="traceatlas-form-") as directory:
        root=Path(directory)/"project"
        root.mkdir()
        (root/"example.py").write_text("SAMPLE = 42\n")
        s=Store(root,Path(directory)/"state")
        [row]=scan(s)
        ctx=dict(project_id=s.project_id,file_id=row["file_id"],path=row["path"],
                 evidence_ids=[s.events(event_type="file.observed")[0]["event_id"]])
        command=[sys.executable,"-m","traceatlas","--project",str(root),"--state",str(s.state),
                 "serve","--port","0","--enable-interactions","--model",model]
        p=subprocess.Popen(command,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True)
        try:
            base=p.stdout.readline().strip().rstrip("/")
            if not base:
                raise RuntimeError("Loopback server failed to start")
            with urlopen(base,timeout=5) as r:
                token=re.search(r'<meta name="traceatlas-action-token" content="([^"]+)">',r.read().decode()).group(1)
            body=json.dumps(dict(prompt="Reply with the selected fixture filename only. No tools are needed.",context=ctx)).encode()
            def submit(origin):
                req=Request(base+"/v1/interactions",data=body,headers={"Content-Type":"application/json","Origin":origin,
                            "X-TraceAtlas-Token":token},method="POST")
                with urlopen(req,timeout=8) as res:
                    return res.status,json.load(res)
            try:
                submit("https://unrelated.invalid")
                raise AssertionError("Cross-origin action was accepted")
            except HTTPError as e:
                assert e.code==403
            http,ack=submit(base)
            assert http==202
            deadline=time.monotonic()+180
            while time.monotonic()<deadline:
                events=s.events()
                linked=[e for e in events if e["payload"].get("interaction_id")==ack["interaction_id"]]
                result=next((e for e in linked if e["event_type"]=="interaction.resolved"),None)
                if result:
                    break
                time.sleep(.2)
            else:
                raise TimeoutError("No resolution")
            answers=[e for e in linked if e["event_type"]=="message.completed" and e["payload"].get("role")=="assistant"]
            outcome=dict(date_utc=utcnow(),http_status=http,foreign_origin_status=403,interaction=ack["interaction_id"],
                         context=ctx,status=result["payload"]["status"],session_id=result["session_id"],turn_id=result["turn_id"],
                         answer=answers[-1]["payload"]["text"] if answers else None,
                         linked_event_ids=[e["event_id"] for e in linked])
            portable(s,out/"explicit-action.traceatlas.zip")
            (out/"explicit-action.json").write_text(json.dumps(outcome,indent=2,ensure_ascii=False))
            print(json.dumps({k:outcome[k] for k in ("http_status","status","answer")}))
            assert outcome["status"]=="completed" and "example.py" in outcome["answer"] and outcome["turn_id"]
        finally:
            p.terminate()
            p.wait(timeout=10)


if __name__=="__main__":
    ap=argparse.ArgumentParser()
    ap.add_argument("output")
    ap.add_argument("--model",required=True)
    opt=ap.parse_args()
    verify(opt.output,opt.model)

