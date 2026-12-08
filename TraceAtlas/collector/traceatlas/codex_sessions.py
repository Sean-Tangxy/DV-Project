"""Discover local Codex workspaces/sessions and incrementally sync turns, SQLite history, and pytest cache."""
from __future__ import annotations

from typing import Callable

from collections import defaultdict
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3

from .codex_client import CLAIM, extract_claims, scrub
from .files import allowed, scan
from .store import encode, publish, utcnow
from .verification import _local_path, command_checks
from .orchestration import literal_calls, result_envelopes, waiting_cell

BOILERPLATE_RE = re.compile(
    r"<(environment_context|permissions instructions|recommended_plugins|user_instructions|AGENTS\.md)>[\s\S]*?</\1>",
    re.I,
)
PATCH_FILE_RE = re.compile(r"^\*\*\* (Add File|Update File|Delete File|Move to): (.+?)\r?$", re.M)
PYTEST_CMD_RE = re.compile(
    r"(?:^|[\s\"'\\/;&|])pytest(?:\.exe)?(?:\s|$|[\"'])|\bpython[0-9.]*\s+-m\s+pytest\b|\bpy\s+(?:-[0-9.]+\s+)?-m\s+pytest\b",
    re.I,
)
PYTEST_SUMMARY_RE = re.compile(r"=+\s*([^=\r\n]+?\bin\s+\d+(?:\.\d+)?s[^=\r\n]*)\s*=+", re.I)
PYTEST_COUNT_RE = re.compile(r"(\d+)\s+(passed|failed|errors?|skipped|xfailed|xpassed|deselected)\b", re.I)
PYTEST_VERBOSE_RE = re.compile(
    r"^([^\s:]+\.py::[^\s]+)\s+(PASSED|FAILED|ERROR|SKIPPED|XFAIL|XPASS)(?:\s+\[[^\]]+\])?\s*$",
    re.M,
)
PYTEST_SHORT_FAIL_RE = re.compile(r"^(FAILED|ERROR)\s+([^\s:]+\.py::[^\s]+)", re.M)
EXIT_CODE_RE = re.compile(r"(?:Process exited with code|Exit code:?)\s*(-?\d+)", re.I)


def default_codex_home() -> Path:
    env = os.environ.get("TRACEATLAS_CODEX_HOME") or os.environ.get("CODEX_HOME")
    if env:
        return Path(env).expanduser().resolve()
    return (Path.home() / ".codex").resolve()


def _strip_win_prefix(raw: str) -> str:
    text = _local_path(raw.strip())
    if text.startswith("\\\\?\\UNC\\"):
        return "\\\\" + text[8:]
    if text.startswith("\\\\?\\"):
        return text[4:]
    if re.match(r"^/[A-Za-z]:[\\/]", text):
        return text[1:]
    return text


def _norm_dir(value: str | Path | None) -> str | None:
    if not value:
        return None
    text = _strip_win_prefix(str(value))
    if not text:
        return None
    try:
        p = Path(text).expanduser().resolve()
        s = _strip_win_prefix(str(p)).rstrip("\\/")
        return os.path.normcase(s)
    except OSError:
        return None


def _is_within_project(candidate_cwd: str | Path | None, project_root: Path) -> bool:
    if not candidate_cwd:
        return False
    norm_cand = _norm_dir(candidate_cwd)
    norm_root = _norm_dir(project_root)
    if not norm_cand or not norm_root:
        return False
    return norm_cand == norm_root or norm_cand.startswith(norm_root + os.sep)


def clean_user_prompt(text: str) -> str:
    if not text:
        return ""
    cleaned = BOILERPLATE_RE.sub("", text).strip()
    if cleaned.startswith("# AGENTS.md instructions"):
        parts = re.split(r"</INSTRUCTIONS>\s*", cleaned, maxsplit=1, flags=re.I)
        if len(parts) == 2:
            cleaned = parts[1].strip()
    # Unwrap ChatGPT referenced conversation header if present
    if "## Referenced ChatGPT conversation:" in cleaned and "\n## My request:\n" in cleaned:
        cleaned = cleaned.split("\n## My request:\n", 1)[1].strip()
    return cleaned


def _extract_content_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        chunks = []
        for part in content:
            if isinstance(part, dict):
                ptype = str(part.get("type") or "").lower()
                if ptype in ("input_text", "output_text", "text") and isinstance(part.get("text"), str):
                    chunks.append(part["text"])
            elif isinstance(part, str):
                chunks.append(part)
        return "\n".join(chunks)
    return ""


def _iter_session_files(codex_home: Path):
    if not codex_home.is_dir():
        return
    for subdir in ("sessions", "archived_sessions"):
        base = codex_home / subdir
        if base.is_dir():
            yield from sorted(base.rglob("*.jsonl"))


def _iso_from_epoch(val) -> str | None:
    if val is None:
        return None
    if isinstance(val, (int, float)):
        secs = val / 1000.0 if val > 1e11 else float(val)
        return datetime.fromtimestamp(secs, timezone.utc).isoformat().replace("+00:00", "Z")
    if isinstance(val, str) and val.strip():
        return val.strip()
    return None


def peek_session_meta(jsonl_path: Path) -> dict | None:
    """Fast header scan (reads at most first 50 lines) to extract session id, cwd, timestamp, and title."""
    session_id = None
    cwd = None
    started_at = None
    title = None
    try:
        stat = jsonl_path.stat()
        with jsonl_path.open("r", encoding="utf-8", errors="replace") as handle:
            for idx in range(50):
                line = handle.readline(262144)
                if not line:
                    break
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(obj, dict):
                    continue
                kind = obj.get("type")
                ts = obj.get("timestamp")
                if ts and not started_at:
                    started_at = ts
                if kind == "session_meta":
                    p = obj.get("payload") or {}
                    session_id = p.get("session_id") or p.get("id") or session_id
                    cwd = p.get("cwd") or cwd
                    if not cwd and isinstance(p.get("runtime_workspace_roots"), list) and p["runtime_workspace_roots"]:
                        cwd = p["runtime_workspace_roots"][0]
                    started_at = p.get("timestamp") or started_at
                elif kind == "turn_context" and not cwd:
                    cwd = (obj.get("payload") or {}).get("cwd")
                elif kind == "thread.started":
                    session_id = obj.get("thread_id") or session_id
                elif idx == 0 and "id" in obj and not kind:
                    session_id = obj.get("id")
                    cwd = obj.get("cwd") or cwd
                    started_at = obj.get("timestamp") or started_at
                elif kind == "event_msg":
                    p = obj.get("payload") or {}
                    sub = p.get("type")
                    if sub == "user_message" and not title:
                        msg = clean_user_prompt(str(p.get("message") or ""))
                        if msg:
                            title = msg.splitlines()[0][:80]
                    elif sub == "item_completed" and not title:
                        item = p.get("item") or {}
                        if str(item.get("type") or "").lower() == "usermessage":
                            msg = clean_user_prompt(_extract_content_text(item.get("content") or item.get("text")))
                            if msg:
                                title = msg.splitlines()[0][:80]
                elif kind == "response_item":
                    p = obj.get("payload") or {}
                    if p.get("type") == "message" and p.get("role") == "user" and not title:
                        msg = clean_user_prompt(_extract_content_text(p.get("content")))
                        if msg:
                            title = msg.splitlines()[0][:80]
                if session_id and cwd and title:
                    break
    except OSError:
        return None

    if not session_id:
        m = re.search(r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})", jsonl_path.stem, re.I)
        session_id = m.group(1) if m else hashlib.sha256(str(jsonl_path).encode()).hexdigest()[:24]
    if not started_at:
        started_at = datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat().replace("+00:00", "Z")
    resolved_cwd = None
    if cwd:
        raw_cwd = _strip_win_prefix(str(cwd))
        try:
            p = Path(raw_cwd).expanduser().resolve()
            if p.is_dir():
                resolved_cwd = _strip_win_prefix(str(p))
        except OSError:
            resolved_cwd = None
    return {
        "session_id": session_id,
        "cwd": resolved_cwd,
        "raw_cwd": cwd,
        "started_at": started_at,
        "updated_at": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat().replace("+00:00", "Z"),
        "mtime_ns": stat.st_mtime_ns,
        "size": stat.st_size,
        "title": title or "Codex 会话",
        "path": str(jsonl_path),
    }


