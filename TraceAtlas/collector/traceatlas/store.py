"""Durable, append-only event log, blob store and transactional projections."""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import threading
import uuid
from datetime import datetime, timezone

IDS = ("session_id", "turn_id", "tool_call_id", "run_id", "execution_id")
KINDS = {"observed", "derived", "historical", "synthetic"}
# Adapters can publish additional versioned event families with an explicit payload.
REQUIRED = {
    "project.baseline": ("root","files_seen"),
    "message.received": ("message_id","role","text"), "message.completed": ("message_id","role","text"),
    "message.delta": ("message_id","text"), "capture.gap": ("reason",),
    "run.started": ("argv","cwd"), "run.ended": ("exit_code",), "run.sources": ("files","version_status"),
    "pytest.session": ("stage",), "pytest.collected": ("nodeid","collection_item_id","selected"),
    "pytest.deselected": ("nodeid","collection_item_id"), "pytest.collection_error": ("nodeid","error"),
    "pytest.worker_collection": ("nodeid","collection_item_id","worker_id"),
    "execution.phase": ("phase","outcome","nodeid"), "environment.observed": ("kind",),
    "coverage.unassigned": ("path","lines","version_status"), "depth.classified": ("depth","rule_version","reason"),
    "code.static_reference": ("test_version_id","source_path","target_path","relation_type"),
    "claim.linked": ("claim_id","basis","status"), "interaction.queued": ("interaction_id","status"),
    "interaction.accepted": ("interaction_id","status"), "interaction.resolved": ("interaction_id","status"),
    "write.prepared": ("path","before_exists"), "write.finished": ("path","status","preparation_id"),
    "monitor.notified": ("paths","backend"), "codex.process_ended": ("exit_code",),
    "file.modified": ("edit_id", "file_id", "path", "operation", "before_version_id", "after_version_id"),
    "file.observed": ("file_id", "path", "version_id", "blob_hash"),
    "execution.started": ("nodeid",), "execution.ended": ("outcome",),
    "coverage.recorded": ("path",), "claim.extracted": ("claim_id",),
    "interaction.submitted": ("interaction_id",), "manual.feedback": ("steps", "result"),
}
DEFAULT_TIME = object()
DDL = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT);
CREATE TABLE IF NOT EXISTS events (
 sequence INTEGER PRIMARY KEY AUTOINCREMENT, event_id TEXT NOT NULL UNIQUE,
 project_id TEXT NOT NULL, workspace_id TEXT NOT NULL, event_type TEXT NOT NULL,
 timestamp TEXT, session_id TEXT, turn_id TEXT, run_id TEXT, execution_id TEXT,
 source_instance_id TEXT NOT NULL, source_seq INTEGER NOT NULL,
 raw TEXT NOT NULL, ingested_at TEXT NOT NULL, UNIQUE(source_instance_id,source_seq));
