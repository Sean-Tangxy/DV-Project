"""Native vnode notifications on macOS/BSD with a portable reconciliation fallback."""
from __future__ import annotations

import contextlib
import json
import os
from pathlib import Path
import select
import signal
import subprocess
import sys
import threading
import time

from .files import PollInventory, allowed, gap, scan, walk
from .store import Store, publish, uid, utcnow


class Watcher:
    def __init__(self,store):
        self.store=store
        self.queue=select.kqueue() if hasattr(select,"kqueue") else None
        self.fds={}
        self.failed=set()

    def close(self):
        if self.queue:
            self.queue.close()
        for fd in self.fds.values():
            os.close(fd)

    def refresh(self):
        if not self.queue:
            return
        if self.store.project.is_symlink() or not self.store.project.is_dir():
            for fd in self.fds.values():
                os.close(fd)
            self.fds.clear()
            return
        # Register root first so new children during enumeration will trigger reconciliation.
        self.register([self.store.project])
        paths=[self.store.project]
        for rel in walk(self.store):
            path=self.store.project/rel
            paths.extend([*reversed([p for p in path.parents if p.is_relative_to(self.store.project)]),path])
        for root,dirs,_ in os.walk(self.store.project,followlinks=False):
            dirs[:]=[n for n in dirs if allowed(self.store,(Path(root)/n).relative_to(self.store.project)) and not (Path(root)/n).is_symlink()]
            paths.append(Path(root))
        active=set(paths)
        for path in list(self.fds):
            if path not in active:
                os.close(self.fds.pop(path))
        self.register(dict.fromkeys(paths))

    def register(self,paths):
        mask=sum(getattr(select,"KQ_NOTE_"+k,0) for k in ("WRITE","DELETE","RENAME","ATTRIB","EXTEND","REVOKE"))
        for path in paths:
            if path in self.fds:
                continue
            fd=None
            try:
                fd=os.open(path,getattr(os,"O_EVTONLY",os.O_RDONLY)|getattr(os,"O_NOFOLLOW",0)|getattr(os,"O_NONBLOCK",0))
                change=select.kevent(fd,filter=select.KQ_FILTER_VNODE,flags=select.KQ_EV_ADD|select.KQ_EV_CLEAR,fflags=mask)
                self.queue.control([change],0,0)
                self.fds[path]=fd
            except OSError as err:
                if fd is not None:
                    os.close(fd)
                if path not in self.failed:
                    self.failed.add(path)
                    gap(self.store,"watch_registration_failed",path=str(path.relative_to(self.store.project)),detail=str(err))

    def wait(self,seconds):
        if not self.queue:
            time.sleep(seconds)
            return []
        by_fd={v:k for k,v in self.fds.items()}
        result=[]
        for e in self.queue.control([],1024,seconds):
            path=by_fd.get(e.ident)
            if path:
                result.append(str(path.relative_to(self.store.project)))
                if e.fflags & (select.KQ_NOTE_DELETE|select.KQ_NOTE_RENAME|getattr(select,"KQ_NOTE_REVOKE",0)):
                    self.fds.pop(path,None)
                    os.close(e.ident)
        return result