def discover_codex_sidebar_projects(codex_home: Path | None = None) -> list[dict]:
    """Return existing sidebar project roots in Codex App display order."""
    home = codex_home or default_codex_home()
    state_db = home / "state_5.sqlite"
    if not state_db.is_file():
        return []
    try:
        conn = sqlite3.connect(state_db.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            rows = conn.execute(
                "SELECT projects.name, project_roots.path FROM projects "
                "JOIN project_roots ON projects.id = project_roots.project_id "
                "ORDER BY projects.position ASC, project_roots.position ASC"
            ).fetchall()
        finally:
            conn.close()
    except sqlite3.Error:
        return []
    projects = []
    for name, raw_path in rows:
        if not raw_path:
            continue
        try:
            path = Path(_strip_win_prefix(str(raw_path))).expanduser().resolve()
            if path.is_dir():
                projects.append({"path": _strip_win_prefix(str(path)), "name": name or path.name})
        except OSError:
            continue
    return projects


def discover_codex_workspaces(codex_home: Path | None = None) -> list[dict]:
    """Enrich sidebar roots with local sessions, or discover session roots as a fallback."""
    home = codex_home or default_codex_home()
    by_cwd = defaultdict(list)
    seen_sessions = {}

    for path in _iter_session_files(home) or ():
        meta = peek_session_meta(path)
        if not meta or not meta["cwd"]:
            continue
        prev = seen_sessions.get(meta["session_id"])
        if prev and prev["size"] >= meta["size"]:
            continue
        seen_sessions[meta["session_id"]] = meta

    # Also read state_5.sqlite threads table if present
    state_db = home / "state_5.sqlite"
    if state_db.is_file():
        try:
            conn = sqlite3.connect(state_db.resolve().as_uri() + "?mode=ro", uri=True)
            for row in conn.execute("SELECT id, cwd, title, created_at, updated_at FROM threads"):
                tid, raw_cwd, raw_title, c_at, u_at = row
                if not tid or not raw_cwd or tid in seen_sessions:
                    continue
                clean_p = _strip_win_prefix(str(raw_cwd))
                try:
                    rp = Path(clean_p).expanduser().resolve()
                    if not rp.is_dir():
                        continue
                    resolved = _strip_win_prefix(str(rp))
                except OSError:
                    continue
                clean_t = clean_user_prompt(str(raw_title or ""))
                seen_sessions[tid] = {
                    "session_id": tid,
                    "cwd": resolved,
                    "started_at": _iso_from_epoch(c_at) or utcnow(),
                    "updated_at": _iso_from_epoch(u_at) or utcnow(),
                    "size": 1,
                    "title": (clean_t.splitlines()[0][:80] if clean_t else "Codex 会话"),
                }
            conn.close()
        except sqlite3.Error:
            pass

    for meta in seen_sessions.values():
        norm = _norm_dir(meta["cwd"])
        if norm:
            by_cwd[norm].append(meta)

    sidebar = discover_codex_sidebar_projects(home)
    workspaces = []
    roots = sidebar or [
        {"path": sessions[-1]["cwd"], "name": Path(sessions[-1]["cwd"]).name or sessions[-1]["cwd"]}
        for sessions in by_cwd.values()
    ]
    for root in roots:
        sessions = by_cwd.get(_norm_dir(root["path"]), [])
        sessions.sort(key=lambda s: s["started_at"])
        display_path = root["path"]
        workspaces.append({
            "path": display_path,
            "name": root["name"],
            "session_count": len(sessions),
            "updated_at": max((s["updated_at"] for s in sessions), default=""),
            "sessions": [
                {
                    "id": s["session_id"],
                    "title": s["title"],
                    "started_at": s["started_at"],
                    "updated_at": s["updated_at"],
                }
                for s in sessions
            ],
        })
    if not sidebar:
        workspaces.sort(key=lambda w: w["updated_at"], reverse=True)
    return workspaces


def detect_cloud_tpp_hint(codex_home: Path | None = None) -> dict | None:
    """Check if Codex Desktop recently updated a cloud-hosted `chatgpt/tpp` conversation (which stores prose remotely)."""
    home = codex_home or default_codex_home()
    catalog_db = home / "sqlite" / "codex.db"
    if not catalog_db.is_file():
        return None
    try:
        conn = sqlite3.connect(catalog_db.resolve().as_uri() + "?mode=ro", uri=True)
        row = conn.execute(
            "SELECT thread_id, display_title, source_updated_at, conversation_origin "
            "FROM local_thread_catalog "
            "WHERE source_kind='chatgpt' AND conversation_origin='tpp' "
            "ORDER BY source_updated_at DESC LIMIT 1"
        ).fetchone()
        conn.close()
        if not row:
            return None
        tid, title, updated_at, origin = row
        return {
            "thread_id": tid,
            "title": title or "桌面云端会话",
            "updated_at": _iso_from_epoch(updated_at),
            "origin": origin,
        }
    except sqlite3.Error:
        return None


def parse_apply_patch(patch_text: str, project_root: Path, call_cwd: str | None = None) -> list[dict]:
    """Extract per-file relative paths, operations, and unified-style diff blocks from Codex apply_patch text."""
    if not patch_text or "*** " not in patch_text:
        return []
    clean_cwd = _strip_win_prefix(str(call_cwd)) if call_cwd else None
    base = Path(clean_cwd).resolve() if clean_cwd else project_root
    matches = list(PATCH_FILE_RE.finditer(patch_text))
    changes = []
    for idx, m in enumerate(matches):
        action_raw, raw_path = m.group(1), _strip_win_prefix(m.group(2).strip())
        if action_raw == "Move to":
            continue
        end_pos = matches[idx + 1].start() if idx + 1 < len(matches) else len(patch_text)
        section = patch_text[m.end():end_pos]
        end_marker = section.find("*** End Patch")
        if end_marker >= 0:
            section = section[:end_marker]
        section = section.strip("\r\n")
        target = Path(raw_path)
        try:
            abs_target = target.resolve() if target.is_absolute() else (base / target).resolve()
            rel = abs_target.relative_to(project_root).as_posix()
        except (OSError, ValueError):
            continue
        op = {"Add File": "add", "Update File": "update", "Delete File": "delete"}.get(action_raw, "update")
        changes.append({"path": rel, "action": op, "diff": section})
    return changes


def _extract_file_change_items(raw_changes, project_root: Path, store, call_cwd: str | None = None) -> list[dict]:
    """Normalize Codex FileChange `changes` (supports both 0.173 dict map and legacy list formats)."""
    changes = []
    if isinstance(raw_changes, dict):
        items = [
            {
                "path": raw_p,
                "action": (info.get("type") if isinstance(info, dict) else "update") or "update",
                "diff": (info.get("unified_diff") or info.get("diff") or "") if isinstance(info, dict) else "",
            }
            for raw_p, info in raw_changes.items()
        ]
    elif isinstance(raw_changes, list):
        items = []
        for ch in raw_changes:
            if not isinstance(ch, dict) or not ch.get("path"):
                continue
            kind_obj = ch.get("kind")
            op = kind_obj.get("type") if isinstance(kind_obj, dict) else str(kind_obj or ch.get("type") or "update")
            diff_obj = ch.get("diff")
            diff_txt = diff_obj.get("text", "") if isinstance(diff_obj, dict) else str(diff_obj or ch.get("unified_diff") or "")
            items.append({"path": ch["path"], "action": op, "diff": diff_txt})
    else:
        items = []

    base = Path(_strip_win_prefix(call_cwd)).resolve() if call_cwd else project_root
    for entry in items:
        clean_p = _strip_win_prefix(str(entry["path"]))
        p = Path(clean_p)
        try:
            abs_p = p.resolve() if p.is_absolute() else (base / p).resolve()
            rel = abs_p.relative_to(project_root).as_posix()
        except (OSError, ValueError):
            continue
        if rel and rel != "." and allowed(store, rel):
            op_norm = {"create": "add", "add": "add", "delete": "delete", "remove": "delete"}.get(str(entry["action"]).lower(), "update")
            changes.append({"path": rel, "action": op_norm, "diff": str(entry["diff"] or "")})
    return changes


def parse_pytest_output(output_text: str) -> dict:
    """Extract outcomes summary and explicit per-nodeid outcomes from pytest output."""
    text = output_text or ""
    outcomes = {}
    summaries = PYTEST_SUMMARY_RE.findall(text)
    if summaries:
        for count, kind in PYTEST_COUNT_RE.findall(summaries[-1]):
            key = "error" if kind.lower().startswith("error") else kind.lower()
            outcomes[key] = outcomes.get(key, 0) + int(count)
    else:
        tail_lines = [ln.strip() for ln in text.splitlines()[-10:] if ln.strip()]
        for ln in reversed(tail_lines):
            if re.search(r"\bin\s+\d+(?:\.\d+)?s\b", ln) and PYTEST_COUNT_RE.search(ln):
                for count, kind in PYTEST_COUNT_RE.findall(ln):
                    key = "error" if kind.lower().startswith("error") else kind.lower()
                    outcomes[key] = outcomes.get(key, 0) + int(count)
                break

    node_outcomes = {}
    status_map = {
        "PASSED": "passed",
        "FAILED": "failed",
        "ERROR": "error",
        "SKIPPED": "skipped",
        "XFAIL": "xfailed",
        "XPASS": "xpassed",
    }
    for nodeid, raw_status in PYTEST_VERBOSE_RE.findall(text):
        norm_id = nodeid.replace("\\", "/").lstrip("./")
        node_outcomes[norm_id] = status_map[raw_status]
    for raw_status, nodeid in PYTEST_SHORT_FAIL_RE.findall(text):
        norm_id = nodeid.replace("\\", "/").lstrip("./")
        node_outcomes[norm_id] = status_map[raw_status]
    return {"outcomes": outcomes, "node_outcomes": node_outcomes}


def _unwrap_tool_output(raw_output) -> tuple[str, int | None]:
    exit_code = None
    if isinstance(raw_output, list):
        joined = _extract_content_text(raw_output)
        return _unwrap_tool_output(joined)
    if isinstance(raw_output, dict):
        meta = raw_output.get("metadata") or {}
        if isinstance(meta.get("exit_code"), int):
            exit_code = meta["exit_code"]
        elif isinstance(raw_output.get("exit_code"), int):
            exit_code = raw_output["exit_code"]
        text = str(raw_output.get("output") or raw_output.get("stdout") or "")
        if raw_output.get("stderr"):
            text = (text + "\n" + str(raw_output["stderr"])).strip()
        return text, exit_code
    text = str(raw_output or "")
    if text.startswith("{"):
        try:
            parsed = json.loads(text)
            if isinstance(parsed, dict) and ("output" in parsed or "metadata" in parsed):
                return _unwrap_tool_output(parsed)
        except json.JSONDecodeError:
            pass
    m = EXIT_CODE_RE.search(text[:240])
    if m:
        exit_code = int(m.group(1))
    return text, exit_code


def _command_string(cmd) -> str:
    if isinstance(cmd, list):
        if (
            len(cmd) >= 3
            and str(cmd[0]).lower().endswith(("bash", "sh", "zsh", "powershell", "powershell.exe", "pwsh", "pwsh.exe", "cmd", "cmd.exe"))
            and str(cmd[1]) in ("-lc", "-c", "-Command", "-command", "/c", "/C")
        ):
            return str(cmd[2])
        return " ".join(str(x) for x in cmd)
    text = str(cmd or "")
    # Desktop CommandExecution may store a rendered shell launcher rather than
    # argv. Strip only an anchored known launcher, not arbitrary command text.
    shell = re.match(r'^(?:"[^"\n]*(?:pwsh|powershell)(?:\.exe)?"|[^\n]*?(?:pwsh|powershell)(?:\.exe)?)\s+(?:(?:-NoProfile|-NonInteractive|-NoLogo)\s+)*-Command\s+([\s\S]+)$', text, re.I)
    return shell[1] if shell else text


class _SessionSyncCursor:
    """Stateful incremental line parser for one Codex JSONL transcript."""

    def __init__(self, session_id: str, cwd: str, session_matches_root: bool, state: dict | None = None):
        st = state or {}
        self.session_id = session_id
        self.cwd = cwd
        self.session_matches_root = session_matches_root
        self.offset = int(st.get("offset", 0))
        self.line_no = int(st.get("line_no", 0))
        self.turn_counter = int(st.get("turn_counter", 0))
        self.current_turn = st.get("current_turn")
        self.turn_cwd = st.get("turn_cwd") or cwd
        self.turn_matched = bool(st.get("turn_matched", session_matches_root))
        self.last_user_hash = st.get("last_user_hash")
        self.last_agent_hash = st.get("last_agent_hash")
        self.pending_calls = dict(st.get("pending_calls") or {})
        self.session_emitted = bool(st.get("session_emitted", False))

    def dump(self) -> dict:
        bounded = dict(list(self.pending_calls.items())[-64:])
        return {
            "offset": self.offset,
            "line_no": self.line_no,
            "turn_counter": self.turn_counter,
            "current_turn": self.current_turn,
            "turn_cwd": self.turn_cwd,
            "turn_matched": self.turn_matched,
            "last_user_hash": self.last_user_hash,
            "last_agent_hash": self.last_agent_hash,
            "pending_calls": bounded,
            "session_emitted": self.session_emitted,
        }


def _epoch_sec(iso_str: str | None) -> float:
    if not iso_str:
        return 0.0
    try:
        return datetime.fromisoformat(iso_str.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def _sync_sqlite_threads(store, home: Path, existing_ids: set[str], synced_session_ids: set[str]) -> int:
    """Fallback sync from `~/.codex/state_5.sqlite` + `thread_history_1.sqlite` for local threads without JSONL events."""
    state_db = home / "state_5.sqlite"
    hist_db = home / "thread_history_1.sqlite"
    if not state_db.is_file() or not hist_db.is_file():
        return 0

    ingested = 0
    try:
        s_conn = sqlite3.connect(state_db.resolve().as_uri() + "?mode=ro", uri=True)
        h_conn = sqlite3.connect(hist_db.resolve().as_uri() + "?mode=ro", uri=True)
    except sqlite3.Error:
        return 0

    def emit_sql(sid: str, etype: str, key: str, ts: str | None, tid: str | None, payload: dict, **extra):
        nonlocal ingested
        digest = hashlib.sha256(f"sql:{sid}:{key}:{etype}".encode("utf-8")).hexdigest()[:36]
        eid = f"csync_{digest}"
        if eid in existing_ids:
            return None
        existing_ids.add(eid)
        ev = store.emit(
            etype,
            payload,
            source="codex_sqlite_sync",
            event_id=eid,
            timestamp=ts or utcnow(),
            session_id=sid,
            turn_id=tid,
            **extra,
        )
        ingested += 1
        return ev

    try:
        threads = s_conn.execute("SELECT id, cwd, title, created_at FROM threads").fetchall()
        for tid_session, raw_cwd, raw_title, c_at in threads:
            if not tid_session or tid_session in synced_session_ids:
                continue
            session_matches = _norm_dir(raw_cwd) == _norm_dir(store.project)
            container_session = bool(raw_cwd) and _is_within_project(store.project, Path(_strip_win_prefix(raw_cwd)))

            turns = h_conn.execute(
                "SELECT turn_id, started_at, completed_at, status FROM thread_turns WHERE thread_id=? ORDER BY rollout_ordinal ASC",
                (tid_session,),
            ).fetchall()
            if not turns:
                continue

            session_emitted = False
            for turn_id, st_at, comp_at, status in turns:
                t_start = _iso_from_epoch(st_at)
                t_end = _iso_from_epoch(comp_at) or t_start
                rows = h_conn.execute(
                    "SELECT item_id, item_type, created_at_ms, completed_at_ms, item_json "
                    "FROM thread_items WHERE thread_id=? AND turn_id=? ORDER BY rollout_ordinal ASC",
                    (tid_session, turn_id),
                ).fetchall()
                if not rows:
                    continue

                staged = []
                turn_touched = session_matches
                turn_cwd = raw_cwd
                for item_id, item_type, c_ms, e_ms, item_json_str in rows:
                    try:
                        item = json.loads(item_json_str)
                    except json.JSONDecodeError:
                        continue
                    it_ts = _iso_from_epoch(e_ms or c_ms) or t_start
                    ilow = str(item_type or "").lower()
                    if ilow in ("turn_context", "turncontext"):
                        turn_cwd = item.get("cwd") or turn_cwd
                    elif ilow == "usermessage":
                        txt = clean_user_prompt(_extract_content_text(item.get("content") or item.get("text")))
                        if txt:
                            staged.append(("message.received", f"u:{item_id}", t_start or it_ts, {"message_id": item_id, "role": "user", "text": scrub(txt)}, {}))
                    elif ilow == "agentmessage" and item.get("phase") != "commentary":
                        txt = str(item.get("text") or _extract_content_text(item.get("content"))).strip()
                        if txt:
                            staged.append(("message.completed", f"a:{item_id}", t_end or it_ts, {"message_id": item_id, "role": "assistant", "text": scrub(txt)}, {}))
                    elif ilow == "filechange":
                        changes = _extract_file_change_items(item.get("changes"), store.project, store, item.get("cwd") or turn_cwd)
                        if changes:
                            turn_touched = True
                            staged.append(("codex.patch_observed", f"p:{item_id}", it_ts, {"call_id": item_id, "changes": changes}, {"tool_call_id": item_id}))
                    elif ilow == "commandexecution":
                        cmd_str = _command_string(item.get("command"))
                        call_cwd = item.get("cwd") or turn_cwd
                        if _is_within_project(call_cwd, store.project):
                            turn_touched = True
                        elif not session_matches:
                            continue
                        out_str = str(item.get("aggregatedOutput") or item.get("aggregated_output") or "")
                        code = item.get("exitCode") if "exitCode" in item else item.get("exit_code")
                        staged.append((
                            "tool.ended",
                            f"c:{item_id}",
                            it_ts,
                            {"tool_type": "commandExecution", "command": scrub(cmd_str)[:16384], "cwd": call_cwd or str(store.project), "output": scrub(out_str)[:65536], "exit_code": code, "started_at": _iso_from_epoch(c_ms) or it_ts},
                            {"tool_call_id": item_id},
                        ))
                        if any(c['runner']=='pytest' for c in command_checks(cmd_str, out_str, code, cwd=call_cwd, project=store.project)):
                            parsed = parse_pytest_output(out_str)
                            if parsed["outcomes"] or parsed["node_outcomes"]:
                                rid = f"srun_{hashlib.sha256(f'{tid_session}:{item_id}'.encode()).hexdigest()[:24]}"
                                staged.append((
                                    "codex.pytest_observed",
                                    f"py:{item_id}",
                                    it_ts,
                                    {"call_id": item_id, "command": scrub(cmd_str)[:16384], "cwd": call_cwd or str(store.project), "output": scrub(out_str)[:65536], "exit_code": code, "started_at": _iso_from_epoch(c_ms) or it_ts, "ended_at": it_ts, "outcomes": parsed["outcomes"], "node_outcomes": parsed["node_outcomes"]},
                                    {"run_id": rid, "tool_call_id": item_id},
                                ))

                if not turn_touched or not staged:
                    continue

                if not session_emitted:
                    clean_t = clean_user_prompt(str(raw_title or ""))
                    emit_sql(
                        tid_session,
                        "session.started",
                        "session_init",
                        _iso_from_epoch(c_at) or t_start,
                        None,
                        {"title": (clean_t.splitlines()[0][:80] if clean_t else "Codex 会话"), "cwd": str(store.project), "client": "codex_sqlite", "persistent": True},
                    )
                    session_emitted = True

                clean_tid = str(turn_id).replace(":", "-")
                emit_sql(tid_session, "turn.started", f"ts:{clean_tid}", t_start, clean_tid, {"protocol": "sqlite_history"})
                for etype, ukey, ets, epayload, ex_ids in staged:
                    ev = emit_sql(tid_session, etype, ukey, ets, clean_tid, epayload, **ex_ids)
                    if etype == "message.completed" and ev:
                        extract_claims(store, ev)
                if status in ("completed", "failed") and t_end:
                    emit_sql(tid_session, "turn.ended", f"te:{clean_tid}", t_end, clean_tid, {"status": status})
    except sqlite3.Error:
        pass
    finally:
        s_conn.close()
        h_conn.close()
    return ingested


def _sync_pytest_cache(store, saved: dict, existing_ids: set[str]) -> tuple[int, bool]:
    """Tier-3 universal fallback: observe `.pytest_cache/v/cache/nodeids` + `lastfailed` if an un-instrumented pytest ran."""
    nodeids_file = store.project / ".pytest_cache" / "v" / "cache" / "nodeids"
    lastfailed_file = store.project / ".pytest_cache" / "v" / "cache" / "lastfailed"
    if not nodeids_file.is_file():
        return 0, False
    try:
        n_stat = nodeids_file.stat()
        lf_stat = lastfailed_file.stat() if lastfailed_file.is_file() else None
    except OSError:
        return 0, False

    run_mtime_ns = max(n_stat.st_mtime_ns, lf_stat.st_mtime_ns if lf_stat else 0)
    prev_ns = saved.get("pytest_cache_mtime_ns", 0)
    if run_mtime_ns <= prev_ns:
        return 0, False

    saved["pytest_cache_mtime_ns"] = run_mtime_ns
    run_sec = run_mtime_ns / 1e9

    # Check if Tier 1 (`run.started`) or Tier 2 (`codex.pytest_observed`) already captured a run near this timestamp
    with store.connection() as db:
        rows = db.execute(
            "SELECT timestamp, json_extract(raw, '$.observed_at') FROM events "
            "WHERE event_type IN ('run.started', 'run.ended', 'codex.pytest_observed', 'history.pytest_result')"
        ).fetchall()
    for r_ts, r_obs in rows:
        t = _epoch_sec(r_ts or r_obs)
        if t and abs(t - run_sec) <= 30.0:
            return 0, True

    try:
        nodeids = json.loads(nodeids_file.read_text(encoding="utf-8"))
        lastfailed = json.loads(lastfailed_file.read_text(encoding="utf-8")) if lf_stat else {}
    except (OSError, json.JSONDecodeError):
        return 0, True

    if not isinstance(nodeids, list) or not nodeids:
        return 0, True
    failed_set = {str(k).replace("\\", "/").lstrip("./") for k, v in (lastfailed.items() if isinstance(lastfailed, dict) else ()) if v}
    node_outcomes = {}
    passed = 0
    failed = 0
    for raw_nid in nodeids:
        nid = str(raw_nid).replace("\\", "/").lstrip("./")
        if nid in failed_set:
            node_outcomes[nid] = "failed"
            failed += 1
        else:
            node_outcomes[nid] = "passed"
            passed += 1

    outcomes = {}
    if passed:
        outcomes["passed"] = passed
    if failed:
        outcomes["failed"] = failed

    ts_iso = datetime.fromtimestamp(run_sec, timezone.utc).isoformat().replace("+00:00", "Z")
    digest = hashlib.sha256(f"pycache:{run_mtime_ns}:{len(nodeids)}".encode("utf-8")).hexdigest()[:32]
    eid = f"csync_pycache_{digest}"
    if eid in existing_ids:
        return 0, True
    existing_ids.add(eid)
    rid = f"cacherun_{digest[:20]}"
    store.emit(
        "codex.pytest_observed",
        {
            "call_id": f"pytest_cache_{run_mtime_ns}",
            "command": "pytest (.pytest_cache observed)",
            "cwd": str(store.project),
            "output": f"{passed} passed" + (f", {failed} failed" if failed else ""),
            "exit_code": 1 if failed else 0,
            "started_at": ts_iso,
            "ended_at": ts_iso,
            "outcomes": outcomes,
            "node_outcomes": node_outcomes,
        },
        source="pytest_cache_sync",
        event_id=eid,
        timestamp=ts_iso,
        run_id=rid,
    )
    return 1, True


def _backfill_missing_claims(store) -> int:
    """Ensure any imported assistant `message.completed` (e.g. legacy desktop_* events) has its claims extracted."""
    messages = store.events(event_type="message.completed")
    if not messages:
        return 0
    existing_claims = store.events(event_type="claim.extracted")
    claimed_msg_ids = {e["payload"].get("message_id") for e in existing_claims}
    added = 0
    for msg in messages:
        p = msg.get("payload") or {}
        mid = p.get("message_id")
        txt = p.get("text") or ""
        if p.get("role") == "assistant" and mid and mid not in claimed_msg_ids and CLAIM.search(txt):
            added += len(extract_claims(store, msg))
            claimed_msg_ids.add(mid)
    return added


def _pending_session_files(store, home):
    """Metadata-only estimate; unknown cross-workspace sessions are conservatively included."""
    state=store.state / "codex_sync.json"
    try:
        saved=json.loads(state.read_text(encoding="utf-8")).get("files", {})
    except (OSError, ValueError):
        saved={}
    pending=[]
    for path in _iter_session_files(home) or ():
        try:
            size=path.stat().st_size
        except OSError:
            continue
        entry=saved.get(str(path.resolve()), {})
        offset=int((entry.get("cursor") or {}).get("offset", 0)) if entry.get("schema_v")==5 and entry.get("parser_version")==6 else 0
        pending.append((path, size-offset if 0<=offset<=size else size))
    return pending


def estimate_pending_codex_bytes(store, codex_home: Path | None = None) -> int:
    return sum(size for _, size in _pending_session_files(store, codex_home or default_codex_home()))


def sync_workspace_sessions(store, codex_home: Path | None = None, *,
                            on_progress: Callable[[int, int], None] | None = None,
                            on_scan_progress: Callable[[int, int], None] | None = None,
                            scan_files: bool = True) -> dict:
    """Scan workspace files and incrementally ingest Codex JSONLs, SQLite history, and pytest cache."""
    home = codex_home or default_codex_home()
    if scan_files:
        scan(store, on_progress=on_scan_progress)

    sync_file = store.state / "codex_sync.json"
    saved = json.loads(sync_file.read_text(encoding="utf-8")) if sync_file.exists() else {"files": {}}
    file_states = saved.setdefault("files", {})

    with store.connection() as db:
        existing_ids = {r[0] for r in db.execute("SELECT event_id FROM events WHERE event_id LIKE 'csync_%'")}

    ingested = 0
    dirty = False
    synced_session_ids: set[str] = set()

    pending=_pending_session_files(store, home)
    total_bytes=sum(size for _,size in pending)
    done_bytes=0
    if on_progress:
        on_progress(0,total_bytes)
    for jsonl_path, pending_bytes in pending:
        path_key = str(jsonl_path.resolve())
        st_entry = file_states.get(path_key)
        try:
            fstat = jsonl_path.stat()
        except OSError:
            continue

        meta = peek_session_meta(jsonl_path)
        if not meta:
            continue
        session_cwd = meta.get("cwd") or meta.get("raw_cwd") or ""
        session_matches_root = _norm_dir(session_cwd) == _norm_dir(store.project)
        if session_matches_root:
            synced_session_ids.add(meta["session_id"])

        # Replay older cursors whose context cwd alone could mark a turn as matched.
        if st_entry and st_entry.get("size") == fstat.st_size and st_entry.get("mtime_ns") == fstat.st_mtime_ns and st_entry.get("schema_v") == 5 and st_entry.get("parser_version") == 6:
            continue

        prior_cursor = st_entry.get("cursor") if st_entry and st_entry.get("schema_v") == 5 and st_entry.get("parser_version") == 6 else None
        if prior_cursor and fstat.st_size < prior_cursor.get("offset", 0):
            prior_cursor = None

        try:
            with jsonl_path.open("rb") as raw_handle:
                start_offset = prior_cursor.get("offset", 0) if prior_cursor else 0
                raw_handle.seek(start_offset)
                chunk = raw_handle.read()
        except OSError:
            continue

        last_nl = chunk.rfind(b"\n")
        if last_nl < 0:
            continue
        complete_bytes = chunk[: last_nl + 1]
        self = _SessionSyncCursor(meta["session_id"], str(session_cwd), session_matches_root, prior_cursor)
        self.offset += len(complete_bytes)
        dirty = True

        # Buffer events per turn when session_matches_root is False so we only emit turns that actually touch store.project
        turn_buffers: dict[str, list[tuple[str, str, str | None, dict, dict]]] = defaultdict(
            list, (prior_cursor or {}).get("turn_buffers") or {}
        )
        matched_turns: set[str] = set()

        def emit_now(event_type: str, key: str, ts_val: str | None, turn_id: str | None, payload: dict, **extra_ids):
            nonlocal ingested
            if not self.session_emitted:
                s_digest = hashlib.sha256(f"{self.session_id}:session_init:session.started".encode("utf-8")).hexdigest()[:36]
                s_eid = f"csync_{s_digest}"
                if s_eid not in existing_ids:
                    existing_ids.add(s_eid)
                    store.emit(
                        "session.started",
                        {
                            "title": meta["title"],
                            "cwd": str(store.project),
                            "client": "codex",
                            "persistent": True,
                            "source_path": path_key,
                        },
                        source="codex_session_sync",
                        event_id=s_eid,
                        timestamp=meta["started_at"] or ts_val or utcnow(),
                        session_id=self.session_id,
                        turn_id=None,
                    )
                    ingested += 1
                self.session_emitted = True
                synced_session_ids.add(self.session_id)

            digest = hashlib.sha256(f"{self.session_id}:{key}:{event_type}".encode("utf-8")).hexdigest()[:36]
            eid = f"csync_{digest}"
            if eid in existing_ids:
                return None
            existing_ids.add(eid)
            ev = store.emit(
                event_type,
                payload,
                source="codex_session_sync",
                event_id=eid,
                timestamp=ts_val or utcnow(),
                session_id=self.session_id,
                turn_id=turn_id,
                **extra_ids,
            )
            ingested += 1
            if event_type == "message.completed" and ev:
                extract_claims(store, ev)
            return ev

        def stage_or_emit(event_type: str, key: str, ts_val: str | None, turn_id: str, payload: dict, **extra_ids):
            if self.session_matches_root or self.turn_matched or turn_id in matched_turns:
                if turn_id in turn_buffers:
                    for b_et, b_key, b_ts, b_pay, b_ex in turn_buffers.pop(turn_id):
                        emit_now(b_et, b_key, b_ts, turn_id, b_pay, **b_ex)
                emit_now(event_type, key, ts_val, turn_id, payload, **extra_ids)
            else:
                turn_buffers[turn_id].append((event_type, key, ts_val, payload, extra_ids))

        def mark_turn_matched(turn_id: str):
            self.turn_matched = True
            matched_turns.add(turn_id)
            if turn_id in turn_buffers:
                for b_et, b_key, b_ts, b_pay, b_ex in turn_buffers.pop(turn_id):
                    emit_now(b_et, b_key, b_ts, turn_id, b_pay, **b_ex)

        parsed_bytes=0
        last_report=0
        for raw_line in complete_bytes.splitlines(keepends=True):
            parsed_bytes+=len(raw_line)
            if on_progress and parsed_bytes-last_report>=65536:
                on_progress(min(total_bytes,done_bytes+parsed_bytes),total_bytes)
                last_report=parsed_bytes
            self.line_no += 1
            line_str = raw_line.decode("utf-8", errors="replace").strip()
            if not line_str:
                continue
            try:
                rec = json.loads(line_str)
            except json.JSONDecodeError:
                continue
            if not isinstance(rec, dict):
                continue

            ts = rec.get("timestamp")
            rtype = rec.get("type")
            payload = rec.get("payload") if isinstance(rec.get("payload"), dict) else {}

            def ensure_turn(explicit_id: str | None = None, force_new: bool = False) -> str:
                if explicit_id:
                    clean_tid = str(explicit_id).replace(":", "-")
                    if clean_tid != self.current_turn:
                        self.current_turn = clean_tid
                        self.turn_matched = self.session_matches_root
                        self.last_agent_hash = None
                    return clean_tid
                if force_new or not self.current_turn:
                    self.turn_counter += 1
                    self.current_turn = f"{self.session_id}-t{self.turn_counter}"
                    self.turn_matched = self.session_matches_root
                    self.last_agent_hash = None
                return self.current_turn

            def handle_user_text(raw_txt: str, explicit_tid: str | None = None):
                cleaned = clean_user_prompt(raw_txt)
                if not cleaned:
                    return
                uhash = hashlib.sha256(cleaned.encode("utf-8")).hexdigest()[:16]
                if uhash == self.last_user_hash:
                    return
                tid = ensure_turn(explicit_tid, force_new=not explicit_tid)
                self.last_user_hash = uhash
                stage_or_emit("turn.started", f"tstart:{tid}", ts, tid, {"protocol": "rollout"})
                stage_or_emit(
                    "message.received",
                    f"user:{tid}:{uhash}",
                    ts,
                    tid,
                    {"message_id": f"msg_u_{uhash}_{self.line_no}", "role": "user", "text": scrub(cleaned)},
                )

            def handle_agent_text(raw_txt: str, phase: str | None = None, explicit_tid: str | None = None):
                txt = (raw_txt or "").strip()
                if not txt or phase == "commentary":
                    return
                ahash = hashlib.sha256(txt.encode("utf-8")).hexdigest()[:16]
                if ahash == self.last_agent_hash:
                    return
                tid = ensure_turn(explicit_tid)
                self.last_agent_hash = ahash
                stage_or_emit(
                    "message.completed",
                    f"agent:{tid}:{ahash}",
                    ts,
                    tid,
                    {
                        "message_id": f"msg_a_{ahash}_{self.line_no}",
                        "role": "assistant",
                        "text": scrub(txt),
                        "source_line": self.line_no,
                        "source_file": jsonl_path.name,
                    },
                )

            def handle_patch(call_id: str, patch_str: str, call_cwd: str | None, explicit_tid: str | None = None):
                tid = ensure_turn(explicit_tid)
                changes = parse_apply_patch(patch_str, store.project, call_cwd or self.turn_cwd)
                valid_changes = [c for c in changes if allowed(store, c["path"])]
                if valid_changes:
                    mark_turn_matched(tid)
                    stage_or_emit(
                        "codex.patch_observed",
                        f"patch:{call_id}",
                        ts,
                        tid,
                        {"call_id": call_id, "changes": valid_changes},
                        tool_call_id=call_id,
                    )

            def handle_command_result(
                call_id: str,
                cmd_str: str,
                call_cwd: str | None,
                out_str: str,
                exit_code: int | None,
                started_ts: str | None,
                explicit_tid: str | None = None,
            ):
                tid = ensure_turn(explicit_tid)
                eff_cwd = call_cwd or self.turn_cwd
                if _is_within_project(eff_cwd, store.project):
                    mark_turn_matched(tid)
                elif not self.session_matches_root:
                    # Command ran specifically in a different project outside store.project
                    return
                clean_cmd = scrub(cmd_str)[:16384]
                clean_out = scrub(out_str)[:65536]
                stage_or_emit(
                    "tool.ended",
                    f"cmd:{call_id}",
                    ts,
                    tid,
                    {
                        "tool_type": "commandExecution",
                        "command": clean_cmd,
                        "cwd": eff_cwd or str(store.project),
                        "output": clean_out,
                        "exit_code": exit_code,
                        "started_at": started_ts or ts,
                    },
                    tool_call_id=call_id,
                )
                if any(c['runner']=='pytest' for c in command_checks(cmd_str, out_str, exit_code, cwd=eff_cwd, project=store.project)):
                    parsed = parse_pytest_output(out_str)
                    if parsed["outcomes"] or parsed["node_outcomes"]:
                        run_id = f"crun_{hashlib.sha256(f'{self.session_id}:{call_id}'.encode()).hexdigest()[:24]}"
                        stage_or_emit(
                            "codex.pytest_observed",
                            f"pytest:{call_id}",
                            ts,
                            tid,
                            {
                                "call_id": call_id,
                                "command": clean_cmd,
                                "cwd": eff_cwd or str(store.project),
                                "output": clean_out,
                                "exit_code": exit_code,
                                "started_at": started_ts or ts,
                                "ended_at": ts,
                                "outcomes": parsed["outcomes"],
                                "node_outcomes": parsed["node_outcomes"],
                            },
                            run_id=run_id,
                            tool_call_id=call_id,
                        )

            def handle_orchestrated(meta, raw_output):
                receipts = meta.get("receipts", []) + result_envelopes(raw_output)
                calls = meta.get("calls", [])
                cell = waiting_cell(raw_output)
                if cell and len(receipts) < len(calls):
                    self.pending_calls["cell:" + cell] = {**meta, "receipts": receipts}
                    return
                if len(receipts) != len(calls):
                    # Preserve a visible gap rather than guessing which child's
                    # output belongs to a command in a concurrent script.
                    return
                for index, (call, result) in enumerate(zip(calls, receipts)):
                    child = call
                    if call["method"] == "write_stdin":
                        child = self.pending_calls.pop("process:" + str(call["session_id"]), None)
                        if not child:
                            continue
                    else:
                        child = {**call, "child_id": meta["call_id"] + ":child:" + str(index), "ts": meta.get("ts"), "tid": meta.get("tid") or self.current_turn}
                    if result.get("session_id") is not None and result.get("exit_code") is None:
                        self.pending_calls["process:" + str(result["session_id"])] = {**child, "output": child.get("output", "") + result["output"]}
                        continue
                    handle_command_result(child["child_id"], child["cmd"], child.get("workdir") or child.get("cwd"),
                                          child.get("output", "") + result["output"], result.get("exit_code"), child.get("ts"), child.get("tid"))

            # Dispatch across Codex 0.4x - 0.173+ JSONL formats
            if rtype == "turn_context":
                if payload.get("cwd"):
                    self.turn_cwd = payload["cwd"]
                if payload.get("turn_id"):
                    tid = ensure_turn(payload["turn_id"])
            elif rtype == "turn.started":
                ensure_turn(rec.get("turn_id"), force_new=not rec.get("turn_id"))
            elif rtype in ("turn.completed", "turn.failed"):
                tid = ensure_turn(rec.get("turn_id"))
                stage_or_emit("turn.ended", f"tend:{tid}", ts, tid, {"status": "completed" if rtype == "turn.completed" else "failed"})
            elif rtype == "event_msg":
                sub = payload.get("type")
                ev_tid = payload.get("turn_id")
                if sub in ("task_started", "turn_started"):
                    ensure_turn(ev_tid, force_new=not ev_tid)
                elif sub == "user_message":
                    handle_user_text(str(payload.get("message") or ""), ev_tid)
                elif sub == "agent_message":
                    handle_agent_text(str(payload.get("message") or ""), payload.get("phase"), ev_tid)
                elif sub in ("task_complete", "turn_complete"):
                    tid = ensure_turn(ev_tid)
                    if payload.get("last_agent_message"):
                        handle_agent_text(str(payload["last_agent_message"]), "final_answer", tid)
                    stage_or_emit("turn.ended", f"tend:{tid}", ts, tid, {"status": "completed"})
                elif sub == "exec_command_end":
                    cid = payload.get("call_id") or f"line_{self.line_no}"
                    cmd = _command_string(payload.get("command"))
                    out = str(payload.get("aggregated_output") or ((payload.get("stdout") or "") + "\n" + (payload.get("stderr") or ""))).strip()
                    if cid not in self.pending_calls:
                        handle_command_result(cid, cmd, payload.get("cwd"), out, payload.get("exit_code"), ts, ev_tid)
                elif sub == "item_completed":
                    # Codex 0.172+ / 0.173+ structured rollout events!
                    item = payload.get("item") if isinstance(payload.get("item"), dict) else {}
                    icat = str(item.get("type") or "").lower()
                    iid = str(item.get("id") or f"item_{self.line_no}")
                    if icat == "usermessage":
                        txt = item.get("text") or _extract_content_text(item.get("content"))
                        handle_user_text(str(txt or ""), ev_tid)
                    elif icat == "agentmessage":
                        txt = item.get("text") or _extract_content_text(item.get("content"))
                        handle_agent_text(str(txt or ""), item.get("phase"), ev_tid)
                    elif icat == "commandexecution":
                        cmd = _command_string(item.get("command"))
                        out = str(item.get("aggregated_output") or item.get("aggregatedOutput") or "")
                        code = item.get("exit_code") if "exit_code" in item else item.get("exitCode")
                        handle_command_result(iid, cmd, item.get("cwd"), out, code, ts, ev_tid)
                    elif icat == "filechange":
                        tid = ensure_turn(ev_tid)
                        changes = _extract_file_change_items(item.get("changes"), store.project, store, item.get("cwd") or self.turn_cwd)
                        if changes:
                            mark_turn_matched(tid)
                            stage_or_emit("codex.patch_observed", f"fc:{iid}", ts, tid, {"call_id": iid, "changes": changes}, tool_call_id=iid)
            elif rtype == "response_item":
                sub = payload.get("type")
                meta_pass = payload.get("internal_chat_message_metadata_passthrough")
                ri_tid = meta_pass.get("turn_id") if isinstance(meta_pass, dict) else None
                if sub == "message":
                    role = payload.get("role")
                    content_txt = _extract_content_text(payload.get("content"))
                    if role == "user":
                        handle_user_text(content_txt, ri_tid)
                    elif role == "assistant":
                        handle_agent_text(content_txt, payload.get("phase"), ri_tid)
                elif sub == "function_call":
                    cid = payload.get("call_id") or f"fc_{self.line_no}"
                    fname = payload.get("name") or ""
                    raw_args = payload.get("arguments") or "{}"
                    try:
                        args = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
                    except json.JSONDecodeError:
                        args = {"raw": str(raw_args)}
                    if not isinstance(args, dict):
                        args = {}
                    if fname == "exec":
                        self.pending_calls[cid] = {"kind": "orchestrated", "calls": literal_calls(raw_args), "call_id": cid, "ts": ts, "tid": ri_tid or self.current_turn}
                    elif fname == "wait":
                        script = self.pending_calls.pop("cell:" + str(args.get("cell_id", "")), None)
                        if script:
                            self.pending_calls[cid] = script
                    elif fname == "apply_patch":
                        patch_body = str(args.get("patch") or args.get("input") or raw_args)
                        self.pending_calls[cid] = {"kind": "patch", "patch": patch_body, "cwd": args.get("workdir") or args.get("cwd"), "ts": ts, "tid": ri_tid}
                    else:
                        cmd_str = _command_string(args.get("command") or args.get("cmd") or "")
                        if "*** Begin Patch" in cmd_str:
                            self.pending_calls[cid] = {"kind": "patch", "patch": cmd_str, "cwd": args.get("workdir") or args.get("cwd"), "ts": ts, "tid": ri_tid}
                        else:
                            self.pending_calls[cid] = {"kind": "cmd", "command": cmd_str, "cwd": args.get("workdir") or args.get("cwd"), "ts": ts, "tid": ri_tid}
                elif sub == "custom_tool_call":
                    cid = payload.get("call_id") or f"ctc_{self.line_no}"
                    fname = payload.get("name") or ""
                    inp = payload.get("input")
                    if fname == "exec" and isinstance(inp, str):
                        self.pending_calls[cid] = {"kind": "orchestrated", "calls": literal_calls(inp), "call_id": cid, "ts": ts, "tid": ri_tid or self.current_turn}
                    elif fname == "wait":
                        try:
                            wait_args = inp if isinstance(inp, dict) else json.loads(inp or "{}")
                        except ValueError:
                            wait_args = {}
                        script = self.pending_calls.pop("cell:" + str(wait_args.get("cell_id", "")), None)
                        if script:
                            self.pending_calls[cid] = script
                    elif fname == "apply_patch" or (isinstance(inp, str) and "*** Begin Patch" in inp):
                        self.pending_calls[cid] = {"kind": "patch", "patch": str(inp or ""), "cwd": None, "ts": ts, "tid": ri_tid}
                    elif fname in ("exec_command", "shell", "bash"):
                        parsed_in = {}
                        if isinstance(inp, dict):
                            parsed_in = inp
                        elif isinstance(inp, str) and inp.strip().startswith("{"):
                            try:
                                parsed_in = json.loads(inp)
                            except json.JSONDecodeError:
                                parsed_in = {}
                        cmd_str = _command_string(parsed_in.get("cmd") or parsed_in.get("command") or inp or "")
                        if cmd_str:
                            self.pending_calls[cid] = {"kind": "cmd", "command": cmd_str, "cwd": parsed_in.get("workdir") or parsed_in.get("cwd"), "ts": ts, "tid": ri_tid}
                elif sub in ("function_call_output", "custom_tool_call_output"):
                    cid = payload.get("call_id") or ""
                    call_meta = self.pending_calls.pop(cid, None)
                    out_txt, exit_code = _unwrap_tool_output(payload.get("output"))
                    if call_meta:
                        use_tid = ri_tid or call_meta.get("tid")
                        if call_meta["kind"] == "orchestrated":
                            handle_orchestrated(call_meta, out_txt)
                        elif call_meta["kind"] == "patch":
                            if exit_code in (None, 0) and "failed" not in out_txt.lower()[:80]:
                                handle_patch(cid, call_meta["patch"], call_meta.get("cwd"), use_tid)
                        elif call_meta["kind"] == "cmd":
                            handle_command_result(cid, call_meta["command"], call_meta.get("cwd"), out_txt, exit_code, call_meta.get("ts"), use_tid)
            elif rtype == "item.completed":
                item = rec.get("item") if isinstance(rec.get("item"), dict) else {}
                icat = str(item.get("type") or "").lower().replace("_", "")
                iid = str(item.get("id") or f"item_{self.line_no}")
                if icat == "usermessage":
                    txt = item.get("text") or _extract_content_text(item.get("content"))
                    handle_user_text(str(txt or ""))
                elif icat == "agentmessage":
                    txt = item.get("text") or _extract_content_text(item.get("content"))
                    handle_agent_text(str(txt or ""), item.get("phase"))
                elif icat == "commandexecution":
                    cmd = _command_string(item.get("command"))
                    out = str(item.get("aggregated_output") or item.get("aggregatedOutput") or "")
                    code = item.get("exit_code") if "exit_code" in item else item.get("exitCode")
                    handle_command_result(iid, cmd, item.get("cwd"), out, code, ts)
                elif icat == "filechange":
                    tid = ensure_turn()
                    changes = _extract_file_change_items(item.get("changes"), store.project, store, item.get("cwd") or self.turn_cwd)
                    if changes:
                        mark_turn_matched(tid)
                        stage_or_emit("codex.patch_observed", f"fc:{iid}", ts, tid, {"call_id": iid, "changes": changes}, tool_call_id=iid)

        done_bytes+=len(chunk)
        if on_progress:
            on_progress(min(done_bytes,total_bytes),total_bytes)
        file_states[path_key] = {
            "schema_v": 5,
            "parser_version": 6,
            "match": session_matches_root or bool(matched_turns),
            "size": fstat.st_size,
            "mtime_ns": fstat.st_mtime_ns,
            "cursor": {
                **self.dump(),
                "turn_buffers": {self.current_turn: turn_buffers[self.current_turn]}
                if self.current_turn in turn_buffers else {},
            },
        }

    # 2. Sync SQLite paginated thread history for any local threads not covered by JSONL
    sql_ingested = _sync_sqlite_threads(store, home, existing_ids, synced_session_ids)
    ingested += sql_ingested

    # 3. Tier-3 universal `.pytest_cache` fallback sync
    cache_ingested, cache_dirty = _sync_pytest_cache(store, saved, existing_ids)
    ingested += cache_ingested
    dirty = dirty or cache_dirty

    # 4. Backfill missing claims on imported messages
    ingested += _backfill_missing_claims(store)

    if dirty:
        publish(sync_file, encode(saved).encode("utf-8"))
    with store.connection() as db:
        seq = db.execute("SELECT coalesce(max(sequence), 0) FROM events").fetchone()[0]
    if on_progress:
        on_progress(total_bytes,total_bytes)
    return {"ingested": ingested, "as_of_sequence": seq}


# Public alias retained alongside the existing workspace-oriented API.
sync_codex_sessions = sync_workspace_sessions
