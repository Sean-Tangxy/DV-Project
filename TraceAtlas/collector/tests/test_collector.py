import hashlib
import json
from pathlib import Path

import pytest

from traceatlas.codex_client import controlled_write, extract_claims
from traceatlas.files import controlled_move,scan,snapshot
from traceatlas.query import atlas,claim_link
from traceatlas.service import check,details,portable,restore,route
from traceatlas.store import EventConflict,Store,encode,uid


@pytest.fixture
def store(tmp_path):
    root=tmp_path/"no git"
    root.mkdir()
    return Store(root,tmp_path/"db")


def test_version_lifecycle(store):
    path=store.project/"中文.py"
    path.write_bytes(b"N=1\r\n")
    scan(store)
    first=snapshot(store,path.name)
    for value in (2,3,2,4,1):
        controlled_write(store,path.name,f"N={value}\r\n".encode())
    controlled_write(store,path.name,b"N=1\r\n")
    changes=store.events(event_type="file.modified")
    assert len(changes)==5
    assert len({e["payload"]["after_version_id"] for e in changes})==5
    assert changes[-1]["payload"]["blob_hash"]==first["blob_hash"]
    assert all(e["payload"]["diff"]["added"]==1 for e in changes)
    moved=controlled_move(store,path.name,"moved.py")
    assert moved["file_id"]==first["file_id"]
    (store.project/"moved.py").unlink()
    scan(store)
    controlled_write(store,"moved.py",b"")
    last=snapshot(store,"moved.py")
    assert last["file_id"]!=first["file_id"]
    assert store.read_blob(last["blob_hash"])==b""
    history=details(store,["files",first["file_id"]])["events"]
    assert history[-1]["payload"]["operation"]=="delete"
    assert details(store,["versions",first["version_id"]])["text"]=="N=1\r\n"


def test_policy_and_missing(store,tmp_path,directory_redirect):
    (store.project/"secret.txt").write_text("example")
    outside=tmp_path/"outside"
    outside.mkdir()
    out=outside/"example.txt"
    out.write_text("outside")
    directory_redirect(store.project/"link", outside)
    (store.project/"big").write_bytes(b"x"*120)
    (store.state/"capture.json").write_text('{"max_bytes":100}')
    scan(store)
    assert not store.events(event_type="file.observed")
    assert store.events(event_type="capture.gap")
    with pytest.raises(ValueError):
        controlled_write(store,"../outside/example.txt",b"unexpected")
    with pytest.raises(ValueError):
        controlled_write(store,"link/example.txt",b"unexpected")
    assert out.read_text()=="outside"
    assert not store.events(event_type="file.modified")


def test_durable_receipt_replay_and_transfer(store,tmp_path):
    controlled_write(store,"example.py",b"def score():\n    return 1\n")
    original=store.events()
    assert store.ingest(original[-1])==original[-1]
    with pytest.raises(EventConflict):
        store.ingest(dict(original[-1],payload=dict(original[-1]["payload"],unexpected="collision")))
    assert len(store.events())==len(original)
    retry=dict(original[-1],event_id=uid("evt"),source_instance_id="recovered_writer",source_seq=1,
               event_type="manual.feedback",payload={"steps":"fixture replay","result":"fixture seen"})
    (store.state/"queue"/"retry.json").write_text(encode(retry))
    restarted=Store(store.project,store.state)
    assert len(restarted.events())==len(original)+1
    before=atlas(store)
    store.rebuild()
    assert atlas(store)==before
    assert check(store)["ok"]
    package=tmp_path/"sample.zip"
    portable(store,package)
    imported=restore(store.project,tmp_path/"imported",package)
    assert atlas(imported)==before
    assert check(imported)["ok"]
    obj=next((imported.state/"objects").iterdir())
    obj.write_bytes(b"bad")
    assert not check(imported)["ok"]


def test_scope_identity_and_false_claim(store):
    at="2026-01-01T00:00:00Z"
    end="2026-01-01T00:00:05Z"
    run=store.emit("run.started",{"argv":["pytest"],"cwd":str(store.project)},run_id="r",timestamp=at)
    # Finish arriving before start is legal for raw producers.
    store.emit("execution.ended",{"outcome":"passed"},run_id="r",execution_id="x",timestamp=end)
    store.emit("execution.started",{"nodeid":"test_a.py::test_1"},run_id="r",execution_id="x",timestamp=end)
    store.emit("run.ended",{"exit_code":0},run_id="r",timestamp=end)
    store.emit("pytest.session",{"stage":"finish"},run_id="r",timestamp=end)
    msg=store.emit("message.completed",{"role":"assistant","message_id":"m","text":"171 passed"})
    claim=extract_claims(store,msg)[0]
    linked=claim_link(store,claim["payload"]["claim_id"],"r",comparable=True)
    assert linked["payload"]["status"]=="contradicted"
    assert linked["payload"]["observed_passed"]==1
    store.emit("execution.started",{"nodeid":"synthetic"},run_id="r",execution_id="xx",
               provenance={"kind":"synthetic","completeness":"complete","evidence_ids":[]})
    assert atlas(store,to_time=at)["stats"]["count"]==0
    assert atlas(store,from_time=at,to_time=end)["stats"]["count"]==1
    selected=atlas(store,run_id="r",from_time=end)
    assert selected["stats"]["outcomes"]=={"passed":1}
    assert atlas(store,as_of=run["sequence"])["stats"]["count"]==0
    page=route(store,"/v1/events",{"limit":["2"]})
    nxt=route(store,"/v1/events",{"limit":["2"],"after":[str(page["next_cursor"])]})
    assert page["has_more"] and nxt["items"][0]["sequence"]==3


def test_source_isolation(store):
    store.emit("run.started",{"argv":["pytest"],"cwd":str(store.project)},run_id="only_live")
    store.emit("execution.started",{"nodeid":"live"},run_id="only_live",execution_id="live")
    store.emit("depth.classified",{"depth":"D4","reason":"fixture","rule_version":"test"},run_id="only_live",execution_id="live",
               provenance={"kind":"historical","completeness":"complete","evidence_ids":[]})
    assert atlas(store)["stats"]["depths"]=={"unknown":1}

