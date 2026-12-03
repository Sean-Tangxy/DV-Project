"""Workspace-scoped snapshots and versioned text/symbol analysis."""
from __future__ import annotations

import ast
import codecs
import contextlib
import difflib
import errno
import fnmatch
import hashlib
import json
import os
from pathlib import Path
import stat
import time

from .store import uid, utcnow

SKIP_DIRS={".git",".hg",".svn","node_modules","vendor","__pycache__",".pytest_cache",".mypy_cache",
           ".ruff_cache",".venv","venv",".tox",".ssh",".aws",".gnupg",".codex",".traceatlas","site-packages"}
SKIP_FILES=[".env",".env.*","*.pem","*.key","*.p12","*.pfx","*.sqlite*","*.db","*.db-*",
            ".coverage*","*.pyc","*.log","credentials*","*secret*","*token*","id_rsa*","id_ed25519*",
            ".traceatlas-write-*",".traceatlas-pending-*",".netrc",".npmrc",".pypirc",".git-credentials","*.kdbx","*.mobileprovision",".DS_Store"]


def settings(store):
    path=store.state/"capture.json"
    return json.loads(path.read_text()) if path.exists() else {}


def allowed(store, rel, cfg=None):
    p=Path(rel)
    if p.is_absolute() or not p.parts or ".." in p.parts or p==Path("."):
        return False
    full=store.project/p
    if full==store.state or full.is_relative_to(store.state):
        return False
    if any(part.casefold() in SKIP_DIRS for part in p.parts):
        return False
    cfg=settings(store) if cfg is None else cfg
    if any(fnmatch.fnmatch(p.name.casefold(),pat) for pat in SKIP_FILES):
        return False
    return not any(fnmatch.fnmatch(p.as_posix(),pat) for pat in cfg.get("exclude",[]))


def safe_target(store, relative_path):
    rel=Path(relative_path)
    if not allowed(store,rel):
        raise ValueError(f"Outside capture policy: {relative_path}")
    full=store.project/rel
    if store.project.is_symlink():
        raise ValueError("Workspace root was replaced by a symlink")
    if any(p.is_symlink() for p in (full,*full.parents) if p!=store.project and p.is_relative_to(store.project)):
        raise ValueError("Symlink outside capture policy")
    return full


def walk(store, onerror=None):
    if store.project.is_symlink():
        error=OSError(errno.ELOOP,"Workspace root was replaced by a symlink",str(store.project))
        if onerror:
            onerror(error)
        return
    cfg=settings(store)
    for root,dirs,files in os.walk(store.project,followlinks=False,onerror=onerror):
        base=Path(root).relative_to(store.project)
        dirs[:]=[n for n in sorted(dirs) if allowed(store,base/n,cfg) and not (Path(root)/n).is_symlink()]
        for name in sorted(files):
            rel=base/name
            if allowed(store,rel,cfg) and not (Path(root)/name).is_symlink():
                yield rel.as_posix()


@contextlib.contextmanager
def writer_lock(store):
    with (store.state/"files.lock").open("a+b") as lock:
        if os.name=="nt":
            import msvcrt
            lock.seek(0)
            msvcrt.locking(lock.fileno(),msvcrt.LK_LOCK,1)
        else:
            import fcntl
            fcntl.flock(lock,fcntl.LOCK_EX)
        try:
            yield
        finally:
            if os.name=="nt":
                lock.seek(0)
                msvcrt.locking(lock.fileno(),msvcrt.LK_UNLCK,1)
            else:
                fcntl.flock(lock,fcntl.LOCK_UN)


