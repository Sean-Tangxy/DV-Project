"""Clean loopback HTTP server for TraceAtlas online workspace & Codex session sync."""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import gzip
import hashlib
import json
import mimetypes
import os
from pathlib import Path
import secrets
import threading
import time
from urllib.parse import parse_qs, unquote, urlsplit
import webbrowser

from .bundle_adapter import build_group3_bundle, filter_bundle_by_subdir, load_atlasignore, normalize_subdir
from .codex_sessions import _norm_dir, default_codex_home, detect_cloud_tpp_hint, discover_codex_sidebar_projects, discover_codex_workspaces, sync_workspace_sessions, estimate_pending_codex_bytes
from .files import is_path_redirect, settings
from .history_import import import_desktop_chat
from .monitor import alive, start, stop
from .store import Store, encode, publish
from .ai_relay import Relay

STATE_DIR_NAME = ".traceatlas"
BUNDLE_CACHE_VERSION = 1
BUNDLE_SCHEMA_V = 5
TOKEN_PLACEHOLDER = "__TRACEATLAS_WORKSPACE_TOKEN__"


def _resolve_folder(value: str) -> Path:
    p = Path(value).expanduser()
    if not p.is_absolute():
        raise ValueError("请输入本机文件夹的完整路径。")
    p = p.resolve(strict=True)
    if not p.is_dir() or p == Path(p.anchor):
        raise ValueError("请选择有效的项目文件夹。")
    return p


def _list_folders(value: str | None) -> dict:
    home = Path.home()
    default = home / "Desktop"
    target = _resolve_folder(value) if value else (default if default.is_dir() else home)
    items = []
    for child in target.iterdir():
        if child.name.startswith("."):
            continue
        try:
            if child.is_dir():
                items.append({"name": child.name, "path": str(child)})
        except OSError:
            continue
    items.sort(key=lambda d: d["name"].casefold())
    return {
        "path": str(target),
        "parent": str(target.parent) if target.parent != target else None,
        "folders": items,
    }


