"""Read models are derived from one committed event prefix per request."""
from __future__ import annotations

from collections import Counter,defaultdict
from datetime import datetime,timezone
from functools import lru_cache
from pathlib import PurePosixPath
import ast

from .files import decode,location,symbols
from .store import utcnow

RESULTS=("passed","failed","error","skipped","xfailed","xpassed","interrupted","unknown")
DEPTHS=("D0","D1","D2","D3","D4","unknown")


def point(e):
    return e.get("timestamp") or e["observed_at"]


def in_window(e,lo,hi):
    def value(s):
        dt=datetime.fromisoformat(s.replace("Z","+00:00"))
        if dt.tzinfo is None:
            raise ValueError("Use timestamps with an explicit timezone")
        return dt
    t=value(point(e))
    return (not lo or value(lo)<=t) and (not hi or t<value(hi))


def stats(ids,executions):
    items=[executions[i] for i in set(ids)]
    depths=Counter(i["depth"] for i in items)
    classified=sum(depths[d] for d in DEPTHS[:-1])
    outcomes=Counter(i["outcome"] for i in items)
    denom=sum(outcomes[k] for k in ("passed","failed","error"))
    return dict(count=len(items),depths=dict(depths),classified=classified,
                mean_depth=sum(k*depths["D"+str(k)] for k in range(0,5))/classified if classified else None,
                outcomes=dict(outcomes),failures=outcomes["failed"]+outcomes["error"],
                pass_denominator=denom,pass_rate=outcomes["passed"]/denom if denom else None)


MAP_EVENTS=(
    "run.started","run.ended","pytest.collected","pytest.deselected","pytest.collection_error",
    "execution.started","execution.ended","depth.classified","file.modified","file.observed",
    "coverage.recorded","claim.extracted","claim.linked","message.received","message.completed",
    "capture.gap","manual.feedback","history.file_reference","history.pytest_result",
)


