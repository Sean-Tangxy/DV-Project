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
from typing import Callable
import stat
import time
import subprocess
from functools import lru_cache

from .store import uid, utcnow, publish, encode

SKIP_DIRS={".git",".hg",".svn","node_modules","vendor","__pycache__",".pytest_cache",".mypy_cache",
           ".ruff_cache",".venv","venv",".tox",".ssh",".aws",".gnupg",".codex",".traceatlas","site-packages"}
SKIP_FILES=[".env",".env.*","*.pem","*.key","*.p12","*.pfx","*.sqlite*","*.db","*.db-*",
            ".coverage*","*.pyc","*.log","credentials*","*secret*","*token*","id_rsa*","id_ed25519*",
            ".traceatlas-write-*",".traceatlas-pending-*",".netrc",".npmrc",".pypirc",".git-credentials","*.kdbx","*.mobileprovision",".DS_Store"]


def settings(store):
    path=store.state/"capture.json"
    return json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {}


@lru_cache(maxsize=64)
def _generated_dirs(root, stamp):
    """Infer build outputs from ecosystem markers, rather than project names."""
    base = Path(root)
    dirs = {".pyinstaller-cache", "htmlcov", ".next", ".nuxt"}
    try:
        names = {p.name.lower() for p in base.iterdir()}
    except OSError:
        return frozenset(dirs)
    if any(n.endswith(".spec") for n in names) or names.intersection({"pyproject.toml", "setup.py", "setup.cfg", "package.json"}):
        dirs.update({"build", "dist"})
    if {"assets", "projectsettings"}.issubset(names):
        dirs.update({"library", "temp", "obj", "logs", "usersettings"})
    return frozenset(dirs)


def generated_dirs(store, cfg=None):
    cfg = settings(store) if cfg is None else cfg
    if cfg.get("include_generated"):
        return frozenset()
    if "_generated_dirs" in cfg:
        return frozenset(cfg["_generated_dirs"])
    try:
        stamp = store.project.stat().st_mtime_ns
    except OSError:
        stamp = 0
    return _generated_dirs(str(store.project), stamp)


