"""CLI for monitoring, evidence capture, review, and transfer."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from .files import controlled_move,scan
from .monitor import start,stop,worker
from .query import atlas,claim_link
from .service import check,details,portable,restore,serve,status
from .store import Store,encode


def parser():
    p=argparse.ArgumentParser(prog="traceatlas")
    p.add_argument("--project",default=".",help="authorized project root")
    p.add_argument("--state",help="state directory; default PROJECT/.traceatlas")
    sub=p.add_subparsers(dest="command",required=True)
    def command(name):
        s=sub.add_parser(name)
        s.add_argument("--project",default=argparse.SUPPRESS)
        s.add_argument("--state",default=argparse.SUPPRESS)
        return s
    command("start").add_argument("--interval",type=float,default=.25)
    for name in ("status","stop","scan","verify","rebuild"):
        command(name)
    s=command("_monitor")
    s.add_argument("token")
    s.add_argument("interval",type=float)
    s=command("pytest")
    s.add_argument("--python")
    s.add_argument("--timeout",type=float)
    s.add_argument("args",nargs=argparse.REMAINDER)
    for mode in ("codex","interact"):
        s=command(mode)
        s.add_argument("--prompt",required=True)
        s.add_argument("--model")
        s.add_argument("--timeout",type=float,default=180)
        if mode=="interact":
            s.add_argument("--context-file",type=Path,required=True)
    s=command("feedback")
    s.add_argument("--steps",required=True)
    s.add_argument("--result",required=True)
    s.add_argument("--context-file",type=Path)
    s=command("link")
    s.add_argument("claim_id")
    s.add_argument("run_id")
    s.add_argument("--comparable",action="store_true",help="confirm statement and run refer to the same version and test scope")
    s=command("move")
    s.add_argument("source")
    s.add_argument("dest")
    s=command("write")
    s.add_argument("path")
    s.add_argument("--text",required=True)
    s=command("serve")
    s.add_argument("--port",type=int,default=8765)
    s.add_argument("--enable-interactions",action="store_true")
    s.add_argument("--model")
    s=command("ui")
    s.add_argument("--frontend",type=Path,required=True)
    s.add_argument("--catalog",type=Path,default=Path.home()/".traceatlas"/"projects.json")
    s.add_argument("--codex-home",type=Path)
    s.add_argument("--connect",type=Path)
    s.add_argument("--port",type=int,default=8765)
    s.add_argument("--open",action="store_true",dest="open_browser")
    for name in ("atlas","export"):
        s=command(name)
        for flag in ("turn-id","session-id","run-id","claim-id","from-time","to-time","as-of"):
            s.add_argument("--"+flag)
        s.add_argument("--kind",choices=("observed","historical","synthetic"),default="observed")
        if name=="export":
            s.add_argument("--output",type=Path,required=True)
            s.add_argument("--with-details",action="store_true")
    s=command("events")
    s.add_argument("--after",type=int,default=0)
    s.add_argument("--limit",type=int,default=100)
    s.add_argument("--type",dest="event_type")
    s=command("detail")
    s.add_argument("family",choices=("files","runs","executions","versions","edits","claims","events"))
    s.add_argument("id")
    s=command("pack")
    s.add_argument("--output",type=Path,required=True)
    s=command("import")
    s.add_argument("bundle",type=Path)
    command("hook")
    return p


def main(arglist=None):
    a=parser().parse_args(arglist)
    if a.command=="hook":
        from .hooks import handle_hook_stdin

        proj = Path(a.project).resolve() if a.project != "." else None
        st = Path(a.state).resolve() if a.state else None
        return handle_hook_stdin(proj, st)
    if a.command=="ui":
        from .ui_server import serve_ui

        serve_ui(
            a.frontend,
            a.catalog,
            a.port,
            open_browser=a.open_browser,
            codex_home=a.codex_home,
            initial_project=a.connect,
        )
        return 0
    root=Path(a.project).resolve()
    state=Path(a.state) if a.state else root/".traceatlas"
    if a.command=="import":
        result=status(restore(root,state,a.bundle))
    else:
        store=Store(root,state)
        c=a.command
        if c=="_monitor":
            worker(store,a.token,a.interval)
            return 0
        if c=="pytest":
            from .pytest_runner import run_pytest
            return run_pytest(store,a.args[1:] if a.args[:1]==["--"] else a.args,python=a.python,timeout=a.timeout)
        if c in ("codex","interact","feedback","write"):
            from .codex_client import run_codex,submit_interaction,record_feedback,controlled_write
            context=json.loads(a.context_file.read_text(encoding="utf-8-sig")) if getattr(a,"context_file",None) else {}
            if c=="codex":
                return run_codex(store,a.prompt,timeout=a.timeout,model=a.model)
            if c=="interact":
                return submit_interaction(store,a.prompt,context,timeout=a.timeout,model=a.model)
            if c=="feedback":
                result=record_feedback(store,a.steps,a.result,context)
            if c=="write":
                result=controlled_write(store,a.path,a.text.encode())
        elif c=="link":
            result=claim_link(store,a.claim_id,a.run_id,comparable=a.comparable)
        elif c=="move":
            result=controlled_move(store,a.source,a.dest)
        elif c=="start":
            result=start(store,a.interval)
        elif c=="stop":
            result=stop(store)
        elif c=="status":
            result=status(store)
        elif c=="scan":
            result=scan(store)
        elif c=="verify":
            result=check(store)
            print(encode(result))
            return 0 if result["ok"] else 1
        elif c=="rebuild":
            store.rebuild()
            result=status(store)
        elif c=="serve":
            serve(store,a.port,enable_interactions=a.enable_interactions,model=a.model)
            return 0
        elif c=="pack":
            portable(store,a.output)
            result={"output":str(a.output.resolve())}
        elif c=="detail":
            result=details(store,[a.family,a.id])
        elif c=="events":
            result=store.events(after=a.after,limit=a.limit,**({"event_type":a.event_type} if a.event_type else {}))
        elif c in ("atlas","export"):
            scope={k:getattr(a,k) for k in ("turn_id","session_id","run_id","claim_id","from_time","to_time","kind","as_of")}
            result=atlas(store,**scope)
            if c=="export":
                html=a.output.suffix.lower()==".html"
                if a.with_details or html:
                    # Details archive is explicitly workspace-wide at the projection cursor.
                    events=[e for e in store.events() if e["sequence"]<=result["as_of_sequence"]]
                    versions={}
                    edits={}
                    for e in events:
                        p=e["payload"]
                        if e["event_type"] in ("file.modified","file.observed") and p.get("update_head"):
                            if p.get("version_id"):
                                from .files import decode,symbols
                                try:
                                    txt,encoding=decode(store.read_blob(p["blob_hash"]))
                                    versions[p["version_id"]]=dict(p,text=txt,encoding=encoding,
                                        symbols=symbols(p["path"],txt,p["version_id"]),source_event_id=e["event_id"])
                                except OSError as err:
                                    versions[p["version_id"]]=dict(p,object_error=str(err))
                            if p.get("edit_id"):
                                edit={"id":p["edit_id"],"events":[e]}
                                if p["diff"].get("diff_blob"):
                                    try:
                                        edit["diff"]=store.read_blob(p["diff"]["diff_blob"]).decode()
                                    except OSError as err:
                                        edit["object_error"]=str(err)
                                edits[p["edit_id"]]=edit
                    result=dict(atlas=result,events=events,versions=versions,edits=edits)
                with a.output.open("x",encoding="utf-8") as out:
                    if html:
                        template=Path(__file__).with_name("preview.html").read_text(encoding="utf-8")
                        # JSON inside a script element must not contain a literal HTML end tag.
                        embedded=json.dumps(result,ensure_ascii=False).replace("<",r"\u003c")
                        pos=template.index("<script>")
                        out.write(template[:pos]+'<script type="application/json" id="traceatlas-snapshot">'+embedded+'</script>\n'+template[pos:])
                    else:
                        json.dump(result,out,ensure_ascii=False)
                result={"output":str(a.output.resolve())}
    print(json.dumps(result,ensure_ascii=False,indent=2))
    return 0


if __name__=="__main__":
    try:
        sys.exit(main())
    except (ValueError,KeyError,OSError,RuntimeError) as err:
        print(f"traceatlas: {err}",file=sys.stderr)
        sys.exit(2)