def stable_read(store,rel):
    full=safe_target(store,rel)
    budget=int(settings(store).get("max_bytes", 4*1024*1024))
    def mark(s):
        return (s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns)
    for _ in range(3):
        # Open each directory relative to its parent, refusing symlinks, where supported.
        with contextlib.ExitStack() as stack:
            if os.open in os.supports_dir_fd and hasattr(os,"O_NOFOLLOW"):
                fd=os.open(store.project,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
                stack.callback(os.close,fd)
                parts=Path(rel).parts
                for part in parts[:-1]:
                    fd=os.open(part,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=fd)
                    stack.callback(os.close,fd)
                data_fd=os.open(parts[-1],os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd)
            else:
                data_fd=os.open(full,os.O_RDONLY|getattr(os,"O_BINARY",0))
            source=stack.enter_context(os.fdopen(data_fd,"rb"))
            pre=os.fstat(data_fd)
            if not stat.S_ISREG(pre.st_mode) or pre.st_size>budget:
                raise ValueError("non_regular_or_size_limit")
            data=source.read(budget+1)
            if len(data)<=budget and mark(pre)==mark(os.fstat(data_fd))==mark(full.stat(follow_symlinks=False)):
                return data
        time.sleep(.01)
    raise OSError("unstable_read")


def decode(data):
    if data.startswith((codecs.BOM_UTF16_LE,codecs.BOM_UTF16_BE)):
        enc="utf-16"
    elif b"\0" in data:
        return None,None
    else:
        enc="utf-8-sig" if data.startswith(codecs.BOM_UTF8) else "utf-8"
    try:
        return data.decode(enc),enc
    except UnicodeDecodeError:
        return None,None


def symbols(path,text,version):
    if text is None:
        return []
    rows=[]
    def add(name,kind,start,end,parent=None,col=1,endcol=None):
        key=hashlib.sha256(f"{version}/{kind}/{name}/{start}".encode()).hexdigest()[:24]
        rows.append(dict(symbol_id="sym_"+key,version_id=version,name=name,kind=kind,start=start,end=end,
                         column=col,end_column=endcol,parent=parent))
        return rows[-1]["symbol_id"]
    root=add("<module>","module" if path.endswith(".py") else "file",1,max(1,len(text.splitlines())))
    if not path.endswith(".py"):
        return rows
    try:
        tree=ast.parse(text)
    except (SyntaxError,ValueError):
        return rows
    def visit(node,prefix,parent):
        for child in ast.iter_child_nodes(node):
            if isinstance(child,(ast.ClassDef,ast.FunctionDef,ast.AsyncFunctionDef)):
                name=prefix+child.name
                sid=add(name,"class" if isinstance(child,ast.ClassDef) else "function",min([child.lineno]+[d.lineno for d in child.decorator_list]),
                        child.end_lineno,parent,child.col_offset+1,child.end_col_offset)
                visit(child,name+".",sid)
            elif isinstance(node,ast.Module) and isinstance(child,(ast.Import,ast.ImportFrom,ast.Assign,ast.AnnAssign)):
                if isinstance(child,(ast.Import,ast.ImportFrom)):
                    name,kind=ast.unparse(child),"import"
                else:
                    name,kind=ast.unparse(child.targets[0] if isinstance(child,ast.Assign) else child.target),"assignment"
                add(name,kind,child.lineno,child.end_lineno,parent,child.col_offset+1,child.end_col_offset)
            else:
                visit(child,prefix,parent)
    visit(tree,"",root)
    return rows


def location(items,line):
    matches=[s for s in items if s["start"]<=line<=s["end"]]
    return min(matches,key=lambda s:(s["end"]-s["start"],s["parent"] is None),default=None)


def diff(old,new,path,old_version,new_version):
    a,_=decode(old) if old is not None else ("",None)
    b,_=decode(new) if new is not None else ("",None)
    if a is None or b is None:
        return dict(added=None,deleted=None,hunks=[],format="binary_or_unknown")
    left,right=a.splitlines(keepends=True),b.splitlines(keepends=True)
    hunks=[]
    for op,i,j,k,l in difflib.SequenceMatcher(None,left,right,autojunk=False).get_opcodes():
        if op!="equal":
            hunks.append({"old":[i+1,j+1],"new":[k+1,l+1]})
    return dict(added=sum(h["new"][1]-h["new"][0] for h in hunks),
                deleted=sum(h["old"][1]-h["old"][0] for h in hunks),hunks=hunks,
                format="text",algorithm="difflib-sequencematcher-v1",
                unified="".join(difflib.unified_diff(left,right,fromfile=f"{path}@{old_version}",tofile=f"{path}@{new_version}")))


def gap(store,reason,**context):
    return store.emit("capture.gap",dict(reason=reason,**context),source="file_monitor",
                      provenance=dict(kind="observed",completeness="partial",evidence_ids=[]))


def head(store,path):
    with store.connection() as db:
        row=db.execute("SELECT * FROM file_heads WHERE path=?",(path,)).fetchone()
        return dict(row) if row else None


def snapshot(store,relative_path,*,before_quality="last_observed",source="file_monitor",baseline=False,**ids):
    path=Path(relative_path).as_posix()
    safe_target(store,path)
    with writer_lock(store):
        old=head(store,path)
        try:
            current=stable_read(store,path)
        except FileNotFoundError:
            # Missing mount/renamed workspace does not prove any child was deleted.
            if not store.project.is_dir() or store.project.is_symlink():
                gap(store,"workspace_root_unavailable",path=path)
                return None
            current=None
        except (ValueError,OSError) as err:
            gap(store,str(err),path=path)
            return None
        return transition(store,path,current,old,before_quality,source,ids,baseline=baseline)


def transition(store,path,data,old,quality,source,ids,*,baseline=False,old_path=None):
    old_hash=(old or {}).get("blob_hash")
    digest=hashlib.sha256(data).hexdigest() if data is not None else None
    if digest and not (store.state/"objects"/digest).exists():
        # A new read can establish a new state, but cannot repair historical evidence.
        with store.connection() as db:
            referenced=db.execute("SELECT 1 FROM file_versions WHERE blob_hash=? LIMIT 1",(digest,)).fetchone()
        if referenced:
            raise OSError(f"Missing historical snapshot {digest}; restore from its evidence backup")
    if data is not None:
        store.blob(data)
    if not old_path and digest==old_hash:
        return old
    file_id=old["file_id"] if old else uid("file")
    version=uid("ver") if data is not None else None
    common=dict(path=path,file_id=file_id,version_id=version,blob_hash=digest,update_head=True,
                size=len(data) if data is not None else None,encoding=decode(data)[1] if data is not None else None)
    if baseline and not old and data is not None:
        store.emit("file.observed",dict(common,reason="baseline"),source=source,**ids)
    else:
        old_ver=(old or {}).get("version_id")
        try:
            previous=store.read_blob(old_hash) if old else None
        except OSError as error:
            gap(store,"historical_snapshot_unavailable",path=path,version_id=old_ver,blob_hash=old_hash,detail=str(error))
            change={"added":None,"deleted":None,"hunks":[],"format":"prior_snapshot_unavailable"}
            quality="prior_snapshot_unavailable"
        else:
            change=diff(previous,data,path,old_ver,version)
        if "unified" in change:
            change["diff_blob"]=store.blob(change.pop("unified").encode("utf-8"))
        op="move" if old_path else "delete" if data is None else "edit" if old else "create"
        store.emit("file.modified",dict(common,edit_id=uid("edit"),operation=op,old_path=old_path,
                   before_version_id=old_ver,after_version_id=version,before_hash=old_hash,before_quality=quality,
                   old_exists=old is not None,new_exists=data is not None,status="applied",diff=change),source=source,**ids)
    return {k:common[k] for k in ("path","file_id","version_id","blob_hash")} if version else None


def controlled_move(store,old_path,new_path):
    old_path,new_path=Path(old_path).as_posix(),Path(new_path).as_posix()
    src,dst=safe_target(store,old_path),safe_target(store,new_path)
    snapshot(store,old_path)
    with writer_lock(store):
        old=head(store,old_path)
        if not old or dst.exists() or head(store,new_path):
            raise ValueError("Move requires an existing source and a new destination")
        data=stable_read(store,old_path)
        if hashlib.sha256(data).hexdigest()!=old["blob_hash"]:
            raise ValueError("Source changed during move")
        # A hard link creates a new name atomically and refuses an existing destination.
        os.link(src,dst,follow_symlinks=False)
        src.unlink()
        after=stable_read(store,new_path)
        return transition(store,new_path,after,old,"captured_prewrite","controlled_move",{},old_path=old_path)


def scan(store):
    with store.connection() as db:
        known={r[0] for r in db.execute("SELECT path FROM file_heads")}
        initialized=db.execute("SELECT 1 FROM events WHERE event_type='project.baseline' LIMIT 1").fetchone() is not None
    errors=[]
    present=set(walk(store,errors.append))
    unavailable=[]
    for err in errors:
        directory=Path(err.filename or store.project)
        unavailable.append(directory)
        gap(store,type(err).__name__,path=os.path.relpath(directory,store.project),detail=str(err))
    observed=[]
    for path in sorted(present|known):
        if allowed(store,path) and not any((store.project/path).is_relative_to(d) for d in unavailable):
            try:
                row=snapshot(store,path,baseline=not initialized)
                if row:
                    observed.append(row)
            except (ValueError,OSError) as err:
                gap(store,str(err),path=path)
    if not initialized and store.project not in unavailable:
        with writer_lock(store), store.connection() as db:
            exists=db.execute("SELECT 1 FROM events WHERE event_type='project.baseline' LIMIT 1").fetchone()
            if not exists:
                store.emit("project.baseline",dict(files_seen=len(present),scan_errors=len(errors),root=str(store.project),
                           excluded_dirs=sorted(SKIP_DIRS),excluded_files=SKIP_FILES),source="file_monitor")
    # Historical heads may belong to a newly excluded or unreadable path.
    # A run manifest describes only what this scan successfully observed.
    return observed