@lru_cache(maxsize=24)
def _git_ignored(root, bucket):
    """Let Git interpret ignore rules (including negations and nested rules)."""
    try:
        result = subprocess.run(["git", "-C", root, "ls-files", "--others", "--ignored", "--exclude-standard", "--directory", "-z"],
                                capture_output=True, timeout=5, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if result.returncode:
            return ()
        return tuple(p.decode("utf-8", "replace") for p in result.stdout.split(b"\0") if p)
    except (OSError, subprocess.TimeoutExpired):
        return ()


def ignored_paths(store, cfg=None):
    cfg = settings(store) if cfg is None else cfg
    if cfg.get("respect_gitignore", True) is False:
        return ()
    return cfg.get("_git_ignored") if "_git_ignored" in cfg else _git_ignored(str(store.project), int(time.monotonic() // 10))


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
    relpath = p.as_posix()
    if any(relpath == entry.rstrip("/") or entry.endswith("/") and relpath.startswith(entry) for entry in ignored_paths(store, cfg)):
        return False
    outputs = generated_dirs(store, cfg)
    if any(part.casefold() in outputs for part in p.parts[:-1]):
        return False
    # Directory probes are used by walk() before descending into build outputs.
    if p.name.casefold() in outputs and full.is_dir():
        return False
    if any(fnmatch.fnmatch(p.name.casefold(),pat) for pat in SKIP_FILES):
        return False
    return not any(fnmatch.fnmatch(p.as_posix(),pat) for pat in cfg.get("exclude",[]))


def is_path_redirect(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    return stat.S_ISLNK(info.st_mode) or (
        os.name == "nt" and getattr(info, "st_reparse_tag", 0) in {
            stat.IO_REPARSE_TAG_SYMLINK, stat.IO_REPARSE_TAG_MOUNT_POINT,
        }
    )


def safe_target(store, relative_path):
    rel=Path(relative_path)
    if not allowed(store,rel):
        raise ValueError(f"Outside capture policy: {relative_path}")
    full=store.project/rel
    if is_path_redirect(store.project):
        raise ValueError("Workspace root was replaced by a symlink or junction")
    for p in reversed((full, *full.parents)):
        if p != store.project and p.is_relative_to(store.project) and is_path_redirect(p):
            raise ValueError("Symlink or junction outside capture policy")
    return full


def walk(store, onerror=None, *, cfg=None):
    if is_path_redirect(store.project):
        error=OSError(errno.ELOOP,"Workspace root was replaced by a symlink or junction",str(store.project))
        if onerror:
            onerror(error)
        return
    cfg=settings(store) if cfg is None else cfg
    cfg = {**cfg, "_generated_dirs": sorted(generated_dirs(store, cfg)), "_git_ignored": ignored_paths(store, cfg)}
    def eligible(base, relative):
        if not allowed(store, relative, cfg):
            return False
        try:
            return not is_path_redirect(base / relative.name)
        except OSError as error:
            if onerror:
                onerror(error)
            return False
    for root,dirs,files in os.walk(store.project,followlinks=False,onerror=onerror):
        directory=Path(root)
        base=directory.relative_to(store.project)
        dirs[:]=[n for n in sorted(dirs) if eligible(directory, base/n)]
        for name in sorted(files):
            rel=base/name
            if eligible(directory, rel):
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
    def path_mark(s):
        if os.name != "nt":
            return mark(s)
        # NTFS exposes different ctime values through a path and an open handle.
        # Compare birth time when available and retain identity and content metadata.
        return (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, getattr(s, "st_birthtime_ns", None))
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
            after = os.fstat(data_fd)
            visible = full.stat(follow_symlinks=False)
            if (len(data)<=budget and mark(pre)==mark(after)
                and path_mark(after)==path_mark(visible) and not is_path_redirect(full)):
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
    end_old,end_new=len(left),len(right)
    prefix=0
    while prefix < min(end_old,end_new) and left[prefix]==right[prefix]:
        prefix+=1
    while prefix < min(end_old,end_new) and left[end_old-1]==right[end_new-1]:
        end_old-=1
        end_new-=1
    # Matching a long block of repeated lines can take quadratic time. Keep
    # both complete snapshots when a large changed region is beyond this budget.
    if (end_old-prefix)*(end_new-prefix)>2_000_000 or end_old+end_new-2*prefix>20000:
        return dict(added=None,deleted=None,hunks=[],format="large_change_summary",
                    old_lines=len(left),new_lines=len(right))
    window=max(0,prefix-3)
    before,after=left[window:end_old+3],right[window:end_new+3]
    matcher=difflib.SequenceMatcher(None,before,after,autojunk=False)
    hunks=[]
    for op,i,j,k,l in matcher.get_opcodes():
        if op!="equal":
            hunks.append({"old":[window+i+1,window+j+1],"new":[window+k+1,window+l+1]})

    def line_range(start,stop):
        count=stop-start
        return str(window+start+1) if count==1 else f"{window+start+bool(count)},{count}"

    unified=[]
    if hunks:
        unified=[f"--- {path}@{old_version}\n",f"+++ {path}@{new_version}\n"]
        for group in matcher.get_grouped_opcodes(3):
            _,i,_,k,_=group[0]
            _,_,j,_,l=group[-1]
            unified.append(f"@@ -{line_range(i,j)} +{line_range(k,l)} @@\n")
            for op,i,j,k,l in group:
                chunks=([(" ",before[i:j])] if op=="equal" else
                        [("-",before[i:j]),("+",after[k:l])])
                for tag,lines in chunks:
                    for line in lines:
                        unified.append(tag+line)
                        if not line.endswith(("\n","\r")):
                            unified.append("\n\\ No newline at end of file\n")
    return dict(added=sum(h["new"][1]-h["new"][0] for h in hunks),
                deleted=sum(h["old"][1]-h["old"][0] for h in hunks),hunks=hunks,
                format="text",algorithm="difflib-bounded-window-v2",unified="".join(unified))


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
            if not store.project.is_dir() or is_path_redirect(store.project):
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


class PollInventory:
    """Short-lived metadata cache for monitoring, never used by a run manifest."""
    def __init__(self, audit_seconds=90):
        self.audit_seconds=audit_seconds
        self.entries={}
        self.config=None

    def configure(self,cfg):
        if cfg!=self.config:
            self.entries.clear()
            self.config=cfg

    @staticmethod
    def mark(path):
        stat_result=path.lstat()
        return (stat_result.st_dev,stat_result.st_ino,stat_result.st_mode,stat_result.st_size,
                stat_result.st_mtime_ns,stat_result.st_ctime_ns)

    def should_read(self,path,mark,now):
        previous=self.entries.get(path)
        return previous is None or previous[0]!=mark or now>=previous[1]

    def checked(self,path,mark,now,oversize=False):
        self.entries[path]=(mark,float("inf") if oversize else now+self.audit_seconds)


def scan(store, *, inventory=None, notified=(), progress=None, cancelled=None,
         on_progress: Callable[[int, int], None] | None = None):
    with store.connection() as db:
        heads={r["path"]: dict(r) for r in db.execute("SELECT * FROM file_heads")}
        known=set(heads)
        initialized=db.execute("SELECT 1 FROM events WHERE event_type='project.baseline' LIMIT 1").fetchone() is not None
    cfg=settings(store)
    cfg = {**cfg, "_generated_dirs": sorted(generated_dirs(store, cfg)), "_git_ignored": ignored_paths(store, cfg)}
    policy_sig=hashlib.sha256(encode([cfg,sorted(SKIP_DIRS),SKIP_FILES]).encode("utf-8")).hexdigest()
    cache_path=store.state/"scan_cache.json"
    try:
        cached=json.loads(cache_path.read_text(encoding="utf-8")) if inventory is None else {}
        if not isinstance(cached,dict):
            cached={}
    except (OSError,ValueError):
        cached={}
    next_cache={}
    errors=[]
    present=set(walk(store,errors.append,cfg=cfg))
    if inventory is not None:
        inventory.configure(cfg)
        for path in inventory.entries.keys()-present:
            inventory.entries.pop(path)
    forced={Path(path).as_posix() for path in notified}
    now=time.monotonic()
    unavailable=[]
    for err in errors:
        directory=Path(err.filename or store.project)
        unavailable.append(directory)
        gap(store,type(err).__name__,path=os.path.relpath(directory,store.project),detail=str(err))
    observed=[]
    paths=sorted(present|known)
    finished=True
    if on_progress:
        on_progress(0,len(paths))
    for index,path in enumerate(paths,1):
        if on_progress and index>1 and (index-1)%25==0:
            on_progress(index-1,len(paths))
        if cancelled and cancelled():
            finished=False
            break
        project_path=store.project/path
        if allowed(store,path,cfg) and not any(project_path.is_relative_to(d) for d in unavailable):
            try:
                mark=None
                # PollInventory retains its periodic byte audit and notification semantics.
                before=project_path.stat() if inventory is None and path in present else None
                entry=cached.get(path)
                current=heads.get(path)
                if (inventory is None and path not in forced and before is not None
                    and stat.S_ISREG(before.st_mode) and isinstance(entry,dict)
                    and entry.get("policy_sig")==policy_sig
                    and (entry.get("mtime_ns"),entry.get("size"))==(before.st_mtime_ns,before.st_size)
                    and current and all(entry.get(k)==current.get(k) for k in ("file_id","version_id","blob_hash"))
                    and (store.state/"objects"/current["blob_hash"]).is_file()):
                    observed.append({k:current[k] for k in ("path","file_id","version_id","blob_hash")})
                    next_cache[path]=entry
                    continue
                if inventory is not None and path in present:
                    mark=inventory.mark(project_path)
                    if path not in forced and not inventory.should_read(path,mark,now):
                        continue
                    if stat.S_ISREG(mark[2]) and mark[3]>int(cfg.get("max_bytes",4*1024*1024)):
                        if inventory.should_read(path,mark,now):
                            gap(store,"non_regular_or_size_limit",path=path,size=mark[3])
                            inventory.checked(path,mark,now,oversize=True)
                        continue
                row=snapshot(store,path,baseline=not initialized)
                if row:
                    observed.append(row)
                    after=project_path.stat() if before is not None else None
                    if before is not None and (before.st_mtime_ns,before.st_size)==(after.st_mtime_ns,after.st_size):
                        next_cache[path]=dict(mtime_ns=after.st_mtime_ns,size=after.st_size,
                                             policy_sig=policy_sig,**{k:row[k] for k in ("file_id","version_id","blob_hash")})
                    if mark is not None and inventory.mark(project_path)==mark:
                        inventory.checked(path,mark,now)
            except (ValueError,OSError) as err:
                gap(store,str(err),path=path)
            finally:
                if progress:
                    progress(index,len(paths))
    if on_progress:
        on_progress(len(paths) if finished else index-1,len(paths))
    if inventory is None and finished:
        publish(cache_path,encode(next_cache).encode("utf-8"))
    if progress:
        progress(len(paths) if finished else index-1,len(paths))
    if finished and not initialized and store.project not in unavailable:
        with writer_lock(store), store.connection() as db:
            exists=db.execute("SELECT 1 FROM events WHERE event_type='project.baseline' LIMIT 1").fetchone()
            if not exists:
                store.emit("project.baseline",dict(files_seen=len(present),scan_errors=len(errors),root=str(store.project),
                           excluded_dirs=sorted(SKIP_DIRS),excluded_files=SKIP_FILES),source="file_monitor")
    # Historical heads may belong to a newly excluded or unreadable path.
    # A run manifest describes only what this scan successfully observed.
    return observed