def read_info(store):
    try:
        return json.loads((store.state/"monitor.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


@contextlib.contextmanager
def singleton(store):
    if os.name=="nt":
        # Companion open is portable via the same OS locking primitive.
        import msvcrt
    else:
        import fcntl
    with (store.state/"monitor.lock").open("a+b") as lock:
        try:
            if os.name=="nt":
                lock.seek(0)
                msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
            else:
                fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError as err:
            raise RuntimeError("Monitor already running") from err
        yield


def alive(store):
    try:
        with singleton(store):
            return False
    except RuntimeError:
        return True


def worker(store,token,interval):
    with singleton(store):
        previous=read_info(store)
        if previous:
            gap(store,"monitor_offline_interval",start=previous.get("heartbeat"),end=utcnow(),recovery="reconcile observed state")
        signal_stop=threading.Event()
        for sig in (signal.SIGTERM,signal.SIGINT):
            signal.signal(sig,lambda *_:signal_stop.set())
        watcher=Watcher(store)
        inventory=PollInventory()
        backend="kqueue" if watcher.queue else "poll"
        info=dict(token=token,pid=os.getpid(),backend=backend,heartbeat=utcnow(),status="starting")
        request=store.state/("stop-"+token)

        def cancelled():
            return signal_stop.is_set() or request.exists()

        def update(status):
            info.update(status=status,heartbeat=utcnow())
            publish(store.state/"monitor.json",json.dumps(info).encode())

        def progress(done,total):
            info["baseline_progress"]={"checked":done,"total":total}
            now=time.monotonic()
            if now-getattr(watcher,"last_heartbeat",0)>=1 or done==total:
                update("starting")
                watcher.last_heartbeat=now
        try:
            update("starting")
            watcher.refresh()
            scan(store,inventory=inventory,progress=progress,cancelled=cancelled)
            if cancelled():
                return
            watcher.refresh()
            pending=watcher.wait(0)
            if pending:
                gap(store,"baseline_notification_overlap",paths=pending)
                scan(store,inventory=inventory,notified=pending)
            if not watcher.queue:
                gap(store,"poll_only",detail="Intermediate states between scans may be absent")
            update("running")
            last_scan=time.monotonic()
            while not cancelled():
                paths=watcher.wait(interval)
                now=time.monotonic()
                if paths or now-last_scan >= (2.0 if watcher.queue else interval):
                    if paths:
                        notice=store.emit("monitor.notified",{"paths":sorted(set(paths)),"backend":backend,
                                   "granularity":"coalescible"},source="file_monitor")
                    scan(store,inventory=inventory,notified=paths,cancelled=cancelled)
                    if paths:
                        observed_paths={e["payload"]["path"] for e in store.events(after=notice["sequence"],event_type="file.modified")}
                        # A vnode notice can combine writes, metadata-only activity or an atomic replacement.
                        unresolved=sorted({p for p in paths if p not in observed_paths and (store.project/p).is_file()})
                        if unresolved:
                            gap(store,"coalesced_or_metadata_only",paths=unresolved,notice=notice["event_id"],
                                detail="No distinct post-notification content transition; intermediate bytes and author unknown")
                    watcher.refresh()
                    last_scan=now
                if now-getattr(watcher,"last_heartbeat",0)>=1:
                    update("running")
                    watcher.last_heartbeat=now
            scan(store,inventory=inventory)
        finally:
            watcher.close()
            (store.state/("stop-"+token)).unlink(missing_ok=True)
            update("stopped")


def start(store,interval=.25,*,wait_ready=True):
    if interval<.02:
        raise ValueError("Minimum polling interval is 0.02s")
    if alive(store):
        return read_info(store)
    token=uid("monitor")
    cmd=[sys.executable,"-m","traceatlas","--project",str(store.project),"--state",str(store.state),
         "_monitor",token,str(interval)]
    with (store.state/"monitor.log").open("ab") as log:
        proc=subprocess.Popen(cmd,stdin=subprocess.DEVNULL,stdout=log,stderr=log,start_new_session=True)
    for _ in range(600):
        info=read_info(store)
        available={"running"} if wait_ready else {"starting","running"}
        if info.get("token")==token and info.get("status") in available:
            return info
        if proc.poll() is not None:
            if alive(store):
                return read_info(store)
            raise RuntimeError(f"Monitor exited; inspect {store.state/'monitor.log'}")
        time.sleep(.05)
    raise TimeoutError("Monitor still initializing; inspect status")


def stop(store):
    info=read_info(store)
    if not alive(store):
        return dict(info,status="stopped")
    if not info.get("token"):
        raise RuntimeError("Monitor is initializing")
    publish(store.state/("stop-"+info["token"]),b"")
    for _ in range(300):
        if not alive(store):
            return read_info(store)
        time.sleep(.05)
    raise TimeoutError("Monitor has not acknowledged stop")