CREATE INDEX IF NOT EXISTS by_workspace ON events(workspace_id,sequence);
CREATE INDEX IF NOT EXISTS by_time ON events(project_id,timestamp);
CREATE INDEX IF NOT EXISTS by_turn ON events(session_id,turn_id,sequence);
CREATE INDEX IF NOT EXISTS by_run ON events(run_id,sequence);
CREATE INDEX IF NOT EXISTS by_type ON events(event_type,sequence);
CREATE TABLE IF NOT EXISTS projection_checkpoints (name TEXT PRIMARY KEY, version INTEGER, sequence INTEGER);
CREATE TABLE IF NOT EXISTS file_versions (version_id TEXT PRIMARY KEY, file_id TEXT NOT NULL, path TEXT NOT NULL,
 blob_hash TEXT NOT NULL, sequence INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS versions_by_blob ON file_versions(blob_hash);
CREATE TABLE IF NOT EXISTS file_heads (path TEXT PRIMARY KEY, file_id TEXT NOT NULL, version_id TEXT NOT NULL, blob_hash TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS pending_file_events(sequence INTEGER PRIMARY KEY, file_id TEXT NOT NULL,
 raw TEXT NOT NULL, reason TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS pending_by_file ON pending_file_events(file_id,sequence);
CREATE TABLE IF NOT EXISTS conflicts(event_id TEXT, observed_at TEXT, detail TEXT);
"""


def uid(prefix="id"):
    return f"{prefix}_{uuid.uuid4().hex}"


def utcnow():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def sync_dir(path):
    if os.name == "nt":
        return
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def publish(path, data):
    temp = path.with_name("." + uid("pending"))
    try:
        with temp.open("xb") as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temp, path)
        sync_dir(path.parent)
    finally:
        temp.unlink(missing_ok=True)


class EventConflict(ValueError):
    pass


class Store:
    def __init__(self, project, state):
        self.project, self.state = Path(project).resolve(), Path(state).resolve()
        if not self.project.is_dir():
            raise ValueError(f"Missing project directory: {self.project}")
        if self.state == self.project or self.project.is_relative_to(self.state):
            raise ValueError("Use a dedicated state directory outside or strictly inside the project")
        self.state.mkdir(mode=0o700, parents=True, exist_ok=True)
        for name in ("objects", "queue", "rejected"):
            (self.state / name).mkdir(mode=0o700, exist_ok=True)
        self.db = self.state / "events.sqlite3"
        self.instance = uid("producer")
        self.lock = threading.RLock()
        self.counter = 0
        with self.connection() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(DDL)
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT OR IGNORE INTO schema_migrations VALUES(1,?)", (utcnow(),))
            for k,v in (("root",str(self.project)),("project_id",uid("project")),("workspace_id",uid("ws"))):
                db.execute("INSERT OR IGNORE INTO meta VALUES(?,?)", (k,v))
            config = dict(db.execute("SELECT key,value FROM meta"))
            if config["root"] != str(self.project):
                raise ValueError("State belongs to another workspace")
            db.execute("INSERT OR IGNORE INTO schema_migrations VALUES(2,?)",(utcnow(),))
            self.project_id, self.workspace_id = config["project_id"], config["workspace_id"]
        self.drain()

    @contextlib.contextmanager
    def connection(self):
        db = sqlite3.connect(self.db,timeout=30)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA synchronous=FULL")
        try:
            with db:
                yield db
        finally:
            db.close()

    def blob(self, data):
        digest = hashlib.sha256(data).hexdigest()
        path = self.state / "objects" / digest
        if not path.exists():
            publish(path,data)
        if self.read_blob(digest) != data:
            raise IOError("Blob verification failed")
        return digest

    def read_blob(self, digest):
        if not isinstance(digest,str) or len(digest)!=64 or any(c not in "0123456789abcdef" for c in digest):
            raise ValueError("Invalid object hash")
        data = (self.state / "objects" / digest).read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise IOError(f"Corrupt object {digest}")
        return data

    def emit(self,event_type,payload,*,source="local",event_id=None,timestamp=DEFAULT_TIME,provenance=None,**ids):
        with self.lock:
            self.counter += 1
            now = utcnow()
            record = dict(schema_version=1, event_id=event_id or uid("evt"), event_type=event_type,
                          project_id=self.project_id, workspace_id=self.workspace_id, source=source,
                          source_instance_id=self.instance, source_seq=self.counter, observed_at=now,
                          timestamp=now if timestamp is DEFAULT_TIME else timestamp,
                          provenance=provenance or {"kind":"observed","completeness":"complete","evidence_ids":[]},
                          payload=payload, **{k:ids.pop(k,None) for k in IDS})
            if ids:
                raise ValueError(f"Unexpected event fields: {sorted(ids)}")
            return self.ingest(record)

    def validate(self,r):
        if not isinstance(r,dict):
            raise ValueError("Event envelope must be an object")
        for key in ("event_id","event_type","observed_at","source","source_instance_id"):
            if not isinstance(r.get(key),str) or not r[key]:
                raise ValueError(f"Missing {key}")
        if r.get("project_id")!=self.project_id or r.get("workspace_id")!=self.workspace_id:
            raise ValueError("Foreign workspace")
        if r.get("schema_version")!=1 or not isinstance(r.get("source_seq"),int) or r["source_seq"] < 0:
            raise ValueError("Unsupported schema or source sequence")
        if "." not in r["event_type"] or not isinstance(r.get("payload"),dict):
            raise ValueError("Invalid event type or payload")
        p=r.get("provenance",{})
        if (not isinstance(p,dict) or not isinstance(p.get("kind"),str) or p["kind"] not in KINDS
                or p.get("completeness") not in ("unknown","partial","complete")):
            raise ValueError("Invalid provenance")
        if r["event_type"] in ("file.modified","file.observed") and r["payload"].get("update_head"):
            p=r["payload"]
            if not p.get("path") or not p.get("file_id") or (p.get("version_id") and not p.get("blob_hash")):
                raise ValueError("File projection requires a path, identity and version/hash pair")
        for k in REQUIRED.get(r["event_type"],()):
            if k not in r["payload"]:
                raise ValueError(f"Missing payload.{k} for {r['event_type']}")

    def ingest(self,record):
        self.validate(record)
        record = {k:v for k,v in record.items() if k not in ("sequence","ingested_at")}
        data = encode(record).encode()
        queue = self.state / "queue"
        if sum(1 for _ in queue.glob("*.json")) >= 10000:
            raise BufferError("TraceAtlas durable queue full (10000 items)")
        # Per-delivery filename preserves conflicting retries for diagnosis.
        pending = queue / (uid("delivery")+".json")
        publish(pending,data)
        try:
            result = self._commit(record)
        except EventConflict:
            if pending.exists():
                try:
                    pending.replace(self.state / "rejected" / pending.name)
                except FileNotFoundError:
                    pass
            raise
        pending.unlink(missing_ok=True)
        return result

    def drain(self):
        for path in sorted((self.state / "queue").glob("*.json")):
            try:
                self._commit(json.loads(path.read_bytes()))
            except FileNotFoundError:
                continue
            except (EventConflict,ValueError) as err:
                try:
                    path.replace(self.state / "rejected" / path.name)
                except FileNotFoundError:
                    pass
                with self.connection() as db:
                    db.execute("INSERT INTO conflicts VALUES(?,?,?)", (path.name,utcnow(),str(err)))
                continue
            path.unlink(missing_ok=True)

    def _commit(self,r):
        self.validate(r)
        r = {k:v for k,v in r.items() if k not in ("sequence","ingested_at")}
        raw, now = encode(r), utcnow()
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            old=db.execute("SELECT * FROM events WHERE event_id=? OR (source_instance_id=? AND source_seq=?)",
                           (r["event_id"],r["source_instance_id"],r["source_seq"])).fetchone()
            if old:
                if old["raw"]==raw:
                    return dict(r,sequence=old["sequence"],ingested_at=old["ingested_at"])
                db.execute("INSERT INTO conflicts VALUES(?,?,?)",(r["event_id"],now,"event ID or source key collision"))
                db.commit()
                raise EventConflict("Event ID or source sequence conflict")
            keys=("event_id","project_id","workspace_id","event_type","timestamp","session_id","turn_id","run_id","execution_id","source_instance_id","source_seq")
            cur=db.execute("INSERT INTO events("+",".join(keys)+",raw,ingested_at) VALUES("+",".join("?" for _ in range(len(keys)+2))+")",
                           tuple(r.get(k) for k in keys)+(raw,now))
            seq=cur.lastrowid
            self._project(db,r,seq)
            return dict(r,sequence=seq,ingested_at=now)

    @staticmethod
    def _project(db,r,seq):
        p=r["payload"]
        if (r["event_type"] in ("file.observed","file.modified") and p.get("update_head") is True
                and r["provenance"]["kind"]=="observed"):
            if p.get("version_id"):
                vals=(p["version_id"],p["file_id"],p["path"],p["blob_hash"],seq)
                db.execute("INSERT OR IGNORE INTO file_versions VALUES(?,?,?,?,?)",vals)
            db.execute("INSERT INTO pending_file_events VALUES(?,?,?,?)",
                       (seq,p["file_id"],encode(p),"awaiting matching predecessor or free destination"))
            # A transition may arrive before its predecessor. Apply known chains in causal order.
            while True:
                progressed=False
                for row in list(db.execute("SELECT sequence,raw FROM pending_file_events ORDER BY sequence")):
                    change=json.loads(row["raw"])
                    path=change["path"]
                    old_path=change.get("old_path") or path
                    before=change.get("before_version_id")
                    current=db.execute("SELECT * FROM file_heads WHERE path=?",(old_path,)).fetchone()
                    if before is None and current is not None:
                        continue
                    if before is not None and (not current or current["version_id"]!=before or current["file_id"]!=change["file_id"]):
                        continue
                    if old_path!=path and db.execute("SELECT 1 FROM file_heads WHERE path=?",(path,)).fetchone():
                        continue
                    db.execute("DELETE FROM file_heads WHERE path=? AND file_id=?",(old_path,change["file_id"]))
                    if change.get("version_id"):
                        db.execute("INSERT INTO file_heads VALUES(?,?,?,?)",
                                   (path,change["file_id"],change["version_id"],change["blob_hash"]))
                    db.execute("DELETE FROM pending_file_events WHERE sequence=?",(row["sequence"],))
                    progressed=True
                if not progressed:
                    break
        db.execute("INSERT OR REPLACE INTO projection_checkpoints VALUES('files',1,?)",(seq,))

    def rebuild(self):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            for table in ("file_heads","file_versions","pending_file_events","projection_checkpoints"):
                db.execute("DELETE FROM "+table)
            for row in db.execute("SELECT sequence,raw FROM events ORDER BY sequence"):
                self._project(db,json.loads(row["raw"]),row["sequence"])

    def events(self, after=0, limit=None, *, through=None, types=None, **filters):
        clauses, args = ["sequence>?"],[after]
        if through is not None:
            clauses.append("sequence<=?")
            args.append(through)
        if types is not None:
            types=tuple(types)
            if not types:
                return []
            clauses.append("event_type IN ("+",".join("?" for _ in types)+")")
            args.extend(types)
        for key,value in filters.items():
            if key not in {"project_id","workspace_id","event_type","session_id","turn_id","execution_id","run_id"}:
                raise ValueError(f"Unsupported event filter: {key}")
            clauses.append(key+"=?")
            args.append(value)
        sql="SELECT raw,sequence,ingested_at FROM events WHERE "+" AND ".join(clauses)+" ORDER BY sequence"
        if limit is not None:
            sql+=" LIMIT ?"
            args.append(limit)
        with self.connection() as db:
            return [dict(json.loads(row["raw"]),sequence=row["sequence"],ingested_at=row["ingested_at"]) for row in db.execute(sql,args)]

