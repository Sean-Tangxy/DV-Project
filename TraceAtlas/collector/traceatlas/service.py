"""Loopback-only read API and consistent snapshot/portable evidence exports."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import threading
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs,unquote,urlsplit
import zipfile

from .files import decode,symbols
from .monitor import alive,read_info
from .query import atlas
from .store import Store,encode,publish,uid


def status(store,*,compact=False):
    with store.connection() as db:
        counts=dict(db.execute("SELECT event_type,count(*) FROM events GROUP BY event_type"))
        cursor=db.execute("SELECT coalesce(max(sequence),0) FROM events").fetchone()[0]
        progress=dict(db.execute("SELECT name,sequence FROM projection_checkpoints"))
        producers=[] if compact else [dict(row) for row in db.execute("SELECT json_extract(raw,'$.source') AS source,max(ingested_at) AS last_commit,count(*) AS events FROM events GROUP BY source")]
        pending=db.execute("SELECT count(*) FROM pending_file_events").fetchone()[0]
        conflicts=db.execute("SELECT count(*) FROM conflicts").fetchone()[0]
    info=read_info(store)
    info=dict(info,active=alive(store))
    info.pop("token",None)
    return dict(workspace_id=store.workspace_id,project_id=store.project_id,project=str(store.project),monitor=info,
                as_of_sequence=cursor,projection=progress,counts=counts,producers=producers,gaps=counts.get("capture.gap",0),
                pending_file_links=pending,conflicts=conflicts,queued=sum(1 for _ in (store.state/"queue").glob("*.json")),
                rejected=sum(1 for _ in (store.state/"rejected").glob("*.json")))


def check(store):
    records=store.events()
    wanted=set()
    def visit(obj):
        if isinstance(obj,dict):
            for k,v in obj.items():
                if k in {"blob_hash","before_hash","diff_blob","blob","stdout_blob","stderr_blob"} and isinstance(v,str) and len(v)==64:
                    wanted.add(v)
                else:
                    visit(v)
        elif isinstance(obj,list):
            for item in obj:
                visit(item)
    for e in records:
        visit(e["payload"])
    present={p.name for p in (store.state/"objects").iterdir() if not p.name.startswith(".")}
    problems=[]
    for digest in wanted|present:
        try:
            store.read_blob(digest)
        except (ValueError,OSError) as err:
            problems.append({"hash":digest,"error":str(err)})
    with store.connection() as db:
        integrity=db.execute("PRAGMA integrity_check").fetchone()[0]
    return dict(ok=not problems and integrity=="ok",sqlite=integrity,referenced=len(wanted),objects=len(present),
                unreferenced=sorted(present-wanted),problems=problems)


def details(store,parts):
    family,ident=parts[:2]
    events=store.events()
    def subset(fn):
        rows=[e for e in events if fn(e)]
        if not rows:
            raise KeyError(ident)
        return {"id":ident,"events":rows}
    if family=="versions":
        e=next((e for e in events if e["event_type"] in ("file.modified","file.observed") and e["payload"].get("version_id")==ident),None)
        if not e:
            raise KeyError(ident)
        p=e["payload"]
        try:
            data=store.read_blob(p["blob_hash"])
        except OSError as exc:
            return dict(p,source_event_id=e["event_id"],object_error=str(exc))
        content,enc=decode(data)
        return dict(p,source_event_id=e["event_id"],text=content,encoding=enc,symbols=symbols(p["path"],content,ident))
    if family=="edits":
        rows=subset(lambda e:e["event_type"]=="file.modified" and e["payload"].get("edit_id")==ident)
        p=rows["events"][0]["payload"]
        if p["diff"].get("diff_blob"):
            try:
                rows["diff"]=store.read_blob(p["diff"]["diff_blob"]).decode()
            except OSError as exc:
                rows["object_error"]=str(exc)
        return rows
    if family=="files":
        return subset(lambda e:e["event_type"] in ("file.modified","file.observed") and e["payload"].get("file_id")==ident)
    if family=="claims":
        return subset(lambda e:e["event_type"] in ("claim.extracted","claim.linked") and e["payload"].get("claim_id")==ident)
    if family=="runs":
        return subset(lambda e:e.get("run_id")==ident)
    if family=="executions":
        return subset(lambda e:e.get("execution_id")==ident)
    if family=="events":
        return subset(lambda e:e["event_id"]==ident)
    raise KeyError(family)


def portable(store,target):
    target=Path(target)
    if target.exists():
        raise FileExistsError(str(target))
    rows=store.events()
    stage=target.with_name(uid("transfer")+".tmp")
    try:
        with zipfile.ZipFile(stage,"x",zipfile.ZIP_DEFLATED) as out:
            out.writestr("manifest.json",encode(dict(schema_version=1,project_id=store.project_id,workspace_id=store.workspace_id,
                         project=store.project.name,as_of_sequence=rows[-1]["sequence"] if rows else 0)))
            out.writestr("events.jsonl","".join(encode(e)+"\n" for e in rows))
            for p in sorted((store.state/"objects").iterdir()):
                if not p.name.startswith("."):
                    out.writestr("objects/"+p.name,store.read_blob(p.name))
        os.link(stage,target)
    finally:
        stage.unlink(missing_ok=True)


def restore(project,state,bundle):
    """A new state is published only after complete hash and replay verification."""
    state=Path(state).resolve()
    if state.exists():
        raise FileExistsError("Import requires a new state directory")
    stage=state.with_name("."+uid("import"))
    import shutil
    try:
        store=Store(project,stage)
        with zipfile.ZipFile(bundle) as z:
            manifest=json.loads(z.read("manifest.json"))
            if manifest["schema_version"]!=1:
                raise ValueError("Unknown archive version")
            with store.connection() as db:
                for k in ("project_id","workspace_id"):
                    setattr(store,k,manifest[k])
                    db.execute("UPDATE meta SET value=? WHERE key=?",(manifest[k],k))
            for row in z.infolist():
                if row.filename.startswith("objects/"):
                    digest=row.filename[8:]
                    if store.blob(z.read(row))!=digest:
                        raise ValueError("Archive blob hash mismatch")
            with z.open("events.jsonl") as source:
                for line in source:
                    record=json.loads(line)
                    result=store.ingest(record)
                    # Restore source archive commit times; normal ingress assigns its own commit instant.
                    with store.connection() as db:
                        db.execute("UPDATE events SET ingested_at=? WHERE sequence=?",(record["ingested_at"],result["sequence"]))
                    if result["sequence"]!=record["sequence"]:
                        raise ValueError("Archive event sequence mismatch")
        if not check(store)["ok"]:
            raise ValueError("Archive contains missing or corrupt references")
        stage.rename(state)
    finally:
        if stage.exists():
            shutil.rmtree(stage)
    return Store(project,state)


def route(store,path,params):
    def value(k,default=None):
        return params.get(k,[default])[0]
    if value("project_id",store.project_id)!=store.project_id:
        raise KeyError("project_id")
    if path=="/v1/status":
        return status(store)
    if path=="/v1/events":
        size=min(1000,max(1,int(value("limit",100))))
        after=int(value("after",0))
        filters={k:value(k) for k in ("workspace_id","session_id","turn_id","run_id","execution_id","event_type") if k in params}
        rows=store.events(after=after,limit=None if "from" in params or "to" in params else size+1,**filters)
        if "from" in params or "to" in params:
            from .query import in_window
            rows=[e for e in rows if in_window(e,value("from"),value("to"))]
        page=rows[:size]
        return dict(items=page,next_cursor=page[-1]["sequence"] if page else after,has_more=len(rows)>size)
    if path=="/v1/atlas":
        return atlas(store,from_time=value("from"),to_time=value("to"),session_id=value("session_id"),turn_id=value("turn_id"),
                     run_id=value("run_id"),claim_id=value("claim_id"),as_of=value("as_of_sequence"),kind=value("kind","observed"))
    parts=[unquote(p) for p in path.strip("/").split("/")]
    if len(parts)>=3 and parts[0]=="v1":
        permitted={"files":"history","claims":"evidence"}
        if parts[1] in permitted:
            if len(parts)!=4 or parts[3]!=permitted[parts[1]]:
                raise KeyError(path)
        elif len(parts)!=3:
            raise KeyError(path)
        return details(store,parts[1:])
    raise KeyError(path)


def serve(store,port,*,enable_interactions=False,model=None):
    token=secrets.token_urlsafe(32) if enable_interactions else None
    active=threading.BoundedSemaphore(1)
    class Handler(BaseHTTPRequestHandler):
        def json_reply(self,code,value):
            body=encode(value).encode()
            self.send_response(code)
            self.send_header("Content-Type","application/json; charset=utf-8")
            self.send_header("Content-Length",str(len(body)))
            self.send_header("Cache-Control","no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            authority=self.headers.get("Host","")
            if (token is None or not secrets.compare_digest(self.headers.get("X-TraceAtlas-Token",""),token)
                or authority not in {f"localhost:{self.server.server_port}",f"127.0.0.1:{self.server.server_port}"}
                or self.headers.get("Origin")!="http://"+authority):
                self.json_reply(403,{"error":"Explicit local action session required"})
                return
            if self.path not in ("/v1/interactions","/v1/feedback"):
                self.json_reply(404,{"error":"Unknown action"})
                return
            try:
                n=int(self.headers.get("Content-Length","0"))
                if not 0<n<=65536 or self.headers.get_content_type()!="application/json":
                    raise ValueError("Expected bounded JSON request")
                from .codex_client import checked_context,record_feedback,submit_interaction
                data=json.loads(self.rfile.read(n))
                context=checked_context(data["context"])
                if context.get("project_id",store.project_id)!=store.project_id:
                    raise ValueError("Selection belongs to another project")
                refs=context.get("evidence_ids",[])
                if not isinstance(refs,list) or not all(isinstance(v,str) for v in refs):
                    raise ValueError("Invalid evidence IDs")
                if refs and not set(refs)<={e["event_id"] for e in store.events()}:
                    raise ValueError("Evidence ID not in this workspace")
                if self.path=="/v1/feedback":
                    record=record_feedback(store,data["steps"],data["result"],context)
                    self.json_reply(201,{"event_id":record["event_id"],"status":"recorded"})
                    return
                prompt=data["prompt"]
                if not isinstance(prompt,str) or not prompt.strip():
                    raise ValueError("Empty prompt")
            except (KeyError,TypeError,ValueError,AttributeError) as exc:
                self.json_reply(400,{"error":str(exc)})
                return
            if not active.acquire(blocking=False):
                self.json_reply(409,{"error":"An interaction is already running"})
                return
            ident=uid("interaction")
            try:
                store.emit("interaction.queued",{"interaction_id":ident,"status":"queued"},source="preview")
            except Exception:
                active.release()
                raise
            def run():
                try:
                    submit_interaction(store,prompt,context,interaction_id=ident,model=model)
                except Exception as err:
                    store.emit("interaction.resolved",{"interaction_id":ident,"status":"failed","error":str(err)},source="preview")
                finally:
                    active.release()
            threading.Thread(target=run,name="TraceAtlas interaction").start()
            self.json_reply(202,{"interaction_id":ident,"status":"queued"})

        def do_GET(self):
            host=self.headers.get("Host","").split(":")[0]
            if host not in ("localhost","127.0.0.1"):
                self.send_error(403)
                return
            loc=urlsplit(self.path)
            try:
                if loc.path=="/":
                    body=Path(__file__).with_name("preview.html").read_bytes()
                    if token:
                        body=body.replace(b"<head>",b'<head><meta name="traceatlas-action-token" content="'+token.encode()+b'">',1)
                    media="text/html; charset=utf-8"
                else:
                    body=encode(route(store,loc.path,parse_qs(loc.query))).encode()
                    media="application/json; charset=utf-8"
            except KeyError:
                self.send_error(404)
                return
            except (TypeError,ValueError) as err:
                self.send_error(400,str(err).encode("ascii","replace").decode())
                return
            self.send_response(200)
            self.send_header("Content-Type",media)
            self.send_header("Content-Length",str(len(body)))
            self.send_header("Cache-Control","no-store")
            self.send_header("X-Content-Type-Options","nosniff")
            self.send_header("Referrer-Policy","no-referrer")
            self.send_header("X-Frame-Options","DENY")
            self.send_header("Content-Security-Policy","frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError,ConnectionResetError):
                pass
    with ThreadingHTTPServer(("127.0.0.1",port),Handler) as server:
        print(f"http://127.0.0.1:{server.server_port}/",flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass

