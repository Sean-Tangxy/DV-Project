"""Exercise native external edits, restart recovery and durable cursor latency."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import math
import os
from pathlib import Path
import platform
import statistics
import sys
import tempfile
import time
import signal

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from traceatlas.codex_client import controlled_write
from traceatlas.files import controlled_move,head
from traceatlas.monitor import alive,start,stop
from traceatlas.query import atlas
from traceatlas.service import check,portable,restore,route
from traceatlas.store import Store,utcnow


def wait_for(fn,seconds=10):
    limit=time.monotonic()+seconds
    while time.monotonic()<limit:
        value=fn()
        if value:
            return value
        time.sleep(.02)
    raise AssertionError("Timed out waiting for workspace observation")


def summary(values):
    return dict(n=len(values),median_ms=round(statistics.median(values),3),
                p95_ms=round(sorted(values)[math.ceil(.95*len(values))-1],3),
                min_ms=round(min(values),3),max_ms=round(max(values),3))


def verify(output):
    output=Path(output)
    output.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="traceatlas-store-") as temp:
        tmp=Path(temp)
        project=tmp/"project"
        project.mkdir()
        path=project/"移动.py"
        path.write_bytes(b"VALUE = 1\r\n")
        store=Store(project,tmp/"state")
        initial=start(store,.04)
        try:
            baseline=head(store,path.name)
            # A separate external writer with no session identifiers.
            path.write_bytes(b"VALUE = 2\r\n")
            wait_for(lambda:head(store,path.name)["blob_hash"]!=baseline["blob_hash"])
            external=next(e for e in store.events(event_type="file.modified") if e["payload"]["path"]==path.name)
            assert external["session_id"] is None and external["payload"]["before_quality"]=="last_observed"
            moved=controlled_move(store,path.name,"新名.py")
            assert moved["file_id"]==baseline["file_id"]
            (project/"新名.py").unlink()
            wait_for(lambda:head(store,"新名.py") is None)
            controlled_write(store,"新名.py",b"")
            assert head(store,"新名.py")["file_id"]!=moved["file_id"]
            pause=stop(store)
            paused=(project/"新名.py")
            paused.write_bytes(b"lost intermediate\n")
            paused.write_bytes(b"resumed\n")
            restart=start(store,.04)
            assert store.read_blob(head(store,"新名.py")["blob_hash"])==b"resumed\n"
            assert store.events(event_type="capture.gap")
            # Force an actual producer crash in this isolated test process.
            os.kill(restart["pid"],signal.SIGKILL)
            wait_for(lambda:not alive(store))
            (project/"interrupted.txt").write_text("after crash")
            start(store,.04)
            assert head(store,"interrupted.txt")
            timed=[]
            visible=[]
            for i in range(24):
                begin=time.perf_counter()
                controlled_write(store,"latency.py",f"SAMPLE = {i}\n".encode())
                middle=time.perf_counter()
                view=atlas(store)
                assert "latency.py" in {f["path"] for f in view["files"]}
                timed.append((middle-begin)*1000)
                visible.append((time.perf_counter()-begin)*1000)
            # Two independent producer instances, not parallel inferences of authorship.
            def publish(i):
                source=Store(project,tmp/"state")
                return source.emit("benchmark.sample",{"index":i},source="reliability_fixture",
                                   provenance={"kind":"synthetic","completeness":"complete","evidence_ids":[]})
            with ThreadPoolExecutor(max_workers=4) as pool:
                events=list(pool.map(publish,range(16)))
            assert len({e["sequence"] for e in events})==16
            assert all(store.ingest(e)["sequence"]==e["sequence"] for e in events)
        finally:
            stop(store)
        before=atlas(store)
        store.rebuild()
        assert before==atlas(store)
        assert check(store)["ok"]
        page=[]
        after=0
        while True:
            section=route(store,"/v1/events",{"after":[str(after)],"limit":["7"]})
            page.extend(e["sequence"] for e in section["items"])
            after=section["next_cursor"]
            if not section["has_more"]:
                break
        assert page==[e["sequence"] for e in store.events()]
        bundle=output/"store-evidence.zip"
        portable(store,bundle)
        restored=restore(project,tmp/"restored",bundle)
        assert atlas(restored)==before
        result=dict(date_utc=utcnow(),platform=platform.platform(),python=sys.version,backend=initial["backend"],
                    external_edit=external["event_id"],restart_gap_ids=[e["event_id"] for e in store.events(event_type="capture.gap")],
                    expected_crash_signal="SIGKILL",events=len(page),concurrent_events=16,replayed_retries=16,
                    objects=check(restored),controlled_write_durable=summary(timed),write_through_atlas_visible=summary(visible),
                    measurement="24 serial real 1-line writes, kqueue monitor active; write includes pre/post fsync; visibility includes full in-process atlas read",
                    sample_ms=[{"commit":round(x,3),"visible":round(y,3)} for x,y in zip(timed,visible)])
        (output/"storage-results.json").write_text(json.dumps(result,indent=2,ensure_ascii=False))
        print(json.dumps({k:result[k] for k in ("backend","events","controlled_write_durable","write_through_atlas_visible")}))


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("output")
    verify(p.parse_args().output)