def atlas(store, *, from_time=None,to_time=None,turn_id=None,session_id=None,run_id=None,claim_id=None,as_of=None,kind="observed",compact=False,profile_file_id=None):
    if as_of is None and compact:
        with store.connection() as db:
            as_of=db.execute("SELECT coalesce(max(sequence),0) FROM events").fetchone()[0]
    limit=int(as_of) if as_of is not None else None
    all_events=store.events(through=limit,types=MAP_EVENTS if compact else None)
    cursor=limit if compact else (all_events[-1]["sequence"] if all_events else 0)
    source_counts=Counter(e["provenance"]["kind"] for e in all_events)
    if kind not in {"observed","historical","synthetic","combined"}:
        raise ValueError("Unknown evidence source")
    admissible=set()
    # A derived label must cite evidence in this provenance scope or point to a scoped execution.
    for e in all_events:
        if e["provenance"]["kind"]==kind or kind=="combined" and e["provenance"]["kind"] in {"observed","historical"}:
            admissible.add(e["event_id"])
    base_ex={e["execution_id"] for e in all_events if e.get("execution_id") and e["event_id"] in admissible and e["event_type"]=="execution.started"}
    events=[e for e in all_events if e["event_id"] in admissible or e["provenance"]["kind"]=="derived" and
            (any(i in admissible for i in e["provenance"].get("evidence_ids",[])) or e.get("execution_id") in base_ex)]
    by_type=defaultdict(list)
    for e in events:
        by_type[e["event_type"]].append(e)
    def own(e):
        return (not turn_id or e.get("turn_id")==turn_id) and (not session_id or e.get("session_id")==session_id) and in_window(e,from_time,to_time)
    scoped_runs=None
    if claim_id:
        scoped_runs={e["payload"].get("run_id") or e.get("run_id") for e in by_type["claim.linked"]
                     if e["payload"].get("claim_id")==claim_id and e["payload"].get("basis") in ("explicit_run_id","user_confirmed","verified_context")}
        scoped_runs.discard(None)
        if not any(e["payload"].get("claim_id")==claim_id for e in by_type["claim.extracted"]):
            scoped_runs.clear()
    runs={}
    for e in by_type["run.started"]:
        r=e.get("run_id")
        if r and (not run_id or run_id==r) and (scoped_runs is None or r in scoped_runs) and (r==run_id or own(e)):
            runs[r]=dict(run_id=r,start=point(e),session_id=e.get("session_id"),turn_id=e.get("turn_id"),start_event=e["event_id"],
                         end=None,exit_code=None,executions=[],collection_errors=[],collected=0,deselected=0)
    for e in events:
        r=runs.get(e.get("run_id"))
        if r is None:
            continue
        t=e["event_type"]
        if t=="run.ended":
            r.update(end=point(e),exit_code=e["payload"].get("exit_code",e["payload"].get("returncode")))
        elif t=="pytest.collected":
            r["collected"]+=1
        elif t=="pytest.deselected":
            r["deselected"]+=1
        elif t=="pytest.collection_error":
            r["collection_errors"].append(e["event_id"])
    xs={}
    for e in by_type["execution.started"]:
        eid,r=e.get("execution_id"),e.get("run_id")
        if eid and r in runs and eid not in xs:
            p=e["payload"]
            xs[eid]=dict(execution_id=eid,run_id=r,nodeid=p["nodeid"],path=p.get("path") or p["nodeid"].split("::")[0],
                         outcome="unknown",depth="unknown",start=point(e),end=None,phases=[],start_event=e["event_id"],depth_evidence=[])
            runs[r]["executions"].append(eid)
    for e in events:
        x=xs.get(e.get("execution_id"))
        if x is None:
            continue
        p=e["payload"]
        if e["event_type"]=="execution.ended":
            x.update(outcome=p.get("outcome") or "unknown",end=point(e))
        elif e["event_type"]=="execution.phase":
            x["phases"].append(dict(event_id=e["event_id"],phase=p.get("phase",p.get("when")),outcome=p.get("outcome")))
        elif e["event_type"]=="depth.classified":
            x.update(depth=p.get("depth") if p.get("depth") in DEPTHS else "unknown",
                     depth_evidence=p.get("evidence_ids",[]),depth_reason=p.get("reason"),rule_version=p.get("rule_version"))
    for r in runs.values():
        r["stats"]=stats(r["executions"],xs)
    versions={e["payload"]["version_id"]:{k:e["payload"][k] for k in ("version_id","file_id","path","blob_hash")}
              for e in events if e["event_type"] in ("file.modified","file.observed") and e["payload"].get("update_head")
              and e["payload"].get("version_id")}
    files={}
    changes=[]
    def version_file(fid,path):
        return files.setdefault(fid,dict(file_id=fid,path=path,executions=set(),columns={},versions=[],edits=[]))
    def column(f,s):
        return f["columns"].setdefault(s["symbol_id"],dict(s,executions=set(),added=0,deleted=0))
    @lru_cache(maxsize=512)
    def syms(vid):
        v=versions.get(vid)
        if not v:
            return []
        try:
            raw=store.read_blob(v["blob_hash"])
        except (OSError,ValueError) as err:
            v["object_error"]=str(err)
            return []
        return symbols(v["path"],decode(raw)[0],vid)
    for e in events:
        p=e["payload"]
        if e["event_type"] in {"file.modified","file.observed"} and p.get("update_head"):
            vid=p.get("version_id")
            inventory_file=version_file(p["file_id"],p["path"])
            inventory_file["path"]=p["path"]
            inventory_file["last_observed_version"]=vid
            inventory_file["last_observed_exists"]=vid is not None
            if e["event_type"]=="file.modified" and own(e) and (not run_id or run_id==e.get("run_id")) and (scoped_runs is None or e.get("run_id") in scoped_runs):
                f=version_file(p["file_id"],p["path"])
                f["path"]=p["path"]
                z=dict(p,event_id=e["event_id"],time=point(e),turn_id=e.get("turn_id"))
                if compact:
                    z["diff"]={k:v for k,v in p.get("diff",{}).items() if k!="hunks"}
                changes.append(z)
                f["edits"].append(p["edit_id"])
                if compact and f["file_id"]!=profile_file_id:
                    continue
                for side,key,field in (("old","before_version_id","deleted"),("new","after_version_id","added")):
                    for h in p.get("diff",{}).get("hunks",[]):
                        items=syms(p[key])
                        for line in range(*h[side]):
                            s=location(items,line)
                            if s:
                                column(f,s)[field]+=1
    test_files=defaultdict(set)
    test_versions={}
    for e in ([] if compact else by_type["pytest.collected"]):
        p=e["payload"]
        if e.get("run_id") in runs and p.get("test_version_id"):
            test_versions[p["test_version_id"]]=p["path"]
    for eid,x in xs.items():
        test_files[x["path"]].add(eid)
    # A filename can identify a test candidate without proving an execution.
    for f in files.values():
        name=PurePosixPath(f["path"]).name
        if f["last_observed_exists"] and name.endswith(".py") and (
            name.startswith("test_") or name.endswith("_test.py")
        ):
            test_files.setdefault(f["path"],set())
    relations=[]
    for e in by_type["coverage.recorded"]:
        eid=e.get("execution_id")
        if eid not in xs:
            continue
        p=e["payload"]
        v=versions.get(p.get("version_id"))
        verified=bool(v and v["file_id"]==p.get("file_id") and v["path"]==p.get("path") and p.get("lines"))
        rel=dict(execution_id=eid,source_path=xs[eid]["path"],target_path=p.get("path"),version_id=p.get("version_id"),
                 event_id=e["event_id"],verified=verified,relation_type="dynamic_coverage",phase=p.get("phase"))
        if not compact:
            rel["lines"]=p.get("lines",[])
        relations.append(rel)
        if not verified:
            continue
        f=version_file(v["file_id"],v["path"])
        f["executions"].add(eid)
        if compact and f["file_id"]!=profile_file_id:
            continue
        for line in p.get("lines",[]):
            s=location(syms(v["version_id"]),line)
            if s:
                column(f,s)["executions"].add(eid)
    static_relations=[dict(e["payload"],event_id=e["event_id"]) for e in by_type["code.static_reference"] if e.get("run_id") in runs]
    detailed_test_versions={item.get("test_version_id") for item in static_relations}
    for vid,path in test_versions.items():
        if vid in detailed_test_versions:
            continue
        v=versions.get(vid)
        if not v:
            continue
        try:
            text=decode(store.read_blob(v["blob_hash"]))[0]
            if text is None:
                continue
            tree=ast.parse(text)
        except (SyntaxError,ValueError,OSError):
            continue
        for node in ast.walk(tree):
            if isinstance(node,ast.Import):
                modules=[alias.name for alias in node.names]
            elif isinstance(node,ast.ImportFrom) and not node.level and node.module:
                modules=[node.module]
            else:
                continue
            for module in modules:
                paths=[module.replace(".","/")+suffix for suffix in (".py","/__init__.py")]
                for target in {value["path"] for value in versions.values() if value["path"] in paths}:
                    static_relations.append(dict(relation_type="static_reference",source_path=path,test_version_id=vid,
                        target_path=target,line=node.lineno,basis="absolute import resolves to candidate workspace module",
                        target_version_id=None,rule_version="python-import/1"))
    behavior=[]
    for e in by_type["environment.observed"]:
        p=e["payload"]
        if e.get("execution_id") in xs and p.get("verified") and p.get("relation_type")=="behavior_check":
            behavior.append(dict(p,execution_id=e["execution_id"],event_id=e["event_id"]))
    versions_by_file=defaultdict(list)
    if not compact:
        for vid, v in versions.items():
            versions_by_file[v["file_id"]].append(vid)
    for f in files.values():
        f["stats"]=stats(f["executions"],xs)
        f["executions"]=sorted(f["executions"])
        if compact and f["file_id"]!=profile_file_id:
            f.pop("columns")
            f.pop("versions")
            continue
        f["versions"]=versions_by_file[f["file_id"]]
        f["columns"]=[dict(s,executions=sorted(s["executions"])) for s in f["columns"].values()]
        by_version=defaultdict(set)
        for col in f["columns"]:
            by_version[col["version_id"]].update(col["executions"])
        f["executions_by_version"]={vid:sorted(by_version[vid]) for vid in f["versions"]}
    claims=[]
    for e in by_type["claim.extracted"]:
        p=e["payload"]
        if claim_id and p["claim_id"]!=claim_id or not own(e):
            continue
        links=[l["payload"] for l in by_type["claim.linked"] if l["payload"].get("claim_id")==p["claim_id"]]
        claims.append(dict(p,event_id=e["event_id"],time=point(e),links=links))
    islands=defaultdict(lambda:{"files":set(),"executions":set()})
    edges=defaultdict(set)
    def group(role,name):
        return islands[(role,name)]
    clusters=defaultdict(set)
    for rel in relations:
        if rel["verified"] and rel["target_path"] not in test_files:
            clusters[rel["source_path"]].add(str(PurePosixPath(rel["target_path"]).parent))
    for path,ids in test_files.items():
        label=", ".join(sorted(clusters[path])) or ("未确认映射" if ids else "暂无执行记录")
        g=group("test",label)
        g["files"].add(path)
        g["executions"].update(ids)
    for f in files.values():
        if f["path"] in test_files:
            continue
        g=group("project",str(PurePosixPath(f["path"]).parent))
        g["files"].add(f["path"])
        g["executions"].update(f["executions"])
    for rel in relations:
        if rel["verified"] and rel["target_path"] not in test_files:
            edges[(", ".join(sorted(clusters[rel["source_path"]])),str(PurePosixPath(rel["target_path"]).parent))].add(rel["execution_id"])
    gaps=[dict(e["payload"],event_id=e["event_id"],time=point(e)) for e in by_type["capture.gap"]
          if own(e) and (not run_id or e.get("run_id") in (None,run_id))]
    messages=[dict(e["payload"],session_id=e.get("session_id"),turn_id=e.get("turn_id"),event_id=e["event_id"],time=point(e))
              for e in events if e["event_type"] in {"message.received","message.completed"} and own(e)]
    historical=[dict({k:v for k,v in e["payload"].items() if k not in {"diff","output"}},
                     event_id=e["event_id"],turn_id=e.get("turn_id"),session_id=e.get("session_id"),type=e["event_type"])
                for e in events if e["event_type"] in {"history.file_reference","history.pytest_result"} and own(e)]
    turns=[{"session_id":sid,"turn_id":tid} for sid,tid in dict.fromkeys((e.get("session_id"),e.get("turn_id")) for e in events if e.get("turn_id"))]
    return dict(schema_version=1,rule_version="atlas-v1",as_of_sequence=cursor,project_id=store.project_id,
                workspace_id=store.workspace_id,project=store.project.name,scope=dict(from_time=from_time,to_time=to_time,turn_id=turn_id,
                session_id=session_id,run_id=run_id,claim_id=claim_id,kind=kind),source_counts=dict(source_counts),
                time_policy="run start [from,to); observed_at if timestamp missing; selected run includes all received phases",
                stats=stats(xs,xs),runs=list(runs.values()),executions=list(xs.values()),edits=changes,
                files=list(files.values()),test_files=[dict(path=p,executions=sorted(ids),stats=stats(ids,xs)) for p,ids in test_files.items()],
                islands=[dict(role=k[0],name=k[1],files=sorted(v["files"]),executions=sorted(v["executions"]),stats=stats(v["executions"],xs)) for k,v in islands.items()],
                edges=[dict(test_island=k[0],project_island=k[1],count=len(v)) for k,v in edges.items()],
                relations=relations,static_relations=static_relations,behavior_checks=behavior,claims=claims,gaps=gaps,messages=messages,turns=turns,historical=historical,
                feedback=[dict(e["payload"],event_id=e["event_id"]) for e in by_type["manual.feedback"] if own(e)],
                interactions=[dict(e["payload"],event_id=e["event_id"]) for e in events if e["event_type"].startswith("interaction.") and own(e)])