class WorkspaceHub:
    def __init__(self, catalog_path: Path, codex_home: Path | None = None):
        self.catalog_path = Path(catalog_path).expanduser().resolve()
        self.codex_home = Path(codex_home).expanduser().resolve() if codex_home else default_codex_home()
        self.lock = threading.RLock()
        self.registered: dict[str, str] = (
            json.loads(self.catalog_path.read_text(encoding="utf-8"))
            if self.catalog_path.exists()
            else {}
        )
        self.stores: dict[str, Store] = {}
        self.snapshots: dict[str, Path] = {}
        self.bundle_cache: dict[tuple[str, int, str], dict] = {}
        self.sync_states: dict[str, dict] = {}
        self.build_locks: dict[str, threading.Lock] = {}
        self.last_sync_at: dict[str, float] = {}

    def _save_catalog(self):
        self.catalog_path.parent.mkdir(parents=True, exist_ok=True)
        publish(self.catalog_path, encode(self.registered).encode("utf-8"))

    @staticmethod
    def _is_noise_workspace(raw_path: str) -> bool:
        try:
            p = Path(raw_path).resolve()
        except OSError:
            return True
        home = Path.home().resolve()
        if p == Path(p.anchor) or p == home:
            return True
        if p.name.startswith("."):
            return True
        low = str(p).lower().replace("/", "\\")
        if "\\documents\\codex\\" in low + "\\":
            return True
        return False

    @staticmethod
    def _is_snapshot_workspace(folder: Path) -> bool:
        state = folder / STATE_DIR_NAME
        return (state / "bundle_cache.json").is_file() and not (state / "events.sqlite3").is_file()

    @staticmethod
    def _snapshot_wid(folder: Path) -> str:
        return "snap_" + hashlib.sha1(_norm_dir(str(folder)).encode("utf-8")).hexdigest()[:16]

    @classmethod
    def _repo_dataset_folders(cls) -> list[Path]:
        root = Path(__file__).resolve().parents[2] / "datasets"
        if not root.is_dir():
            return []
        return sorted(d for d in root.iterdir() if d.is_dir() and cls._is_snapshot_workspace(d))

    @staticmethod
    def _workspace_mtime_iso(raw_path: str) -> str:
        from datetime import datetime, timezone

        state = Path(raw_path) / STATE_DIR_NAME
        db = state / "events.sqlite3"
        snap = state / "bundle_cache.json"
        try:
            target = db if db.is_file() else (snap if snap.is_file() else Path(raw_path))
            return datetime.fromtimestamp(target.stat().st_mtime, timezone.utc).isoformat().replace("+00:00", "Z")
        except OSError:
            return ""

    def list_workspaces(self) -> list[dict]:
        discovered = discover_codex_workspaces(self.codex_home)
        sidebar = discover_codex_sidebar_projects(self.codex_home)
        sidebar_roots = {_norm_dir(item["path"]) for item in sidebar}
        def nested(raw_path):
            root=Path(raw_path).resolve()
            return any(root != Path(item["path"]).resolve() and root.is_relative_to(Path(item["path"]).resolve()) for item in sidebar)

        by_norm: dict[str, dict] = {}
        with self.lock:
            reg_by_norm = {_norm_dir(p): (wid, p) for wid, p in self.registered.items() if Path(p).is_dir()}

        for item in discovered:
            norm = _norm_dir(item["path"])
            wid, _ = reg_by_norm.get(norm, (None, None))
            if norm not in sidebar_roots and self._is_noise_workspace(item["path"]):
                continue
            by_norm[norm] = {
                "id": wid,
                "path": item["path"],
                "name": item["name"],
                "connected": norm in sidebar_roots or wid is not None,
                "session_count": item["session_count"],
                "updated_at": item["updated_at"],
                "sessions": item["sessions"],
            }

        for norm, (wid, raw_path) in reg_by_norm.items():
            if nested(raw_path):
                continue
            if norm not in sidebar_roots and self._is_noise_workspace(raw_path):
                continue
            if norm not in by_norm:
                by_norm[norm] = {
                    "id": wid,
                    "path": raw_path,
                    "name": Path(raw_path).name or raw_path,
                    "connected": True,
                    "session_count": 0,
                    "updated_at": self._workspace_mtime_iso(raw_path),
                    "sessions": [],
                }
            else:
                local_ts = self._workspace_mtime_iso(raw_path)
                if local_ts > (by_norm[norm]["updated_at"] or ""):
                    by_norm[norm]["updated_at"] = local_ts

        ordered=[by_norm.pop(_norm_dir(item["path"])) for item in sidebar if _norm_dir(item["path"]) in by_norm]
        ordered.extend(item for item in by_norm.values() if not nested(item["path"]))
        existing_norms = {_norm_dir(item["path"]) for item in ordered}
        for ds in self._repo_dataset_folders():
            norm = _norm_dir(str(ds))
            wid = self._snapshot_wid(ds)
            with self.lock:
                self.snapshots[wid] = ds
            if norm not in existing_norms:
                ordered.append({
                    "id": wid,
                    "path": str(ds),
                    "name": f"{ds.name} (共享数据)",
                    "connected": True,
                    "snapshot": True,
                    "session_count": 0,
                    "updated_at": self._workspace_mtime_iso(str(ds)),
                    "sessions": [],
                })
        return ordered

    def connect(self, raw_path: str) -> dict:
        folder = _resolve_folder(raw_path)
        evidence_dir = folder / STATE_DIR_NAME
        if is_path_redirect(folder) or is_path_redirect(evidence_dir):
            raise ValueError("工作区目录或证据目录不能是符号链接。")
        if self._is_snapshot_workspace(folder):
            wid = self._snapshot_wid(folder)
            with self.lock:
                self.snapshots[wid] = folder
                if self.registered.get(wid) != str(folder):
                    self.registered[wid] = str(folder)
                    self._save_catalog()
            return {"id": wid, "name": folder.name, "path": str(folder), "snapshot": True}
        norm = os.path.normcase(str(folder))
        with self.lock:
            wid = next((k for k, v in self.registered.items() if os.path.normcase(str(Path(v))) == norm), None)
            store = Store(folder, evidence_dir)
            if wid and wid != store.workspace_id:
                self.registered.pop(wid, None)
            wid = store.workspace_id
            try:
                with (evidence_dir / ".gitignore").open("x", encoding="utf-8") as gi:
                    gi.write("*\n")
            except FileExistsError:
                pass
            if self.registered.get(wid) != str(folder):
                self.registered[wid] = str(folder)
                self._save_catalog()
            self.stores[wid] = store
            self._ensure_monitor(store)
        self.sync(wid, force=True)
        return {"id": wid, "name": folder.name, "path": str(folder)}

    @staticmethod
    def _ensure_venv_pytest_plugin(venv_root: Path):
        if not venv_root.is_dir():
            return
        collector_src = str(Path(__file__).resolve().parent.parent)
        site_dirs = [venv_root / "Lib" / "site-packages", *venv_root.glob("lib/python*/site-packages")]
        for sp in site_dirs:
            if not sp.is_dir():
                continue
            try:
                pth = sp / "traceatlas_collector.pth"
                if not pth.is_file() or pth.read_text(encoding="utf-8").strip() != collector_src:
                    pth.write_text(collector_src + "\n", encoding="utf-8")
                dist = sp / "traceatlas_collector-0.1.1.dist-info"
                dist.mkdir(exist_ok=True)
                ep = dist / "entry_points.txt"
                ep_txt = "[pytest11]\ntraceatlas_autoload = traceatlas.pytest_autoload\n"
                if not ep.is_file() or ep.read_text(encoding="utf-8") != ep_txt:
                    ep.write_text(ep_txt, encoding="utf-8")
                meta = dist / "METADATA"
                meta_txt = "Metadata-Version: 2.1\nName: traceatlas-collector\nVersion: 0.1.1\n"
                if not meta.is_file():
                    meta.write_text(meta_txt, encoding="utf-8")
            except OSError:
                pass

    @classmethod
    def _ensure_monitor(cls, store: Store):
        for vname in (".venv", "venv"):
            cls._ensure_venv_pytest_plugin(store.project / vname)
        if not alive(store):
            try:
                start(store, interval=1.5, wait_ready=False)
            except Exception:
                pass

    def _get_store(self, wid: str) -> Store:
        with self.lock:
            if wid in self.stores:
                store = self.stores[wid]
            elif wid in self.registered:
                folder = _resolve_folder(self.registered[wid])
                evidence_dir = folder / STATE_DIR_NAME
                store = Store(folder, evidence_dir)
                self.stores[wid] = store
            else:
                raise KeyError(wid)
        self._ensure_monitor(store)
        return store

    def import_chat(self, wid: str, document: dict) -> dict:
        store = self._get_store(wid)
        with self.lock:
            result = import_desktop_chat(store, document)
            self.bundle_cache = {key:value for key,value in self.bundle_cache.items() if key[0]!=wid}
            self.last_sync_at.pop(wid, None)
        return result

    @staticmethod
    def _sequence(store):
        with store.connection() as db:
            return db.execute("SELECT coalesce(max(sequence), 0) FROM events").fetchone()[0]

    def _sync_info(self, wid):
        with self.lock:
            state=self.sync_states.get(wid,{})
            return {"syncing":bool(state.get("syncing")),
                    "syncProgress":dict(state.get("syncProgress",{"done":0,"total":0})),
                    **({"syncError":state["error"]} if state.get("error") else {})}

    def _snapshot_folder(self, wid: str) -> Path | None:
        with self.lock:
            if wid in self.snapshots:
                return self.snapshots[wid]
            raw = self.registered.get(wid)
        if raw:
            folder = Path(raw)
            if folder.is_dir() and self._is_snapshot_workspace(folder):
                with self.lock:
                    self.snapshots[wid] = folder
                return folder
        for ds in self._repo_dataset_folders():
            if self._snapshot_wid(ds) == wid:
                with self.lock:
                    self.snapshots[wid] = ds
                return ds
        return None

    def sync(self, wid: str, *, force: bool = False, on_progress=None) -> dict:
        if self._snapshot_folder(wid) is not None:
            return {"workspace_id": wid, "as_of_sequence": 0, "ingested": 0,
                    "monitor_active": False, "syncing": False, "syncProgress": {"done": 0, "total": 0}, "snapshot": True}
        store = self._get_store(wid)
        now = time.monotonic()
        with self.lock:
            busy=self.sync_states.get(wid,{}).get("syncing",False)
            recent=now-self.last_sync_at.get(wid,0.0)<1.0
            if busy or (not force and recent):
                return {"workspace_id":wid,"as_of_sequence":self._sequence(store),
                        "monitor_active":alive(store),**self._sync_info(wid)}
            total=estimate_pending_codex_bytes(store,self.codex_home)
            self.sync_states[wid]={"syncing":True,"syncProgress":{"done":0,"total":total}}
            background=total>1_000_000

        result={}
        def report(phase,done,total):
            if phase=="codex":
                with self.lock:
                    self.sync_states[wid]["syncProgress"]={"done":done,"total":total}
            if on_progress and not background:
                on_progress(phase,done,total)

        def work():
            try:
                result.update(sync_workspace_sessions(store,self.codex_home,
                    on_progress=lambda d,t:report("codex",d,t),
                    on_scan_progress=lambda d,t:report("scan",d,t),
                    scan_files=not alive(store)))
            except Exception as error:
                with self.lock:
                    self.sync_states[wid]["error"]=str(error)
                if not background:
                    raise
            finally:
                with self.lock:
                    self.sync_states[wid]["syncing"]=False
                    self.last_sync_at[wid]=time.monotonic()

        if background:
            threading.Thread(target=work,name=f"codex-sync-{wid}",daemon=True).start()
            if on_progress:
                on_progress("codex",0,total)
        else:
            work()
        return {"workspace_id":wid,"as_of_sequence":self._sequence(store),
                "ingested":result.get("ingested",0),"monitor_active":alive(store),**self._sync_info(wid)}

    def _cache_signature(self,store):
        payload = {"settings": settings(store), "atlasignore": load_atlasignore(store.state)}
        return hashlib.sha256(encode(payload).encode("utf-8")).hexdigest()

    def _full_bundle(self,wid,store,*,on_progress=None,build=True):
        # Serialize builds per workspace, without blocking other workspaces or ingestion.
        with self.lock:
            lock=self.build_locks.setdefault(wid,threading.Lock())
        with lock:
            seq=self._sequence(store)
            signature=self._cache_signature(store)
            key=(wid,seq,"")
            with self.lock:
                cached=self.bundle_cache.get(key)
                if cached and cached.get("_policy_sig")==signature:
                    return cached
            path=store.state/"bundle_cache.json"
            try:
                saved=json.loads(path.read_text(encoding="utf-8"))
                if (saved.get("cache_version")==BUNDLE_CACHE_VERSION
                    and saved.get("schema_v")==BUNDLE_SCHEMA_V
                    and saved.get("as_of_sequence")==seq
                    and saved.get("policy_sig")==signature
                    and isinstance(saved.get("bundle"),dict)):
                    built=saved["bundle"]
                else:
                    built=None
            except (OSError,ValueError):
                built=None
            if built is None:
                if not build:
                    return None
                built=build_group3_bundle(store,cloud_tpp_hint=detect_cloud_tpp_hint(self.codex_home),on_progress=on_progress)
                seq=built["as_of_sequence"]
                built={**built,"workspace_id":wid,"_policy_sig":signature}
                publish(path,encode({"cache_version":BUNDLE_CACHE_VERSION,"schema_v":BUNDLE_SCHEMA_V,
                    "as_of_sequence":seq,"policy_sig":signature,"bundle":built}).encode("utf-8"))
            with self.lock:
                # Discard obsolete slices to bound memory during long-running collection.
                self.bundle_cache={k:v for k,v in self.bundle_cache.items() if k[0]!=wid or (k[1]==seq and v.get("_policy_sig")==signature)}
                self.bundle_cache[(wid,seq,"")]=built
            return built

    def bundle(self, wid: str, *, subdir=None, nosync=False, on_progress=None) -> dict:
        snap_folder = self._snapshot_folder(wid)
        if snap_folder is not None:
            cache_file = snap_folder / STATE_DIR_NAME / "bundle_cache.json"
            saved = json.loads(cache_file.read_text(encoding="utf-8"))
            full = saved["bundle"] if isinstance(saved.get("bundle"), dict) else saved
            full = {**full, "workspace_id": wid, "as_of_sequence": saved.get("as_of_sequence", full.get("as_of_sequence", 0))}
            subdir = normalize_subdir(subdir)
            if subdir:
                return filter_bundle_by_subdir(full, subdir)
            return full
        store=self._get_store(wid)
        if not nosync:
            self.sync(wid,force=True,on_progress=on_progress)
        full=self._full_bundle(wid,store,on_progress=(lambda d,t:on_progress("build",d,t)) if on_progress else None)
        subdir=normalize_subdir(subdir)
        key=(wid,full["as_of_sequence"],subdir)
        substore_signature=[]
        if subdir:
            state=store.project/subdir/".traceatlas"
            # SQLite can commit new events entirely to WAL without touching the DB.
            for name in ("events.sqlite3","events.sqlite3-wal"):
                try:
                    stat=(state/name).stat()
                    substore_signature.append((stat.st_mtime_ns,stat.st_size))
                except OSError:
                    substore_signature.append(None)
        with self.lock:
            sliced=self.bundle_cache.get(key)
            if sliced is None or (subdir and sliced.get("_substore_sig")!=substore_signature):
                sliced=filter_bundle_by_subdir(full,subdir,store=store)
                if subdir:
                    sliced["_substore_sig"]=substore_signature
                self.bundle_cache[key]=sliced
        result={**sliced,"monitor_active":alive(store),**self._sync_info(wid)}
        result.pop("_policy_sig",None)
        result.pop("_substore_sig",None)
        return result

    def shutdown(self):
        with self.lock:
            stores = list(self.stores.values())
        for st in stores:
            try:
                if alive(st):
                    stop(st)
            except Exception:
                pass


