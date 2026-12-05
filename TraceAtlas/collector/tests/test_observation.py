from concurrent.futures import ThreadPoolExecutor
import json
import threading

from traceatlas.files import head, scan
from traceatlas.store import Store


def test_unavailable_root_preserves_children_and_never_scans_replacement(tmp_path, directory_redirect):
    root = tmp_path / "project"
    root.mkdir()
    (root / "example.py").write_text("N=1")
    state = Store(root, tmp_path/"state")
    original, = scan(state)
    root.rename(tmp_path/"disconnected")
    assert scan(state) == []
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (outside / "outside.py").write_text("N=2")
    directory_redirect(root, outside)
    assert scan(state) == []
    assert not state.events(event_type="file.modified")
    assert head(state, "example.py")["version_id"] == original["version_id"]
    assert not head(state, "outside.py")
    assert state.events(event_type="capture.gap")


def test_run_manifest_drops_new_exclusions_and_unreadable_versions(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    for name in ("large.py", "private.py", "kept.py"):
        (root / name).write_text("x=1")
    store = Store(root,tmp_path/"state")
    assert len(scan(store)) == 3
    (root/"large.py").write_text("x=123456789")
    (store.state/"capture.json").write_text('{"max_bytes":5,"exclude":["private.py"]}')
    assert [r["path"] for r in scan(store)] == ["kept.py"]
    assert head(store, "private.py") and head(store, "large.py")
    assert not store.events(event_type="file.modified")


def test_concurrent_initial_scans_commit_one_baseline(tmp_path):
    root = tmp_path/"project"
    root.mkdir()
    (root/"example.py").write_text("N=1")
    state = tmp_path/"state"
    stores = [Store(root,state) for _ in range(4)]
    barrier = threading.Barrier(len(stores))
    def start(store):
        barrier.wait()
        return scan(store)
    with ThreadPoolExecutor(max_workers=4) as pool:
        copies = list(pool.map(start,stores))
    assert len({rows[0]["version_id"] for rows in copies}) == 1
    assert len(stores[0].events(event_type="project.baseline")) == 1
    assert len(stores[0].events(event_type="file.observed")) == 1


def test_reopening_quarantines_non_object_without_blocking_queue(tmp_path):
    project = tmp_path/"project"
    project.mkdir()
    store=Store(project,tmp_path/"state")
    good = store.emit("manual.feedback", {"steps":"test", "result":"seen"})
    queue = store.state/"queue"
    (queue/"001.json").write_text("[]")
    (queue/"002.json").write_text(json.dumps(dict(good, provenance=[])))
    (queue/"003.json").write_text(json.dumps(good))
    recovered = Store(project,store.state)
    assert recovered.events() == [good]
    assert sorted(p.name for p in (store.state/"rejected").iterdir()) == ["001.json","002.json"]
    assert not list(queue.glob("*.json"))


def test_live_rescan_cannot_reconstitute_lost_historical_blob(tmp_path):
    root = tmp_path/"project"
    root.mkdir()
    path=root/"example.py"
    path.write_text("N=1")
    store=Store(root,tmp_path/"state")
    original,=scan(store)
    lost=store.state/"objects"/original["blob_hash"]
    lost.unlink()
    assert scan(store) == []
    assert not lost.exists() and store.events(event_type="capture.gap")
    path.write_text("N=2")
    observed,=scan(store)
    assert observed["version_id"] != original["version_id"]
    change=store.events(event_type="file.modified")[-1]["payload"]
    assert change["diff"]["added"] is None
    assert change["diff"]["format"] == "prior_snapshot_unavailable"
    path.write_text("N=1")
    assert scan(store) == []
    assert not lost.exists()
