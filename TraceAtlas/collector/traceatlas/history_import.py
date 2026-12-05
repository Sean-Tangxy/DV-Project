"""Import Codex Desktop exported chat JSON into TraceAtlas Store with full claim & pytest extraction."""
from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
import re

from .codex_client import extract_claims, scrub
from .codex_sessions import PYTEST_CMD_RE, clean_user_prompt, parse_pytest_output
from .files import allowed


def _relative_to_project(root: Path, raw_value: str | None) -> str | None:
    if not isinstance(raw_value, str) or not raw_value.strip():
        return None
    val = raw_value.strip()
    if re.match(r"^/[A-Za-z]:[\\/]", val):
        val = val[1:]
    if val.startswith("\\\\?\\"):
        val = val[4:]
    p = Path(val)
    try:
        resolved = p.resolve() if p.is_absolute() else (root / p).resolve()
        rel = resolved.relative_to(root).as_posix()
        return rel
    except (OSError, ValueError):
        return None


def _iso_stamp(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        secs = value / 1000.0 if value > 1e11 else float(value)
        return datetime.fromtimestamp(secs, timezone.utc).isoformat().replace("+00:00", "Z")
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def import_desktop_chat(store, document: dict) -> dict:
    """Import a Codex Desktop chat JSON export and align its turns, patches, pytest runs, and claims."""
    if not isinstance(document, dict):
        raise ValueError("无效的聊天记录 JSON 格式。")
    thread = document.get("thread") if isinstance(document.get("thread"), dict) else document
    source_id = str(thread.get("id") or thread.get("threadId") or thread.get("conversationId") or "").strip()
    if not source_id:
        raise ValueError("未找到会话 ID，请选择有效的 Codex 聊天导出 JSON。")

    root = store.project.resolve()
    session_id = source_id if source_id.startswith("desktop_") else f"desktop_{source_id}"
    turns = document.get("turns") or thread.get("turns") or []
    if not isinstance(turns, list):
        raise ValueError("聊天记录中缺少 turns 列表。")
    if (document.get("page") or {}).get("order") == "newest_first":
        turns = list(reversed(turns))

    thread_cwd_rel = _relative_to_project(root, thread.get("cwd"))
    thread_matches_root = thread_cwd_rel is not None

    plans: list[tuple[str, str | None, str, str | None, dict, dict]] = []
    matched_turn_count = 0

    for t_idx, turn in enumerate(turns, start=1):
        if not isinstance(turn, dict):
            continue
        raw_tid = str(turn.get("id") or turn.get("turnId") or f"t{t_idx}")
        turn_id = raw_tid if raw_tid.startswith("desktop_") else f"desktop_{raw_tid}"
        start_ts = _iso_stamp(turn.get("startedAt") or turn.get("createdAt"))
        end_ts = _iso_stamp(turn.get("completedAt") or turn.get("updatedAt")) or start_ts

        turn_plans: list[tuple[str, str | None, str, str | None, dict, dict]] = []
        turn_touched_project = thread_matches_root

        if start_ts:
            turn_plans.append(("turn.started", turn_id, f"{raw_tid}:start", start_ts, {"protocol": "desktop_import"}, {}))

        for i_idx, item in enumerate(turn.get("items") or ()):
            if not isinstance(item, dict):
                continue
            item_id = str(item.get("id") or f"{raw_tid}_item_{i_idx}")
            kind = str(item.get("type") or "")
            kind_low = kind.lower()

            if kind_low == "usermessage":
                parts = item.get("content") or []
                if isinstance(parts, list):
                    body = "\n".join(
                        str(part.get("text") or "")
                        for part in parts
                        if isinstance(part, dict) and str(part.get("type") or "").lower() in ("text", "input_text")
                    )
                else:
                    body = str(item.get("text") or "")
                body = clean_user_prompt(body)
                if str(root).lower() in body.lower() or root.name.lower() in body.lower():
                    turn_touched_project = True
                if body:
                    turn_plans.append((
                        "message.received",
                        turn_id,
                        item_id,
                        start_ts,
                        {"message_id": item_id, "role": "user", "text": scrub(body)},
                        {},
                    ))

            elif kind_low == "agentmessage" and item.get("phase") != "commentary":
                body = str(item.get("text") or "")
                if not body and isinstance(item.get("content"), list):
                    body = "\n".join(
                        str(part.get("text") or "")
                        for part in item["content"]
                        if isinstance(part, dict) and str(part.get("text") or "")
                    )
                body = body.strip()
                if body:
                    turn_plans.append((
                        "message.completed",
                        turn_id,
                        item_id,
                        end_ts,
                        {"message_id": item_id, "role": "assistant", "text": scrub(body)},
                        {},
                    ))

            elif kind_low == "filechange" and item.get("status", "completed") == "completed":
                raw_changes = item.get("changes") or []
                norm_changes = []
                if isinstance(raw_changes, dict):
                    iterable = [
                        {"path": k, "kind": v.get("type", "update"), "diff": v.get("unified_diff") or v.get("diff") or ""}
                        for k, v in raw_changes.items()
                        if isinstance(v, dict)
                    ]
                elif isinstance(raw_changes, list):
                    iterable = raw_changes
                else:
                    iterable = []

                for ch in iterable:
                    if not isinstance(ch, dict):
                        continue
                    rel = _relative_to_project(root, ch.get("path"))
                    if not rel or rel == "." or not allowed(store, rel):
                        continue
                    turn_touched_project = True
                    k_obj = ch.get("kind")
                    op = k_obj.get("type") if isinstance(k_obj, dict) else str(k_obj or "update")
                    d_obj = ch.get("diff")
                    patch = d_obj.get("text", "") if isinstance(d_obj, dict) else str(d_obj or "")
                    norm_changes.append({"path": rel, "action": op, "diff": patch})

                if norm_changes:
                    turn_plans.append((
                        "codex.patch_observed",
                        turn_id,
                        f"{item_id}:patch",
                        end_ts or start_ts,
                        {"call_id": item_id, "changes": norm_changes},
                        {"tool_call_id": item_id},
                    ))

            elif kind_low == "commandexecution":
                cmd_raw = item.get("command")
                cmd_str = " ".join(str(x) for x in cmd_raw) if isinstance(cmd_raw, list) else str(cmd_raw or "")
                cwd_rel = _relative_to_project(root, item.get("cwd"))
                if cwd_rel is not None or str(root).lower() in cmd_str.lower():
                    turn_touched_project = True
                if not turn_touched_project:
                    continue
                out_obj = item.get("output")
                if isinstance(out_obj, dict):
                    out_str = str(out_obj.get("text") or out_obj.get("stdout") or "")
                else:
                    out_str = str(item.get("aggregatedOutput") or item.get("aggregated_output") or out_obj or "")
                exit_code = item.get("exitCode") if "exitCode" in item else item.get("exit_code")
                turn_plans.append((
                    "tool.ended",
                    turn_id,
                    f"{item_id}:cmd",
                    end_ts or start_ts,
                    {
                        "tool_type": "commandExecution",
                        "command": scrub(cmd_str)[:16384],
                        "cwd": item.get("cwd") or str(root),
                        "output": scrub(out_str)[:65536],
                        "exit_code": exit_code,
                        "started_at": start_ts or end_ts,
                    },
                    {"tool_call_id": item_id},
                ))
                if PYTEST_CMD_RE.search(cmd_str):
                    parsed = parse_pytest_output(out_str)
                    if parsed["outcomes"] or parsed["node_outcomes"]:
                        rid = f"drun_{sha256(f'{session_id}:{item_id}'.encode()).hexdigest()[:24]}"
                        turn_plans.append((
                            "codex.pytest_observed",
                            turn_id,
                            f"{item_id}:pytest",
                            end_ts or start_ts,
                            {
                                "call_id": item_id,
                                "command": scrub(cmd_str)[:16384],
                                "cwd": item.get("cwd") or str(root),
                                "output": scrub(out_str)[:65536],
                                "exit_code": exit_code,
                                "started_at": start_ts or end_ts,
                                "ended_at": end_ts or start_ts,
                                "outcomes": parsed["outcomes"],
                                "node_outcomes": parsed["node_outcomes"],
                            },
                            {"run_id": rid, "tool_call_id": item_id},
                        ))

        if end_ts:
            turn_plans.append(("turn.ended", turn_id, f"{raw_tid}:end", end_ts, {"status": "completed"}, {}))

        # Keep turns if the thread or turn matched project, OR if user explicitly imported a chat without cwd paths
        if turn_touched_project or not thread.get("cwd"):
            if any(ev_t in ("message.received", "message.completed", "codex.patch_observed", "codex.pytest_observed") for ev_t, *_ in turn_plans):
                matched_turn_count += 1
                plans.extend(turn_plans)

    if not plans:
        raise ValueError("该聊天记录中没有找到可导入的对话轮次或与当前项目相关的操作。")

    created_ts = _iso_stamp(thread.get("createdAt")) or next((t for _, _, _, t, _, _ in plans if t), None)
    plans.insert(
        0,
        (
            "session.started",
            None,
            source_id,
            created_ts,
            {
                "title": thread.get("title") or "桌面导入会话",
                "client": "codex_desktop_import",
                "historical": True,
                "persistent": True,
            },
            {},
        ),
    )

    with store.connection() as db:
        existing = {row[0] for row in db.execute("SELECT event_id FROM events WHERE session_id=?", (session_id,))}

    inserted = 0
    for event_type, turn_id, item_id, ts, payload, extra_ids in plans:
        token = sha256(f"{source_id}\0{turn_id}\0{item_id}\0{event_type}".encode("utf-8")).hexdigest()[:40]
        event_id = f"desktop_{token}"
        if event_id in existing:
            continue
        existing.add(event_id)
        ev = store.emit(
            event_type,
            dict(payload, source_item_id=item_id, source_thread_id=source_id),
            source="codex_desktop_import",
            event_id=event_id,
            session_id=session_id,
            turn_id=turn_id,
            timestamp=ts,
            provenance={"kind": "historical", "completeness": "partial", "evidence_ids": []},
            **extra_ids,
        )
        inserted += 1
        if event_type == "message.completed" and ev:
            extract_claims(store, ev)

    return {"session_id": session_id, "turns": matched_turn_count, "imported": inserted, "total": len(plans)}
