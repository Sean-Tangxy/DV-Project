"""Codex lifecycle hook receiver (`python -m traceatlas hook`)."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys

from .codex_client import extract_claims, scrub
from .codex_sessions import PYTEST_CMD_RE, clean_user_prompt, parse_apply_patch, parse_pytest_output
from .files import allowed, scan
from .store import Store, utcnow


def find_project_store(start_dir: Path) -> Store | None:
    cur = start_dir.resolve()
    for folder in (cur, *cur.parents):
        state = folder / ".traceatlas"
        if (state / "events.sqlite3").is_file() or (state / "capture.json").is_file():
            try:
                return Store(folder, state)
            except Exception:
                return None
    return None


def handle_hook_stdin(explicit_project: Path | None = None, explicit_state: Path | None = None) -> int:
    """Read one Codex Hook JSON payload from stdin, record observed events, and print `{}`."""
    raw = sys.stdin.read()
    if not raw or not raw.strip():
        sys.stdout.write("{}\n")
        return 0
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        sys.stdout.write("{}\n")
        return 0
    if not isinstance(data, dict):
        sys.stdout.write("{}\n")
        return 0

    cwd_str = data.get("cwd") or data.get("workdir")
    base_dir = Path(cwd_str).resolve() if cwd_str and Path(cwd_str).is_dir() else Path.cwd()
    if explicit_project:
        root = explicit_project.resolve()
        state = explicit_state.resolve() if explicit_state else (root / ".traceatlas")
        store = Store(root, state) if state.is_dir() else None
    else:
        store = find_project_store(base_dir)

    if store is None:
        sys.stdout.write("{}\n")
        return 0

    event_name = str(data.get("hook_event_name") or data.get("event") or "")
    session_id = str(data.get("session_id") or data.get("thread_id") or "hook_session")
    turn_id = str(data.get("turn_id") or "") or None
    ts = data.get("timestamp") or utcnow()

    def emit_hook(etype: str, uniq: str, payload: dict, **extra):
        digest = hashlib.sha256(f"{session_id}:{turn_id}:{uniq}:{etype}".encode("utf-8")).hexdigest()[:36]
        eid = f"chook_{digest}"
        with store.connection() as db:
            if db.execute("SELECT 1 FROM events WHERE event_id=?", (eid,)).fetchone():
                return None
        return store.emit(
            etype,
            payload,
            source="codex_hook",
            event_id=eid,
            timestamp=ts,
            session_id=session_id,
            turn_id=turn_id,
            **extra,
        )

    try:
        if event_name == "SessionStart":
            emit_hook("session.started", "start", {"title": data.get("title") or "Codex 会话", "cwd": str(store.project), "client": "codex_hook", "persistent": True})
        elif event_name == "UserPromptSubmit":
            prompt = clean_user_prompt(str(data.get("prompt") or data.get("user_prompt") or ""))
            if prompt:
                phash = hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:16]
                if not turn_id:
                    turn_id = f"{session_id}-u-{phash[:8]}"
                emit_hook("turn.started", f"tstart:{phash}", {"protocol": "UserPromptSubmit"})
                emit_hook("message.received", f"prompt:{phash}", {"message_id": f"msg_hu_{phash}", "role": "user", "text": scrub(prompt)})
        elif event_name == "PostToolUse":
            scan(store)
            tool_name = str(data.get("tool_name") or data.get("tool") or "")
            tool_input = data.get("tool_input") if isinstance(data.get("tool_input"), dict) else {}
            tool_resp = data.get("tool_response")
            call_id = str(data.get("tool_use_id") or data.get("call_id") or hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16])
            if tool_name in ("Bash", "shell", "exec_command", "commandExecution"):
                cmd_str = str(tool_input.get("command") or tool_input.get("cmd") or "")
                out_str = json.dumps(tool_resp, ensure_ascii=False) if isinstance(tool_resp, dict) else str(tool_resp or "")
                if isinstance(tool_resp, dict):
                    out_str = str(tool_resp.get("stdout") or tool_resp.get("output") or "") + ("\n" + str(tool_resp["stderr"]) if tool_resp.get("stderr") else "")
                exit_code = tool_resp.get("exit_code") if isinstance(tool_resp, dict) else None
                emit_hook(
                    "tool.ended",
                    f"cmd:{call_id}",
                    {"tool_type": "commandExecution", "command": scrub(cmd_str)[:16384], "cwd": str(base_dir), "output": scrub(out_str)[:65536], "exit_code": exit_code},
                    tool_call_id=call_id,
                )
                if PYTEST_CMD_RE.search(cmd_str):
                    parsed = parse_pytest_output(out_str)
                    if parsed["outcomes"] or parsed["node_outcomes"]:
                        rid = f"hrun_{hashlib.sha256(f'{session_id}:{call_id}'.encode()).hexdigest()[:24]}"
                        emit_hook(
                            "codex.pytest_observed",
                            f"pytest:{call_id}",
                            {"call_id": call_id, "command": scrub(cmd_str)[:16384], "cwd": str(base_dir), "output": scrub(out_str)[:65536], "exit_code": exit_code, "outcomes": parsed["outcomes"], "node_outcomes": parsed["node_outcomes"]},
                            run_id=rid,
                            tool_call_id=call_id,
                        )
            elif tool_name == "apply_patch":
                patch_txt = str(tool_input.get("patch") or tool_input.get("input") or "")
                changes = [c for c in parse_apply_patch(patch_txt, store.project, str(base_dir)) if allowed(store, c["path"])]
                if changes:
                    emit_hook("codex.patch_observed", f"patch:{call_id}", {"call_id": call_id, "changes": changes}, tool_call_id=call_id)
        elif event_name == "Stop":
            scan(store)
            reply = str(data.get("last_assistant_message") or data.get("assistant_message") or data.get("response") or "").strip()
            if reply:
                rhash = hashlib.sha256(reply.encode("utf-8")).hexdigest()[:16]
                msg = emit_hook("message.completed", f"reply:{rhash}", {"message_id": f"msg_ha_{rhash}", "role": "assistant", "text": scrub(reply)})
                if msg:
                    extract_claims(store, msg)
            emit_hook("turn.ended", f"tend:{turn_id or 'stop'}", {"status": "completed"})
    except Exception:
        pass

    sys.stdout.write("{}\n")
    return 0