def serve_ui(
    frontend_dir: Path,
    catalog_path: Path,
    port: int = 8765,
    *,
    open_browser: bool = False,
    codex_home: Path | None = None,
    initial_project: Path | None = None,
):
    frontend = Path(frontend_dir).resolve()
    index_file = frontend / "index.html"
    if not index_file.is_file():
        raise FileNotFoundError(f"Missing index.html in {frontend}")
    token = secrets.token_urlsafe(32)
    relay = Relay()
    WorkspaceHub._ensure_venv_pytest_plugin(Path(__file__).resolve().parent.parent / ".venv")
    hub = WorkspaceHub(catalog_path, codex_home=codex_home)
    if initial_project:
        hub.connect(str(Path(initial_project).resolve()))

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def _send(self, body: bytes, *, content_type="application/json; charset=utf-8", code=200, cache="no-store", compressed=False):
            try:
                self.send_response(code)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                if compressed:
                    self.send_header("Content-Encoding", "gzip")
                if content_type.startswith("application/json"):
                    self.send_header("Vary", "Accept-Encoding")
                self.send_header("Cache-Control", cache)
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                self.wfile.write(body)
            except ConnectionError:
                # A closed browser tab or cancelled request cannot receive another reply.
                self.close_connection = True

        def _json(self, value, code=200):
            data=json.dumps(value,ensure_ascii=False,separators=(",", ":")).encode("utf-8")
            accepts_gzip=False
            for encoding in self.headers.get("Accept-Encoding", "").split(","):
                parts=encoding.strip().lower().split(";")
                if parts[0]!="gzip":
                    continue
                try:
                    quality=next((float(p.strip()[2:]) for p in parts[1:] if p.strip().startswith("q=")),1.0)
                    accepts_gzip=quality>0
                except ValueError:
                    pass
            compressed=len(data)>1024 and accepts_gzip
            self._send(gzip.compress(data,compresslevel=5) if compressed else data,code=code,compressed=compressed)

        def _valid_host(self) -> bool:
            p = self.server.server_port
            return self.headers.get("Host") in {f"127.0.0.1:{p}", f"localhost:{p}"}

        def _valid_token(self, query_token: str = "") -> bool:
            presented = self.headers.get("X-TraceAtlas-Token", "") or query_token
            return secrets.compare_digest(presented, token)

        def do_GET(self):
            if not self._valid_host():
                self.send_error(403)
                return
            parsed = urlsplit(self.path)
            route_path = unquote(parsed.path)
            if route_path in ("/", "/index.html"):
                html = index_file.read_text(encoding="utf-8")
                injected = html.replace(TOKEN_PLACEHOLDER, token, 1)
                self._send(injected.encode("utf-8"), content_type="text/html; charset=utf-8")
                return
            if route_path == "/favicon.ico":
                self._send(b"", code=204)
                return
            if not route_path.startswith("/api/"):
                rel = route_path.lstrip("/")
                asset = (frontend / rel).resolve()
                if (
                    asset.parent == frontend
                    and asset.is_file()
                    and not asset.is_symlink()
                    and asset.suffix in {".js", ".css", ".svg"}
                ):
                    mime = mimetypes.guess_type(asset.name)[0] or "application/octet-stream"
                    self._send(asset.read_bytes(), content_type=f"{mime}; charset=utf-8", cache="no-cache")
                    return
                self._json({"error": "Not found"}, 404)
                return

            params = parse_qs(parsed.query)
            stream_token = params.get("token", [""])[0] if route_path == "/api/bundle-stream" else ""
            if not self._valid_token(stream_token):
                self._json({"error": "Unauthorized"}, 403)
                return
            try:
                if route_path == "/api/ai/config":
                    self._json(relay.public())
                elif route_path == "/api/workspaces":
                    self._json({"workspaces": hub.list_workspaces()})
                elif route_path == "/api/folders":
                    self._json(_list_folders(params.get("path", [None])[0]))
                elif route_path in ("/api/status", "/api/events/status"):
                    wid = params.get("workspace", [""])[0]
                    if not wid:
                        raise ValueError("Missing workspace parameter")
                    self._json(hub.sync(wid))
                elif route_path in ("/api/bundle", "/api/bundle-stream"):
                    wid = params.get("workspace", [""])[0]
                    raw_path = params.get("path", [None])[0]
                    if not wid and raw_path:
                        wid = hub.connect(raw_path)["id"]
                    if not wid:
                        raise ValueError("Missing workspace parameter")
                    subdir=params.get("subdir",[None])[0]
                    if route_path=="/api/bundle-stream":
                        store=hub._get_store(wid)
                        warm=hub._full_bundle(wid,store,build=False) is not None
                        self.send_response(200)
                        self.send_header("Content-Type","text/event-stream; charset=utf-8")
                        self.send_header("Cache-Control","no-cache")
                        self.send_header("X-Accel-Buffering","no")
                        self.send_header("Connection","close")
                        self.end_headers()
                        self.close_connection=True
                        percent=0
                        def send_event(kind,data):
                            self.wfile.write(("event: "+kind+"\ndata: "+json.dumps(data,ensure_ascii=False)+"\n\n").encode("utf-8"))
                            self.wfile.flush()
                        def progress(phase,done,total):
                            nonlocal percent
                            low,span={"scan":(0,35),"codex":(35,30),"build":(65,20)}[phase]
                            percent=max(percent,min(85,low+int(span*done/total) if total else low+span))
                            send_event("progress",{"phase":phase,"label":{"scan":"Scanning workspace files","codex":"Syncing Codex transcripts","build":"Building evidence bundle"}[phase],"done":done,"total":total,"percent":percent})
                        try:
                            if warm:
                                progress("build",1,1)
                            built=hub.bundle(wid,subdir=subdir,nosync=warm,on_progress=progress)
                            progress("build",1,1)
                            send_event("ready",{"percent":85,"asOfSequence":built["as_of_sequence"],"syncing":built["syncing"]})
                        except ConnectionError:
                            pass
                        except (OSError,ValueError) as error:
                            try:
                                send_event("error",{"error":str(error)})
                            except ConnectionError:
                                pass
                        return
                    self._json(hub.bundle(wid,subdir=subdir,nosync=params.get("nosync",[""])[0]=="1"))
                else:
                    self._json({"error": "Unknown endpoint"}, 404)
            except ConnectionError:
                self.close_connection = True
            except KeyError:
                self._json({"error": "未找到指定的工作区。"}, 404)
            except (ValueError, OSError) as err:
                self._json({"error": str(err)}, 400)

        def do_POST(self):
            if not self._valid_host() or self.headers.get("Origin") != "http://" + self.headers.get("Host", ""):
                self.send_error(403)
                return
            if not self._valid_token():
                self._json({"error": "Unauthorized"}, 403)
                return
            parsed = urlsplit(self.path)
            route_path = unquote(parsed.path)
            params = parse_qs(parsed.query)
            try:
                is_import = route_path == "/api/import-chat"
                max_len = 16 * 1024 * 1024 if is_import else 1024 * 1024 if route_path == "/api/ai/chat" else 65536
                length = int(self.headers.get("Content-Length", "0"))
                if not (0 < length <= max_len) or self.headers.get_content_type() != "application/json":
                    raise ValueError("Invalid JSON request")
                body = json.loads(self.rfile.read(length))
                if route_path == "/api/ai/config":
                    self._json(relay.configure(body))
                elif route_path == "/api/ai/models":
                    self._json({"models": relay.models()})
                elif route_path == "/api/ai/chat":
                    self._json(relay.analyze(body))
                elif route_path == "/api/workspaces":
                    connected = hub.connect(str(body.get("path") or ""))
                    self._json(connected, 201)
                elif is_import:
                    wid = params.get("workspace", [body.get("workspace") or ""])[0]
                    if not wid:
                        raise ValueError("请先选择一个已接入的工作区。")
                    doc = body.get("document") if isinstance(body.get("document"), dict) else body
                    self._json(hub.import_chat(str(wid), doc))
                else:
                    self._json({"error": "Unknown endpoint"}, 404)
            except ConnectionError:
                self.close_connection = True
            except (ValueError, OSError) as err:
                self._json({"error": str(err)}, 400)

    with ThreadingHTTPServer(("127.0.0.1", port), Handler) as server:
        url = f"http://127.0.0.1:{server.server_port}/"
        print(f"TraceAtlas running at {url}", flush=True)
        if open_browser:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            hub.shutdown()