def claim_link(store,claim_id,run_id,*,basis="user_confirmed",comparable=False):
    events=store.events()
    claim=next((e for e in events if e["event_type"]=="claim.extracted" and e["payload"].get("claim_id")==claim_id),None)
    runs=atlas(store,run_id=run_id)["runs"]
    if claim is None or not runs:
        raise ValueError("Unknown claim or run")
    run=runs[0]
    expected=claim["payload"].get("claimed_passed")
    actual=run["stats"]["outcomes"].get("passed",0)
    finished=any(e["event_type"]=="pytest.session" and e.get("run_id")==run_id and
                 e["payload"].get("stage")=="finish" for e in events)
    complete=finished and run["end"] is not None and not run["collection_errors"] and run["stats"]["outcomes"].get("unknown",0)==0 and not any(
        e["event_type"]=="capture.gap" and e.get("run_id")==run_id and
        any(k in str(e["payload"].get("reason","")).lower() for k in ("plugin","execution","collection","lost","interrupt"))
        for e in events)
    status="unverified"
    if basis in ("user_confirmed","explicit_run_id","verified_context") and comparable and expected is not None:
        status=("supported" if expected==actual else "contradicted") if complete else "partial"
    refs=[claim["event_id"],run["start_event"]]
    return store.emit("claim.linked",dict(claim_id=claim_id,run_id=run_id,basis=basis,status=status,
                      scope_comparable=comparable,claimed_passed=expected,observed_passed=actual,rule_version="claim-count-v1",
                      evidence_ids=refs),source="claim_review",run_id=run_id,
                      provenance=dict(kind=claim["provenance"]["kind"] if claim["provenance"]["kind"] in {"synthetic","historical"} else "derived",
                                      completeness="complete" if complete else "partial",evidence_ids=refs))

