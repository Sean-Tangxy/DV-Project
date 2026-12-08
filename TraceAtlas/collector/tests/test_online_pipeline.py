import json
import sqlite3
from pathlib import Path

import pytest

from traceatlas.bundle_adapter import build_group3_bundle
from traceatlas.codex_sessions import discover_codex_sidebar_projects, discover_codex_workspaces, sync_workspace_sessions
from traceatlas.depth import classify_test_ast
from traceatlas.ui_server import WorkspaceHub


def test_sidebar_project_order_and_registered_folders(tmp_path):
    home = tmp_path / ".codex"
    sessions = home / "sessions"
    sessions.mkdir(parents=True)
    roots = [tmp_path / name for name in ("first", "second", "third", "manual", "other")]
    for root in roots:
        root.mkdir()
    with sqlite3.connect(home / "state_5.sqlite") as db:
        db.executescript(
            "CREATE TABLE projects (id TEXT, name TEXT, position INTEGER);"
            "CREATE TABLE project_roots (project_id TEXT, position INTEGER, path TEXT);"
        )
        db.executemany("INSERT INTO projects VALUES (?, ?, ?)", [("b", "Second", 2), ("a", "First", 1)])
        db.executemany("INSERT INTO project_roots VALUES (?, ?, ?)", [
            ("b", 0, str(roots[2])), ("a", 1, str(roots[1])),
            ("a", 0, "\\\\?\\" + str(roots[0])), ("a", 2, str(tmp_path / "missing")),
        ])
    for i, root in enumerate((roots[1], roots[4], roots[1] / "nested")):
        root.mkdir(exist_ok=True)
        (sessions / f"{i}.jsonl").write_text(json.dumps({
            "type": "session_meta", "payload": {"id": f"s{i}", "cwd": str(root)},
        }) + "\n", encoding="utf-8")
    assert [p["path"] for p in discover_codex_sidebar_projects(home)] == [str(p) for p in roots[:3]]
    discovered = discover_codex_workspaces(home)
    assert [p["path"] for p in discovered] == [str(p) for p in roots[:3]]
    assert [p["session_count"] for p in discovered] == [0, 1, 0]
    assert discovered[1]["sessions"][0]["id"] == "s0"
    assert discovered[1]["updated_at"]

    noise = tmp_path / "Documents" / "Codex"
    noise.mkdir(parents=True)
    hub = WorkspaceHub(tmp_path / "projects.json", codex_home=home)
    hub.registered = {"second": str(roots[1]), "manual": str(roots[3]),
                      "noise": str(noise), "home": str(Path.home()), "drive": str(tmp_path.anchor)}
    for name in (".codex", ".claude"):
        folder = tmp_path / name
        folder.mkdir(exist_ok=True)
        hub.registered[name] = str(folder)
    listed = hub.list_workspaces()
    assert [p["path"] for p in listed] == [str(p) for p in roots[:4]]
    assert all(p["connected"] for p in listed)
    assert [p["id"] for p in listed] == [None, "second", None, "manual"]
    with sqlite3.connect(home / "state_5.sqlite") as db:
        db.execute("DELETE FROM projects")
    assert len(discover_codex_workspaces(home)) == 3


@pytest.mark.parametrize("backend", ["jsonl", "sqlite"])
def test_strict_project_ownership_ignores_path_text(tmp_path, backend):
    from traceatlas.store import Store

    project = tmp_path / "subgame"
    other = tmp_path / "other"
    nested = project / "nested"
    for folder in (project, other, nested):
        folder.mkdir(exist_ok=True)
    home = tmp_path / ".codex"
    (home / "sessions").mkdir(parents=True)
    # Prose/path mentions do not establish ownership; an actual FileChange does.
    cases = [
        ("prompt", other, None, f"Please inspect {project}"),
        ("command_text", other, str(other), "Unrelated"),
        ("patch_only", other, None, "Unrelated"),
        ("nested_session", nested, None, "Unrelated"),
        ("command_cwd", other, str(nested), "Run project tests"),
        ("root_session", project, None, "Project work"),
    ]
    if backend == "sqlite":
        with sqlite3.connect(home / "state_5.sqlite") as db:
            db.execute("CREATE TABLE threads (id TEXT, cwd TEXT, title TEXT, created_at INTEGER)")
        with sqlite3.connect(home / "thread_history_1.sqlite") as db:
            db.executescript(
                "CREATE TABLE thread_turns (thread_id TEXT, turn_id TEXT, started_at TEXT, completed_at TEXT, status TEXT, rollout_ordinal INTEGER);"
                "CREATE TABLE thread_items (thread_id TEXT, turn_id TEXT, item_id TEXT, item_type TEXT, created_at_ms INTEGER, completed_at_ms INTEGER, item_json TEXT, rollout_ordinal INTEGER);"
            )
    for sid, cwd, command_cwd, prompt in cases:
        items = [
            {"type": "UserMessage", "id": "u", "text": prompt},
            *([{"type": "FileChange", "id": "f", "changes": {
                str(project / "inside.py"): {"type": "update", "diff": "+x = 1"},
                str(other / "outside.py"): {"type": "update", "diff": "+x = 2"},
            }}] if sid in {"patch_only", "command_cwd", "root_session"} else []),
        ]
        if command_cwd:
            items.append({"type": "CommandExecution", "id": "c", "cwd": command_cwd,
                          "command": f'echo "{project}"', "aggregated_output": "", "exit_code": 0})
        items.append({"type": "AgentMessage", "id": "a", "text": "Done", "phase": "final_answer"})
        if backend == "jsonl":
            records = [{"type": "session_meta", "payload": {"id": sid, "cwd": str(cwd)}}]
            records += [{"type": "event_msg", "timestamp": "2026-12-04T10:00:00Z",
                         "payload": {"type": "item_completed", "turn_id": sid, "item": item}} for item in items]
            (home / "sessions" / f"{sid}.jsonl").write_text(
                "\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")
        else:
            with sqlite3.connect(home / "state_5.sqlite") as db:
                db.execute("INSERT INTO threads VALUES (?, ?, ?, ?)", (sid, str(cwd), prompt, 1796378400))
            with sqlite3.connect(home / "thread_history_1.sqlite") as db:
                db.execute("INSERT INTO thread_turns VALUES (?, ?, ?, ?, ?, ?)",
                           (sid, sid, "2026-12-04T10:00:00Z", "2026-12-04T10:00:10Z", "completed", 0))
                db.executemany("INSERT INTO thread_items VALUES (?, ?, ?, ?, ?, ?, ?, ?)", [
                    (sid, sid, item["id"], item["type"], 1796378400000, 1796378401000, json.dumps(item), i)
                    for i, item in enumerate(items)
                ])
    store = Store(project, project / ".traceatlas")
    sync_workspace_sessions(store, home)
    events = store.events()
    captured = [e for e in events if e["source"].startswith("codex_")]
    assert {e["session_id"] for e in captured} == {"patch_only", "command_cwd", "root_session"}
    patches = [e for e in captured if e["event_type"] == "codex.patch_observed"]
    assert len(patches) == 3
    assert all([ch["path"] for ch in e["payload"]["changes"]] == ["inside.py"] for e in patches)
    assert sync_workspace_sessions(store, home)["ingested"] == 0


def test_cross_workspace_turn_buffer_survives_incremental_sync(tmp_path):
    from traceatlas.store import Store

    project = tmp_path / "subgame"
    project.mkdir()
    home = tmp_path / ".codex"
    (home / "sessions").mkdir(parents=True)
    rollout = home / "sessions" / "cross.jsonl"
    records = [
        {"type": "session_meta", "payload": {"id": "cross", "cwd": str(tmp_path)}},
        {"type": "turn_context", "payload": {"turn_id": "cross-turn", "cwd": str(tmp_path)}},
        {"type": "event_msg", "payload": {"type": "user_message", "turn_id": "cross-turn", "message": "Run tests"}},
    ]
    rollout.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")
    store = Store(project, project / ".traceatlas")
    sync_workspace_sessions(store, home)
    assert not store.events(event_type="message.received")
    with rollout.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps({"type": "event_msg", "payload": {
            "type": "item_completed", "turn_id": "cross-turn", "item": {
                "type": "CommandExecution", "id": "run", "cwd": str(project), "command": "echo ok",
            },
        }}) + "\n")
    sync_workspace_sessions(store, home)
    assert [e["payload"]["text"] for e in store.events(event_type="message.received")] == ["Run tests"]
    state = json.loads((store.state / "codex_sync.json").read_text(encoding="utf-8"))
    assert all(entry["schema_v"] == 5 for entry in state["files"].values())


@pytest.mark.parametrize("explicit", [False, True])
def test_untagged_edits_keep_runs_and_drop_strays_with_explicit_turns(tmp_path, explicit):
    from traceatlas.store import Store

    store = Store(tmp_path, tmp_path / ".traceatlas")
    if explicit:
        store.emit("turn.started", {}, session_id="codex", turn_id="conversation", timestamp="2026-12-04T10:00:00Z")
        store.emit("turn.ended", {}, session_id="codex", turn_id="conversation", timestamp="2026-12-04T10:01:00Z")
        store.emit("run.started", {"argv": ["pytest"], "cwd": str(tmp_path)},
                   run_id="pytest-in-turn", timestamp="2026-12-04T10:00:15Z")
    for i, ts in enumerate(("09:59:55", "10:01:25", "10:10:00", "10:20:00")):
        blob = store.blob(b"x = 1\n")
        store.emit("file.modified", {
            "edit_id": f"e{i}", "path": f"f{i}.py", "file_id": f"f{i}", "version_id": f"v{i}",
            "before_version_id": None, "after_version_id": f"v{i}", "blob_hash": blob,
            "operation": "create", "update_head": True, "diff": {},
        }, timestamp=f"2026-12-04T{ts}Z")
    store.emit("run.started", {"argv": ["pytest"], "cwd": str(tmp_path)},
               run_id="pytest-run", timestamp="2026-12-04T10:20:30Z")
    bundle = build_group3_bundle(store)
    turns = [e["turn"] for e in bundle["dataset"]["events"] if e["type"] == "turnStart"]
    assert len(turns) == (2 if explicit else 3)
    all_writes = [write for writes in bundle["writes"].values() for write in writes]
    assert len(all_writes) == (3 if explicit else 4)
    run = bundle["pytestDepth"]["runs"]["pytest-run"]
    assert len(bundle["writes"][run[0]]) == 1
    if explicit:
        assert len(bundle["writes"]["conversation"]) == 2
        assert bundle["pytestDepth"]["runs"]["pytest-in-turn"][0] == "conversation"


def test_dual_layer_depth_classification():
    # D0: static source inspection without calling product functions
    d0 = classify_test_ast(
        """
from pathlib import Path
def test_contract_keywords():
    src = Path("combat/potions.py").read_text(encoding="utf-8")
    assert "def resolve_area_potion" in src
""",
        nodeid="tests/test_static.py::test_contract_keywords",
        product_modules=["combat.potions"],
    )
    assert d0["depth"] == "D0" and d0["level"] == 0

    # D1: pure local business logic + assertion
    d1 = classify_test_ast(
        """
from combat.potions import resolve_area_potion
def test_damage_all_enemies():
    enemies = [{"id": 1, "hp": 20}, {"id": 2, "hp": 15}]
    updated = resolve_area_potion(10, enemies)
    assert [e["hp"] for e in updated] == [10, 5]
""",
        nodeid="tests/test_potions.py::test_damage_all_enemies",
        product_modules=["combat.potions"],
    )
    assert d1["depth"] == "D1" and d1["level"] == 1

    # D2: mock / monkeypatch
    d2 = classify_test_ast(
        """
from unittest.mock import MagicMock
from combat.potions import dispatch_potion
def test_dispatch_uses_transport():
    client = MagicMock()
    dispatch_potion(client, slot=0)
    client.send.assert_called_once_with({"slot": 0})
""",
        nodeid="tests/test_potions.py::test_dispatch_uses_transport",
        product_modules=["combat.potions"],
    )
    assert d2["depth"] == "D2" and d2["level"] == 2

    # D3: real SQLite round-trip without mock
    d3 = classify_test_ast(
        """
import sqlite3
def test_sqlite_roundtrip(tmp_path):
    conn = sqlite3.connect(tmp_path / "run.db")
    conn.execute("CREATE TABLE log(turn INT, potion TEXT)")
    conn.execute("INSERT INTO log VALUES (1, 'explosive')")
    row = conn.execute("SELECT potion FROM log WHERE turn=1").fetchone()
    assert row == ("explosive",)
""",
        nodeid="tests/test_db.py::test_sqlite_roundtrip",
    )
    assert d3["depth"] == "D3" and d3["level"] == 3

    # Anti-masking: Engine + monkeypatch must cap at D2, NOT D3!
    masked = classify_test_ast(
        """
import sqlite3
def test_fake_sqlite(monkeypatch):
    monkeypatch.setattr(sqlite3, "connect", lambda *a: None)
    assert sqlite3.connect("x") is None
""",
        nodeid="tests/test_db.py::test_fake_sqlite",
    )
    assert masked["depth"] == "D2" and masked["level"] == 2

    # D4: Playwright UI interaction + assertion
    d4 = classify_test_ast(
        """
def test_potion_button_ui(page):
    page.goto("http://127.0.0.1:8000")
    page.click("#use-potion-0")
    assert page.locator("#enemy-hp"). inner_text() == "10"
""".replace(". inner_text", ".inner_text"),
        nodeid="tests/test_ui.py::test_potion_button_ui",
    )
    assert d4["depth"] == "D4" and d4["level"] == 4

    # Unknown: no assertions
    unk = classify_test_ast(
        """
from combat.potions import resolve_area_potion
def test_smoke_without_assert():
    resolve_area_potion(5, [])
""",
        nodeid="tests/test_potions.py::test_smoke_without_assert",
        product_modules=["combat.potions"],
    )
    assert unk["depth"] == "unknown" and unk["level"] is None


def test_codex_incremental_turn_sync_and_group3_bundle(tmp_path):
    project = tmp_path / "demo_game_agent"
    (project / "combat").mkdir(parents=True)
    (project / "storage").mkdir(parents=True)
    (project / "tests").mkdir(parents=True)

    # Initial Turn 1 files on disk
    (project / "combat" / "potions.py").write_text(
        "def resolve_area_potion(damage: int, enemies: list[dict]) -> list[dict]:\n"
        "    # Buggy v1: only hits first enemy\n"
        "    out = [dict(e) for e in enemies]\n"
        "    if out:\n"
        "        out[0]['hp'] = max(0, out[0]['hp'] - damage)\n"
        "    return out\n",
        encoding="utf-8",
    )
    (project / "storage" / "ledger.py").write_text(
        "import sqlite3\n\n"
        "class CombatLedger:\n"
        "    def __init__(self, db_path):\n"
        "        self.conn = sqlite3.connect(db_path)\n"
        "        self.conn.execute('CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, name TEXT)')\n\n"
        "    def record(self, name: str) -> int:\n"
        "        cur = self.conn.execute('INSERT INTO events(name) VALUES (?)', (name,))\n"
        "        self.conn.commit()\n"
        "        return cur.lastrowid\n",
        encoding="utf-8",
    )
    (project / "tests" / "test_potions.py").write_text(
        "from pathlib import Path\n"
        "from unittest.mock import MagicMock\n"
        "from combat.potions import resolve_area_potion\n\n"
        "def test_area_potion_hits_all_enemies():\n"
        "    res = resolve_area_potion(10, [{'hp': 25}, {'hp': 15}])\n"
        "    assert [x['hp'] for x in res] == [15, 5]\n\n"
        "def test_potion_logger_mock(monkeypatch):\n"
        "    hook = MagicMock()\n"
        "    hook(resolve_area_potion(5, [{'hp': 10}]))\n"
        "    hook.assert_called_once()\n\n"
        "def test_potions_file_header():\n"
        "    text = Path('combat/potions.py').read_text(encoding='utf-8')\n"
        "    assert 'resolve_area_potion' in text\n",
        encoding="utf-8",
    )
    (project / "tests" / "test_ledger.py").write_text(
        "import sqlite3\n"
        "from storage.ledger import CombatLedger\n\n"
        "def test_ledger_persists_sqlite(tmp_path):\n"
        "    db = tmp_path / 'combat.sqlite3'\n"
        "    ledger = CombatLedger(db)\n"
        "    row_id = ledger.record('explosive_potion')\n"
        "    conn = sqlite3.connect(db)\n"
        "    saved = conn.execute('SELECT name FROM events WHERE id=?', (row_id,)).fetchone()\n"
        "    assert saved == ('explosive_potion',)\n",
        encoding="utf-8",
    )

    codex_home = tmp_path / ".codex"
    session_dir = codex_home / "sessions" / "2026" / "12" / "03"
    session_dir.mkdir(parents=True)
    rollout = session_dir / "rollout-2026-12-03T22-00-00-11111111-2222-3333-4444-555555555555.jsonl"

    sid = "11111111-2222-3333-4444-555555555555"
    turn1_lines = [
        {"timestamp": "2026-12-03T14:00:00Z", "type": "session_meta", "payload": {"id": sid, "cwd": str(project), "timestamp": "2026-12-03T14:00:00Z"}},
        {"timestamp": "2026-12-03T14:00:02Z", "type": "event_msg", "payload": {"type": "user_message", "message": "实现群体药水结算和战斗日志模块，并运行 pytest 检查"}},
        {"timestamp": "2026-12-03T14:00:10Z", "type": "response_item", "payload": {"type": "custom_tool_call", "call_id": "call_patch_1", "name": "apply_patch", "input": "*** Begin Patch\n*** Add File: combat/potions.py\n+def resolve_area_potion(damage: int, enemies: list[dict]) -> list[dict]:\n+    out = [dict(e) for e in enemies]\n+    if out:\n+        out[0]['hp'] = max(0, out[0]['hp'] - damage)\n+    return out\n*** End Patch"}},
        {"timestamp": "2026-12-03T14:00:11Z", "type": "response_item", "payload": {"type": "custom_tool_call_output", "call_id": "call_patch_1", "output": "Success."}},
        {"timestamp": "2026-12-03T14:00:15Z", "type": "response_item", "payload": {"type": "function_call", "call_id": "call_pytest_1", "name": "shell_command", "arguments": json.dumps({"command": "pytest -v"})}},
        {"timestamp": "2026-12-03T14:00:18Z", "type": "response_item", "payload": {"type": "function_call_output", "call_id": "call_pytest_1", "output": (
            "Exit code: 1\nOutput:\n"
            "tests/test_potions.py::test_area_potion_hits_all_enemies FAILED [ 25%]\n"
            "tests/test_potions.py::test_potion_logger_mock PASSED [ 50%]\n"
            "tests/test_potions.py::test_potions_file_header PASSED [ 75%]\n"
            "tests/test_ledger.py::test_ledger_persists_sqlite PASSED [100%]\n"
            "========================= 1 failed, 3 passed in 0.18s =========================\n"
        )}},
        {"timestamp": "2026-12-03T14:00:22Z", "type": "response_item", "payload": {"type": "message", "role": "assistant", "phase": "final_answer", "content": [{"type": "output_text", "text": "已完成初版实现并运行测试：目前 3 passed，群体药水只扣了第一个敌人的血量，下一轮修复。"}]}},
    ]
    rollout.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in turn1_lines) + "\n", encoding="utf-8")

    # Verify workspace discovery
    discovered = discover_codex_workspaces(codex_home)
    assert len(discovered) == 1
    assert discovered[0]["session_count"] == 1
    assert discovered[0]["sessions"][0]["id"] == sid

    hub = WorkspaceHub(tmp_path / "catalog.json", codex_home=codex_home)
    connected = hub.connect(str(project))
    wid = connected["id"]

    b1 = hub.bundle(wid)
    seq1 = b1["as_of_sequence"]
    assert len(b1["dataset"]["sessions"]) == 1
    assert len(b1["pytestDepth"]["runs"]) == 1
    assert len(b1["pytestDepth"]["claims"]) == 1
    assert b1["pytestDepth"]["claims"][0]["reported_passes"] == 3

    # Check catalog contains D0, D1, D2, D3 levels and exact symbol targets!
    levels_by_node = {c[0]: c[1] for c in b1["pytestDepth"]["catalog"]}
    targets_by_node = {c[0]: c[2] for c in b1["pytestDepth"]["catalog"]}
    assert levels_by_node["tests/test_potions.py::test_potions_file_header"] == 0
    assert levels_by_node["tests/test_potions.py::test_area_potion_hits_all_enemies"] == 1
    assert levels_by_node["tests/test_potions.py::test_potion_logger_mock"] == 2
    assert levels_by_node["tests/test_ledger.py::test_ledger_persists_sqlite"] == 3
    assert targets_by_node["tests/test_potions.py::test_area_potion_hits_all_enemies"]["combat/potions.py"][1] == "resolve_area_potion"
    assert targets_by_node["tests/test_ledger.py::test_ledger_persists_sqlite"]["storage/ledger.py"][1] == "CombatLedger.record"

    # Simulate Turn 2 in Codex: fix bug on disk + append Turn 2 to rollout JSONL
    (project / "combat" / "potions.py").write_text(
        "def resolve_area_potion(damage: int, enemies: list[dict]) -> list[dict]:\n"
        "    out = [dict(e) for e in enemies]\n"
        "    for enemy in out:\n"
        "        enemy['hp'] = max(0, enemy['hp'] - damage)\n"
        "    return out\n",
        encoding="utf-8",
    )
    turn2_lines = [
        {"timestamp": "2026-12-03T14:02:00Z", "type": "event_msg", "payload": {"type": "user_message", "message": "修复群体药水使其对所有敌人生效，并重新运行全部测试"}},
        {"timestamp": "2026-12-03T14:02:08Z", "type": "response_item", "payload": {"type": "custom_tool_call", "call_id": "call_patch_2", "name": "apply_patch", "input": "*** Begin Patch\n*** Update File: combat/potions.py\n@@\n-    if out:\n-        out[0]['hp'] = max(0, out[0]['hp'] - damage)\n+    for enemy in out:\n+        enemy['hp'] = max(0, enemy['hp'] - damage)\n*** End Patch"}},
        {"timestamp": "2026-12-03T14:02:09Z", "type": "response_item", "payload": {"type": "custom_tool_call_output", "call_id": "call_patch_2", "output": "Success."}},
        {"timestamp": "2026-12-03T14:02:14Z", "type": "response_item", "payload": {"type": "function_call", "call_id": "call_pytest_2", "name": "shell_command", "arguments": json.dumps({"command": "pytest -q"})}},
        {"timestamp": "2026-12-03T14:02:16Z", "type": "response_item", "payload": {"type": "function_call_output", "call_id": "call_pytest_2", "output": "4 passed in 0.12s\n"}},
        {"timestamp": "2026-12-03T14:02:20Z", "type": "response_item", "payload": {"type": "message", "role": "assistant", "phase": "final_answer", "content": [{"type": "output_text", "text": "已修复群体药水循环逻辑，4 passed，所有用例均已通过。"}]}},
    ]
    with rollout.open("a", encoding="utf-8") as handle:
        handle.write("\n".join(json.dumps(x, ensure_ascii=False) for x in turn2_lines) + "\n")

    sync_res = hub.sync(wid, force=True)
    assert sync_res["as_of_sequence"] > seq1
    b2 = hub.bundle(wid)
    assert len(b2["pytestDepth"]["runs"]) == 2
    assert len(b2["pytestDepth"]["claims"]) == 2
    assert b2["pytestDepth"]["claims"][1]["reported_passes"] == 4
    assert len(b2["pytestDepth"]["claims"][1]["matching_same_turn_runs"]) == 1

    # Check symbol-level diff attribution on combat/potions.py
    potion_edits = [
        edits["combat/potions.py"]
        for edits in b2["symbolEvidence"]["edits"].values()
        if "combat/potions.py" in edits
    ]
    assert potion_edits
    assert any(sym_name == "resolve_area_potion" and lines for edit in potion_edits for sym_name, lines in edit)
    hub.shutdown()


def test_codex_0173_rollout_and_parent_dir_turn_matching(tmp_path):
    """Verify Codex 0.173+ `item_completed` schema & subdirectory turn filtering when session starts in parent dir."""
    parent_ws = tmp_path / "TraceAtlasParent"
    sub_proj = parent_ws / "subgame"
    (sub_proj / "tests").mkdir(parents=True)
    (sub_proj / "damage.py").write_text("def hit(hp, dmg):\n    return max(0, hp - dmg)\n", encoding="utf-8")
    (sub_proj / "tests" / "test_damage.py").write_text(
        "from damage import hit\ndef test_hit():\n    assert hit(10, 4) == 6\n",
        encoding="utf-8",
    )

    codex_home = tmp_path / ".codex0173"
    sdir = codex_home / "sessions" / "2026" / "12" / "04"
    sdir.mkdir(parents=True)
    sid = "01a23a4c-0000-7000-8000-000000000173"
    rollout = sdir / f"rollout-2026-12-04T09-00-00-{sid}.jsonl"

    records = [
        {"timestamp": "2026-12-04T01:00:00Z", "type": "session_meta", "payload": {"session_id": sid, "cwd": f"\\\\?\\{parent_ws}"}},
        # Turn 1: unrelated folder outside subgame -> must NOT pollute subgame!
        {"timestamp": "2026-12-04T01:00:01Z", "type": "turn_context", "payload": {"turn_id": "t_unrelated", "cwd": str(parent_ws)}},
        {"timestamp": "2026-12-04T01:00:02Z", "type": "event_msg", "payload": {"type": "item_completed", "turn_id": "t_unrelated", "item": {"type": "UserMessage", "id": "u1", "content": [{"type": "text", "text": "只查看外层 README"}]}}},
        {"timestamp": "2026-12-04T01:00:05Z", "type": "event_msg", "payload": {"type": "item_completed", "turn_id": "t_unrelated", "item": {"type": "AgentMessage", "id": "a1", "phase": "final_answer", "content": [{"type": "Text", "text": "外层检查完毕。"}]}}},
        # Turn 2: operates inside `subgame` using Codex 0.173 `item_completed` events!
        {"timestamp": "2026-12-04T01:05:00Z", "type": "turn_context", "payload": {"turn_id": "t_subgame", "cwd": str(parent_ws)}},
        {"timestamp": "2026-12-04T01:05:01Z", "type": "event_msg", "payload": {"type": "item_completed", "turn_id": "t_subgame", "item": {"type": "UserMessage", "id": "u2", "content": [{"type": "text", "text": "## Referenced ChatGPT conversation:\nnoise\n## My request:\n在 subgame 目录运行测试"}]}}},
        {"timestamp": "2026-12-04T01:05:03Z", "type": "event_msg", "payload": {"type": "item_completed", "turn_id": "t_subgame", "item": {
            "type": "FileChange",
            "id": "fc_2",
            "changes": {str(sub_proj / "damage.py"): {"type": "update", "unified_diff": "@@ -1,2 +1,2 @@\n def hit(hp, dmg):\n     return max(0, hp - dmg)\n"}},
        }}},
        {"timestamp": "2026-12-04T01:05:06Z", "type": "event_msg", "payload": {"type": "item_completed", "turn_id": "t_subgame", "item": {
            "type": "CommandExecution",
            "id": "exec_2",
            "command": ["pwsh.exe", "-Command", "python -m pytest -v"],
            "cwd": str(sub_proj),
            "aggregated_output": "tests/test_damage.py::test_hit PASSED [100%]\n=== 1 passed in 0.05s ===\n",
            "exit_code": 0,
        }}},
        {"timestamp": "2026-12-04T01:05:09Z", "type": "event_msg", "payload": {"type": "item_completed", "turn_id": "t_subgame", "item": {
            "type": "AgentMessage",
            "id": "a2",
            "phase": "final_answer",
            "content": [{"type": "Text", "text": "已完成验证，1 个用例全部通过。"}],
        }}},
    ]
    rollout.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n", encoding="utf-8")

    hub = WorkspaceHub(tmp_path / "cat.json", codex_home=codex_home)
    wid = hub.connect(str(sub_proj))["id"]
    bundle = hub.bundle(wid)
    hub.shutdown()

    turns_seen = {e["turn"] for e in bundle["dataset"]["events"]}
    assert turns_seen == {"t_subgame"}
    assert bundle["dialogues"]["t_subgame"]["prompt"] == "在 subgame 目录运行测试"
    assert len(bundle["pytestDepth"]["runs"]) == 1
    assert len(bundle["pytestDepth"]["claims"]) == 1
    assert bundle["pytestDepth"]["claims"][0]["reported_passes"] == 1


def test_zero_config_pytest_autoload_and_stdlib_coverage(tmp_path):
    """Verify bare `pytest` inside a connected project auto-records D0-D3 depths & stdlib fallback coverage."""
    import os
    import subprocess
    import sys
    from traceatlas.store import Store
    from traceatlas.files import scan

    proj = tmp_path / "auto_proj"
    (proj / "storage").mkdir(parents=True)
    (proj / "tests").mkdir(parents=True)
    (proj / "calc.py").write_text("def add_shield(cur, gain):\n    return cur + gain\n", encoding="utf-8")
    (proj / "storage" / "db.py").write_text(
        "import sqlite3\ndef save_score(path, val):\n    c = sqlite3.connect(path)\n    c.execute('CREATE TABLE s(v INT)')\n    c.execute('INSERT INTO s VALUES (?)', (val,))\n    c.commit()\n    return c.execute('SELECT v FROM s').fetchone()[0]\n",
        encoding="utf-8",
    )
    (proj / "tests" / "test_all.py").write_text(
        "from pathlib import Path\nfrom unittest.mock import MagicMock\nfrom calc import add_shield\nfrom storage.db import save_score\n\n"
        "def test_doc_check():\n    assert 'def add_shield' in Path('calc.py').read_text(encoding='utf-8')\n\n"
        "def test_pure_shield():\n    assert add_shield(3, 5) == 8\n\n"
        "def test_mock_reporter():\n    rep = MagicMock()\n    rep.send(add_shield(1, 2))\n    rep.send.assert_called_once_with(3)\n\n"
        "def test_sqlite_save(tmp_path):\n    assert save_score(tmp_path / 'a.db', 42) == 42\n",
        encoding="utf-8",
    )

    store = Store(proj, proj / ".traceatlas")
    scan(store)

    # Run plain pytest blocking `coverage` import to exercise StdlibCoverageTracer + pytest_autoload!
    collector_root = str(Path(__file__).resolve().parent.parent)
    env = os.environ.copy()
    env.pop("TRACEATLAS_PROJECT", None)
    env.pop("TRACEATLAS_STATE", None)
    env.pop("TRACEATLAS_IDS", None)
    env["PYTHONPATH"] = collector_root + os.pathsep + env.get("PYTHONPATH", "")

    cmd = [
        sys.executable,
        "-c",
        "import builtins, sys; orig=builtins.__import__; "
        "builtins.__import__=lambda n,*a,**k: (_ for _ in ()).throw(ImportError()) if n=='coverage' else orig(n,*a,**k); "
        "import pytest; sys.exit(pytest.main(['-p', 'traceatlas.pytest_autoload', '-q', '--basetemp', r'" + str(tmp_path / "bt") + "']))",
    ]
    res = subprocess.run(cmd, cwd=proj, env=env, capture_output=True, text=True)
    assert res.returncode == 0, res.stdout + res.stderr

    bundle = build_group3_bundle(store)
    assert len(bundle["pytestDepth"]["runs"]) == 1
    levels = {c[0]: c[1] for c in bundle["pytestDepth"]["catalog"]}
    targets = {c[0]: c[2] for c in bundle["pytestDepth"]["catalog"]}
    assert levels["tests/test_all.py::test_doc_check"] == 0
    assert levels["tests/test_all.py::test_pure_shield"] == 1
    assert levels["tests/test_all.py::test_mock_reporter"] == 2
    assert levels["tests/test_all.py::test_sqlite_save"] == 3
    assert "calc.py" in targets["tests/test_all.py::test_pure_shield"]
    assert "storage/db.py" in targets["tests/test_all.py::test_sqlite_save"]


def test_tpp_activity_bursts_and_desktop_chat_import_alignment(tmp_path):
    """Verify untagged edits coalesce into clean bursts (zero fake empty turns) & snap into imported Desktop chat turns."""
    from traceatlas.store import Store
    from traceatlas.history_import import import_desktop_chat

    proj = tmp_path / "tpp_proj"
    proj.mkdir()
    store = Store(proj, proj / ".traceatlas")

    # Simulate 3 untagged file saves in Burst 1 (10:00:10 - 10:00:20) and 2 saves in Burst 2 (10:15:05 - 10:15:08)
    for idx, (fname, ts) in enumerate([
        ("a.py", "2026-12-04T10:00:10Z"),
        ("b.py", "2026-12-04T10:00:15Z"),
        ("test_a.py", "2026-12-04T10:00:20Z"),
        ("c.py", "2026-12-04T10:15:05Z"),
        ("test_c.py", "2026-12-04T10:15:08Z"),
    ]):
        bhash = store.blob(f"x = {idx}\n".encode())
        store.emit(
            "file.modified",
            {"edit_id": f"ed_{idx}", "path": fname, "file_id": f"fid_{fname}", "version_id": f"vid_{idx}", "before_version_id": None, "after_version_id": f"vid_{idx}", "blob_hash": bhash, "operation": "create", "update_head": True, "diff": {}},
            timestamp=ts,
        )

    # Before chat import: 5 untagged file saves must form exactly 2 clean rounds, NOT 5 empty turns!
    b_before = build_group3_bundle(store, cloud_tpp_hint={"thread_id": "6b11", "title": "测试云端会话", "updated_at": "2026-12-04T10:16:00Z"})
    turns_before = [e["turn"] for e in b_before["dataset"]["events"] if e["type"] == "turnStart"]
    assert len(turns_before) == 2

    # Now import Desktop chat JSON whose 2 turns cover 10:00:00-10:01:00 and 10:15:00-10:16:00
    doc = {
        "thread": {"id": "6b110f6d-test", "kind": "codex", "title": "TPP 导出对话", "cwd": str(proj), "createdAt": 1796378400},
        "turns": [
            {
                "id": "turn_r1",
                "startedAt": "2026-12-04T10:00:00Z",
                "completedAt": "2026-12-04T10:00:50Z",
                "items": [
                    {"id": "iu1", "type": "userMessage", "content": [{"type": "text", "text": "第一轮创建基础模块"}]},
                    {"id": "ia1", "type": "agentMessage", "phase": "final_answer", "text": "第一轮完成，2 个用例全部通过。"},
                ],
            },
            {
                "id": "turn_r2",
                "startedAt": "2026-12-04T10:15:00Z",
                "completedAt": "2026-12-04T10:15:50Z",
                "items": [
                    {"id": "iu2", "type": "userMessage", "content": [{"type": "text", "text": "第二轮扩展模块"}]},
                    {"id": "ia2", "type": "agentMessage", "phase": "final_answer", "text": "第二轮完成，5 个用例全部通过。"},
                ],
            },
        ],
    }
    imp = import_desktop_chat(store, doc)
    assert imp["turns"] == 2

    # After chat import: untagged disk edits snap directly into desktop_turn_r1 and desktop_turn_r2!
    b_after = build_group3_bundle(store)
    turns_after = [e["turn"] for e in b_after["dataset"]["events"] if e["type"] == "turnStart"]
    assert turns_after == ["desktop_turn_r1", "desktop_turn_r2"]
    assert len(b_after["writes"]["desktop_turn_r1"]) == 3
    assert len(b_after["writes"]["desktop_turn_r2"]) == 2
    assert [c["reported_passes"] for c in b_after["pytestDepth"]["claims"]] == [2, 5]



@pytest.mark.parametrize("backend", ["jsonl", "items", "apply_patch", "sqlite"])
def test_parent_container_strict_subfolder_projection(tmp_path, backend):
    from traceatlas.store import Store

    parent = tmp_path / "TraceAtlasParent"
    project = parent / "subgame"
    sibling = parent / "subgame-other"
    project.mkdir(parents=True)
    sibling.mkdir()
    (parent / "README.md").write_text("outside", encoding="utf-8")
    (sibling / "combat.py").write_text("outside", encoding="utf-8")
    (project / "combat.py").write_text("def hit():\n    return 1\n", encoding="utf-8")
    home = tmp_path / ".codex"
    (home / "sessions").mkdir(parents=True)
    sid = "parent-session"
    changes = {
        "README.md": {"type": "update", "diff": "+outside"},
        "subgame/combat.py": {"type": "update", "diff": "+    return 1"},
        "subgame-other/combat.py": {"type": "update", "diff": "+outside"},
    }
    command = lambda iid, cwd: {"type": "CommandExecution", "id": iid,
        "cwd": str(cwd), "command": "python -m pytest -q",
        "aggregated_output": "1 passed in 0.01s", "exit_code": 0}
    turns = {
        # Context and prose alone cannot establish ownership.
        "context-only": [{"type": "turn_context", "cwd": str(project)},
                         {"type": "UserMessage", "id": "mention", "text": str(project)}],
        "outside-only": [{"type": "UserMessage", "id": "outside-u", "text": str(project)},
                         command("outside-first", parent)],
        "mixed": [{"type": "UserMessage", "id": "u", "text": "Update combat"},
                  {"type": "FileChange", "id": "mixed-patch", "changes": changes},
                  command("parent-run", parent), command("sibling-run", sibling),
                  command("inside-run", project)],
        # FileChange alone must qualify, independently of a command.
        "patch-only": [{"type": "UserMessage", "id": "patch-u", "text": "Fix combat"},
                       {"type": "FileChange", "id": "only-patch", "changes": changes}],
    }
    if backend == "sqlite":
        with sqlite3.connect(home / "state_5.sqlite") as db:
            db.execute("CREATE TABLE threads (id TEXT, cwd TEXT, title TEXT, created_at INTEGER)")
            db.execute("INSERT INTO threads VALUES (?, ?, ?, ?)", (sid, str(parent), "Parent", 1796378400))
        with sqlite3.connect(home / "thread_history_1.sqlite") as db:
            db.executescript(
                "CREATE TABLE thread_turns (thread_id TEXT, turn_id TEXT, started_at TEXT, completed_at TEXT, status TEXT, rollout_ordinal INTEGER);"
                "CREATE TABLE thread_items (thread_id TEXT, turn_id TEXT, item_id TEXT, item_type TEXT, created_at_ms INTEGER, completed_at_ms INTEGER, item_json TEXT, rollout_ordinal INTEGER);"
            )
            for ordinal, (tid, items) in enumerate(turns.items()):
                db.execute("INSERT INTO thread_turns VALUES (?, ?, ?, ?, ?, ?)",
                           (sid, tid, "2026-12-04T10:00:00Z", "2026-12-04T10:00:10Z", "completed", ordinal))
                db.executemany("INSERT INTO thread_items VALUES (?, ?, ?, ?, ?, ?, ?, ?)", [
                    (sid, tid, item.get("id", "context"), item["type"], 1796378400000,
                     1796378401000, json.dumps(item), i) for i, item in enumerate(items)
                ])
    else:
        records = [{"type": "session_meta", "payload": {"id": sid, "cwd": str(parent)}}]
        for tid, items in turns.items():
            records.append({"type": "turn_context", "payload": {"turn_id": tid, "cwd": str(parent)}})
            for item in items:
                if item["type"] == "turn_context":
                    records.append({"type": "turn_context", "payload": {"turn_id": tid, "cwd": item["cwd"]}})
                elif backend == "apply_patch" and item["type"] == "FileChange":
                    patch = "*** Begin Patch\n" + "".join(
                        f"*** Update File: {path}\n@@\n{info['diff']}\n" for path, info in changes.items()
                    ) + "*** End Patch"
                    records.extend([
                        {"type": "response_item", "payload": {"type": "custom_tool_call", "name": "apply_patch", "call_id": item["id"], "input": patch}},
                        {"type": "response_item", "payload": {"type": "custom_tool_call_output", "call_id": item["id"], "output": "Success."}},
                    ])
                elif backend == "items" and item["type"] != "UserMessage":
                    records.append({"type": "item.completed", "item": item})
                else:
                    records.append({"type": "event_msg", "payload": {"type": "item_completed", "turn_id": tid, "item": item}})
        (home / "sessions" / "parent.jsonl").write_text(
            "\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")
    store = Store(project, project / ".traceatlas")
    sync_workspace_sessions(store, home)
    events = store.events()
    assert {e["turn_id"] for e in events if e["turn_id"]} == {"mixed", "patch-only"}
    patches = store.events(event_type="codex.patch_observed")
    assert len(patches) == 2
    assert all([c["path"] for c in e["payload"]["changes"]] == ["combat.py"] for e in patches)
    runs = store.events(event_type="codex.pytest_observed")
    assert [e["payload"]["call_id"] for e in runs] == ["inside-run"]
    assert [e["payload"]["cwd"] for e in store.events(event_type="tool.ended")] == [str(project)]
    bundle = build_group3_bundle(store)
    assert set(bundle["dataset"]["mapFiles"]) == {"combat.py"}
    assert {w[1] for writes in bundle["writes"].values() for w in writes} == {"combat.py"}
    assert len(bundle["pytestDepth"]["runs"]) == 1
    assert sync_workspace_sessions(store, home)["ingested"] == 0


def test_bundle_300_file_benchmark(tmp_path):
    from time import perf_counter
    from traceatlas.files import scan
    from traceatlas.store import Store

    store = Store(tmp_path, tmp_path / ".traceatlas")
    for i in range(269):
        (tmp_path / f"module_{i}.py").write_text(f"def value_{i}():\n    return {i}\n", encoding="utf-8")
    for i in range(30):
        (tmp_path / f"test_module_{i}.py").write_text(
            f"from module_{i} import value_{i}\ndef test_value():\n    assert value_{i}() == {i}\n", encoding="utf-8")
    # Include the pathological hunkless generated-file attribution workload.
    generated = "\n".join(f"old {i}" for i in range(10000))
    (tmp_path / "generated.txt").write_text(generated, encoding="utf-8")
    scan(store)
    store.emit("codex.patch_observed", {"changes": [{"path": "generated.txt", "action": "update",
               "diff": "\n".join(f"+missing {i}" for i in range(10000))}]}, turn_id="large-edit")
    started = perf_counter()
    bundle = build_group3_bundle(store)
    elapsed = perf_counter() - started
    print(f"300-file bundle: {elapsed:.6f}s")
    assert len(bundle["dataset"]["mapFiles"]) == 300
    assert len(bundle["dataset"]["testSources"]) == 30
    edits = next(iter(bundle["symbolEvidence"]["edits"].values()))["generated.txt"]
    lines = edits[0][1]
    assert len(lines) == 10000
    assert lines[0] == [1, "+missing 0"]
    assert lines[-1] == [10000, "+missing 9999"]
    assert elapsed < 0.75, f"300-file bundle took {elapsed:.3f}s"


def test_scan_stat_cache_skips_bytes_and_invalidates(tmp_path, monkeypatch):
    from traceatlas import files
    from traceatlas.store import Store

    path = tmp_path / "deck.py"
    path.write_text("value = 1\n", encoding="utf-8")
    store = Store(tmp_path, tmp_path / ".traceatlas")
    progress = []
    original = files.scan(store, on_progress=lambda d, t: progress.append((d, t)))
    assert progress[0] == (0, 1) and progress[-1] == (1, 1)
    events = store.events()
    stable_read = files.stable_read
    reads = []
    def read(*args):
        reads.append(args[1])
        return stable_read(*args)
    monkeypatch.setattr(files, "stable_read", read)
    assert files.scan(store) == original
    assert reads == [] and store.events() == events
    cache = json.loads((store.state / "scan_cache.json").read_text(encoding="utf-8"))
    assert set(cache["deck.py"]) == {"mtime_ns", "size", "file_id", "version_id", "blob_hash", "policy_sig"}
    path.write_text("value = 200\n", encoding="utf-8")
    assert files.scan(store)[0]["version_id"] != original[0]["version_id"]
    assert reads == ["deck.py"]
    (store.state / "capture.json").write_text('{"max_bytes":1000}', encoding="utf-8")
    files.scan(store)
    assert reads == ["deck.py", "deck.py"]
    path.unlink()
    assert files.scan(store) == []
    assert store.events(event_type="file.modified")[-1]["payload"]["operation"] == "delete"


def test_subdir_slice_rebases_native_bundle_without_mutation():
    from copy import deepcopy
    from traceatlas.bundle_adapter import filter_bundle_by_subdir

    paths = {"test/cards/deck.py": "test", "test/tests/test_deck.py": "test", "else/tests/test_else.py": "test"}
    events = [
        {"id": "edit", "turn": "inside", "session": "s", "type": "fileChange", "files": [{"path": p} for p in paths]},
        {"id": "run-in", "turn": "inside", "session": "s", "type": "commandExecution", "files": []},
        {"id": "run-out", "turn": "outside", "session": "s", "type": "commandExecution", "files": []},
        {"id": "discussion", "turn": "discussion", "session": "s", "type": "userMessage", "files": []},
        {"id": "other", "turn": "other", "session": "other", "type": "userMessage", "files": []},
    ]
    bundle = {
        "subdirs": ["else", "test", "test/cards", "test/tests"],
        "dataset": {"mapFiles": paths, "fileLifetimes": {p: [{"present": True, "isTest": True}] for p in paths},
                    "testSources": {p: {} for p in paths}, "events": events, "sessions": [{"id": "s"}, {"id": "other"}],
                    "references": [{"source": "test/tests/test_deck.py", "target": "test/cards/deck.py"},
                                   {"source": "test/tests/test_deck.py", "target": "else/out.py"}]},
        "writes": {"inside": [["now", "test/cards/deck.py"]], "outside": [["now", "else/out.py"]]},
        "symbolEvidence": {"edits": {"edit": {p: [] for p in paths}}, "inventories": {p: [] for p in paths}},
        "dialogues": {t: {"prompt": t, "files": list(paths)} for t in ("inside", "outside", "discussion", "other")},
        "pytestDepth": {"catalog": [["test/tests/test_deck.py::test_deck", 1, {"test/cards/deck.py": [1, "draw"], "else/out.py": [1, "out"]}, "v"],
                                    ["else/tests/test_else.py::test_else", 1, {}, "v"]],
                        "runs": {"in": ["inside", "now", [[0, "observed", "pass"], [1, "observed", "fail"]], 0, "now", {}, "run-in"],
                                 "out": ["outside", "now", [[1, "observed", "fail"]], 0, "now", {}, "run-out"]},
                        "claims": [{"turn_id": "inside", "matching_same_turn_runs": ["in", "out"]},
                                   {"file": "else/out.py", "turn_id": "inside"}]},
    }
    original = deepcopy(bundle)
    view = filter_bundle_by_subdir(bundle, " /test\\ ")
    assert bundle == original
    assert view["activeSubdir"] == "test" and view["subdirs"] == bundle["subdirs"]
    assert view["dataset"]["mapFiles"] == {"cards/deck.py": "product", "tests/test_deck.py": "test"}
    assert not view["dataset"]["fileLifetimes"]["cards/deck.py"][0]["isTest"]
    assert set(view["pytestDepth"]["runs"]) == {"in"}
    assert view["pytestDepth"]["runs"]["in"][2] == [[0, "observed", "pass"]]
    assert view["pytestDepth"]["catalog"][0][:3] == ["tests/test_deck.py::test_deck", 1, {"cards/deck.py": [1, "draw"]}]
    assert set(view["dialogues"]) == {"inside", "discussion"}
    assert view["dialogues"]["inside"]["files"] == ["cards/deck.py", "tests/test_deck.py"]
    assert {e["id"] for e in view["dataset"]["events"]} == {"edit", "run-in", "discussion"}
    assert view["dataset"]["references"] == [{"source": "tests/test_deck.py", "target": "cards/deck.py"}]
    assert len(view["pytestDepth"]["claims"]) == 1
    assert view["pytestDepth"]["claims"][0]["matching_same_turn_runs"] == ["in"]
    assert filter_bundle_by_subdir(bundle, None)["activeSubdir"] == ""
    assert filter_bundle_by_subdir(bundle, "absent")["pytestDepth"]["runs"] == {}


@pytest.fixture
def subdir_target_workspace(tmp_path):
    from traceatlas.files import scan
    from traceatlas.store import Store

    texts = {
        "combat.py": "def play_strike():\n    return 3\n\ndef alternate():\n    return 4\n",
        "cards/deck.py": "class Deck:\n    pass\n",
        "tests/test_combat.py": "from combat import play_strike\ndef test_strike():\n    assert play_strike() == 3\n",
        "tests/test_deck.py": "from cards.deck import Deck\ndef test_deck():\n    assert Deck()\n",
        "tests/test_dynamic.py": "import importlib\ndef test_dynamic():\n    assert importlib.import_module('combat').play_strike() == 3\n",
        "tests/test_peer.py": "from tests.test_combat import test_strike\ndef test_peer():\n    test_strike()\n",
    }
    for path, text in texts.items():
        file = tmp_path / "test" / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text, encoding="utf-8")
    store = Store(tmp_path, tmp_path / ".traceatlas")
    scan(store)
    store.emit("codex.pytest_observed", {
        "command": "python -m pytest test/tests -v", "outcomes": {"passed": 5},
        "node_outcomes": {"test/tests/test_combat.py::test_strike[observed-id]": "passed",
                          "test/tests/test_deck.py::test_deck": "passed",
                          "test/tests/test_dynamic.py::test_dynamic": "passed",
                          "test/tests/test_peer.py::test_peer": "passed"},
    }, run_id="observed")
    return store


@pytest.mark.parametrize("use_store", [False, True])
def test_subdir_recovers_ast_targets_and_references(subdir_target_workspace, use_store):
    from copy import deepcopy
    from traceatlas.bundle_adapter import filter_bundle_by_subdir

    store = subdir_target_workspace
    full = build_group3_bundle(store)
    original = deepcopy(full)
    # Parent views now resolve enclosing Python roots as well as sliced views.
    full_catalog = {row[0]: row for row in full["pytestDepth"]["catalog"]}
    assert full_catalog["test/tests/test_combat.py::test_strike[observed-id]"][2]["test/combat.py"][1] == "play_strike"
    assert not full_catalog["test/tests/test_dynamic.py::test_dynamic"][2]
    if use_store:
        # Prefer captured heads to later unobserved edits on disk.
        (store.project / "test/tests/test_combat.py").write_text("# unobserved\n", encoding="utf-8")
    view = filter_bundle_by_subdir(full, "test", store=store if use_store else None)
    assert full == original
    catalog = {row[0]: row for row in view["pytestDepth"]["catalog"]}
    strike = catalog["tests/test_combat.py::test_strike[observed-id]"]
    assert strike[2]["combat.py"][1] == "play_strike"
    assert strike[1] == 1
    assert catalog["tests/test_deck.py::test_deck"][2]["cards/deck.py"][1] == "Deck"
    assert not catalog["tests/test_peer.py::test_peer"][2]
    refs = view["dataset"]["references"]
    pairs = {(r["source"], r["target"]) for r in refs}
    assert ("tests/test_combat.py", "combat.py") in pairs
    assert ("tests/test_deck.py", "cards/deck.py") in pairs
    assert len(pairs) == len(refs)
    assert all(set(r) == {"id", "source", "target", "evidence"} for r in refs)
    assert all(view["dataset"]["mapFiles"][target] == "product" for row in catalog.values() for target in row[2])
    # Runtime-observed levels must survive static re-analysis.
    for row in full["pytestDepth"]["catalog"]:
        row[1] = 4
    assert all(row[1] == 4 for row in filter_bundle_by_subdir(full, "test")["pytestDepth"]["catalog"])


@pytest.mark.parametrize("live_wal", [False, True])
def test_subdir_merges_firsthand_coverage_read_only(subdir_target_workspace, live_wal):
    from traceatlas.bundle_adapter import filter_bundle_by_subdir
    from traceatlas.store import Store

    store = subdir_target_workspace
    full = build_group3_bundle(store)
    child = Store(store.project / "test", store.project / "test/.traceatlas")
    # Retain a connection so commits remain in WAL for the live-database case.
    keeper = sqlite3.connect(child.db) if live_wal else None
    try:
        if keeper:
            keeper.execute("SELECT count(*) FROM events").fetchone()
        child.emit("pytest.collected", {"nodeid": "tests/test_dynamic.py::test_dynamic",
                   "test_id": "dynamic", "collection_item_id": "item", "selected": True})
        child.emit("execution.started", {"nodeid": "tests/test_dynamic.py::test_dynamic"}, execution_id="exec")
        child.emit("coverage.recorded", {"path": "combat.py", "lines": [2]}, execution_id="exec")
        child.emit("coverage.recorded", {"path": "tests/test_peer.py", "lines": [1]}, execution_id="exec")
        child.emit("coverage.recorded", {"path": "unknown.py", "lines": [1]}, execution_id="exec")
        child.emit("pytest.collected", {"nodeid": "tests/test_combat.py::test_strike[observed-id]",
                   "test_id": "strike", "collection_item_id": "strike-item", "selected": True})
        # Test-id association and dynamic precedence over the AST's line/name.
        child.emit("coverage.recorded", {"path": "combat.py", "lines": [5], "test_id": "strike"})
        def snapshot():
            return {p.relative_to(child.state).as_posix(): (p.read_bytes(), p.stat().st_mtime_ns)
                    for p in child.state.rglob("*") if p.is_file()}
        before = snapshot()
        view = filter_bundle_by_subdir(full, "test", store=store)
        assert snapshot() == before
    finally:
        if keeper:
            keeper.close()
    catalog = {row[0]: row for row in view["pytestDepth"]["catalog"]}
    assert catalog["tests/test_dynamic.py::test_dynamic"][2] == {"combat.py": [2, "play_strike"]}
    assert catalog["tests/test_combat.py::test_strike[observed-id]"][2] == {"combat.py": [5, "alternate"]}
    edge = next(r for r in view["dataset"]["references"] if r["source"] == "tests/test_dynamic.py")
    assert edge["target"] == "combat.py" and edge["evidence"][0]["type"] == "dynamic_coverage"
    # Reading a child store must not mutate the parent bundle's static mappings.
    parent_catalog = {row[0]: row for row in full["pytestDepth"]["catalog"]}
    assert not parent_catalog["test/tests/test_dynamic.py::test_dynamic"][2]
    assert parent_catalog["test/tests/test_combat.py::test_strike[observed-id]"][2]["test/combat.py"][1] == "play_strike"


def test_subdir_corrupt_child_store_keeps_ast_mappings(subdir_target_workspace):
    from traceatlas.bundle_adapter import filter_bundle_by_subdir

    store = subdir_target_workspace
    state = store.project / "test/.traceatlas"
    state.mkdir()
    db = state / "events.sqlite3"
    db.write_bytes(b"not sqlite")
    view = filter_bundle_by_subdir(build_group3_bundle(store), "test", store=store)
    assert any("combat.py" in row[2] for row in view["pytestDepth"]["catalog"])
    assert db.read_bytes() == b"not sqlite"
    assert list(state.iterdir()) == [db]


def test_subdir_cache_refreshes_for_child_wal_events(subdir_target_workspace, tmp_path, monkeypatch):
    from traceatlas import ui_server
    from traceatlas.store import Store

    store = subdir_target_workspace
    monkeypatch.setattr(WorkspaceHub, "_ensure_monitor", lambda *a: None)
    home = tmp_path / "codex"
    home.mkdir()
    catalog = tmp_path / "projects.json"
    catalog.write_text(json.dumps({store.workspace_id: str(store.project)}), encoding="utf-8")
    hub = WorkspaceHub(catalog, codex_home=home)
    child = Store(store.project / "test", store.project / "test/.traceatlas")
    keeper = sqlite3.connect(child.db)
    try:
        keeper.execute("SELECT count(*) FROM events").fetchone()
        first = hub.bundle(store.workspace_id, subdir="test", nosync=True)
        db_before = (child.db.stat().st_mtime_ns, child.db.stat().st_size)
        child.emit("execution.started", {"nodeid": "tests/test_dynamic.py::test_dynamic"}, execution_id="exec")
        child.emit("coverage.recorded", {"path": "combat.py", "lines": [2]}, execution_id="exec")
        assert (child.db.stat().st_mtime_ns, child.db.stat().st_size) == db_before
        def unexpected(*a, **kw):
            raise AssertionError("child events must only rebuild the slice")
        monkeypatch.setattr(ui_server, "build_group3_bundle", unexpected)
        second = hub.bundle(store.workspace_id, subdir="test", nosync=True)
        assert first["as_of_sequence"] == second["as_of_sequence"]
        first_dynamic = next(r for r in first["pytestDepth"]["catalog"] if r[0] == "tests/test_dynamic.py::test_dynamic")
        second_dynamic = next(r for r in second["pytestDepth"]["catalog"] if r[0] == first_dynamic[0])
        assert not first_dynamic[2]
        assert second_dynamic[2] == {"combat.py": [2, "play_strike"]}
        assert "_substore_sig" not in second
        assert hub.bundle(store.workspace_id, subdir="test", nosync=True) == second
    finally:
        keeper.close()


def test_subdirs_full_project_inventory(tmp_path):
    from traceatlas.files import scan
    from traceatlas.store import Store

    for name in ("test/cards/deck.py", "test/tests/test_deck.py", "TraceAtlas/collector/main.py", "build/out.py"):
        file = tmp_path / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("x=1", encoding="utf-8")
    store = Store(tmp_path, tmp_path / ".traceatlas")
    scan(store)
    progress = []
    bundle = build_group3_bundle(store, subdir="test", on_progress=lambda d,t:progress.append((d,t)))
    assert bundle["subdirs"] == ["test", "test/cards", "test/tests", "TraceAtlas", "TraceAtlas/collector"]
    assert bundle["dataset"]["mapFiles"]["cards/deck.py"] == "product"
    assert progress[0][0] == 0 and progress[-1][0] == progress[-1][1]


@pytest.fixture
def cached_hub(tmp_path, monkeypatch):
    from traceatlas.store import Store
    from traceatlas.files import scan

    monkeypatch.setattr(WorkspaceHub, "_ensure_monitor", lambda *a: None)
    project = tmp_path / "project"
    project.mkdir()
    (project / "deck.py").write_text("x=1\n", encoding="utf-8")
    store = Store(project, project / ".traceatlas")
    scan(store)
    catalog = tmp_path / "projects.json"
    catalog.write_text(json.dumps({store.workspace_id: str(project)}), encoding="utf-8")
    home = tmp_path / "codex"
    home.mkdir()
    hub = WorkspaceHub(catalog, codex_home=home)
    return hub, store


def test_bundle_persistent_cache_reload(cached_hub, monkeypatch):
    from traceatlas import ui_server

    hub, store = cached_hub
    first = hub.bundle(store.workspace_id, nosync=True)
    cache = json.loads((store.state / "bundle_cache.json").read_text(encoding="utf-8"))
    assert cache["cache_version"] == 1 and cache["as_of_sequence"] == first["as_of_sequence"]
    reloaded = WorkspaceHub(hub.catalog_path, codex_home=hub.codex_home)
    def unexpected(*a, **kw):
        raise AssertionError("warm cache rebuilt")
    monkeypatch.setattr(ui_server, "build_group3_bundle", unexpected)
    assert reloaded.bundle(store.workspace_id, nosync=True) == first
    assert reloaded.bundle(store.workspace_id, subdir="none", nosync=True)["dataset"]["mapFiles"] == {}
    store.emit("manual.feedback", {"steps": "test", "result": "invalidate"})
    with pytest.raises(AssertionError, match="warm cache rebuilt"):
        reloaded.bundle(store.workspace_id, nosync=True)


def test_registered_sidebar_child_is_level_two(tmp_path):
    home = tmp_path / "codex"
    home.mkdir()
    project = tmp_path / "project"
    child = project / "test"
    child.mkdir(parents=True)
    with sqlite3.connect(home / "state_5.sqlite") as db:
        db.executescript("CREATE TABLE projects(id TEXT, name TEXT, position INTEGER); CREATE TABLE project_roots(project_id TEXT, position INTEGER, path TEXT);")
        db.execute("INSERT INTO projects VALUES ('p', 'Project', 0)")
        db.execute("INSERT INTO project_roots VALUES ('p', 0, ?)", (str(project),))
    hub = WorkspaceHub(tmp_path / "projects.json", codex_home=home)
    hub.registered = {"child": str(child), "parent": str(project)}
    assert [(w["id"], w["path"]) for w in hub.list_workspaces()] == [("parent", str(project))]


def test_http_gzip_and_progress_stream(cached_hub, tmp_path, monkeypatch):
    import gzip
    import threading
    from http.server import ThreadingHTTPServer
    from urllib.request import Request, urlopen
    from traceatlas import ui_server

    hub, store = cached_hub
    frontend = tmp_path / "frontend"
    frontend.mkdir()
    (frontend / "index.html").write_text(ui_server.TOKEN_PLACEHOLDER, encoding="utf-8")
    store.emit("message.received", {"message_id": "m", "role": "user", "text": "a" * 3000}, turn_id="t", session_id="s")
    server_ready = threading.Event()
    servers = []
    def server_factory(address, handler):
        server = ThreadingHTTPServer(address, handler)
        servers.append(server)
        server_ready.set()
        return server
    monkeypatch.setattr(ui_server, "ThreadingHTTPServer", server_factory)
    hub_factory = lambda *a, **kw: hub
    hub_factory._ensure_venv_pytest_plugin = lambda *a: None
    monkeypatch.setattr(ui_server, "WorkspaceHub", hub_factory)
    thread = threading.Thread(target=ui_server.serve_ui, args=(frontend, hub.catalog_path, 0), daemon=True)
    thread.start()
    assert server_ready.wait(5)
    base = f"http://127.0.0.1:{servers[0].server_port}"
    try:
        with urlopen(base) as response:
            token = response.read().decode()
        headers = {"X-TraceAtlas-Token": token, "Accept-Encoding": "gzip"}
        query = f"?workspace={store.workspace_id}"
        with urlopen(Request(base + "/api/bundle-stream" + query, headers=headers)) as response:
            assert response.headers.get_content_type() == "text/event-stream"
            stream = response.read().decode()
        assert "event: progress" in stream and "event: ready" in stream
        progress = [json.loads(line[6:]) for line in stream.splitlines() if line.startswith("data: ")]
        assert progress[-1]["percent"] == 85
        assert {p.get("phase") for p in progress} >= {"scan", "codex", "build"}
        assert [p["percent"] for p in progress] == sorted(p["percent"] for p in progress)
        with urlopen(Request(base + "/api/bundle" + query + "&nosync=1", headers=headers)) as response:
            assert response.headers["Content-Encoding"] == "gzip"
            assert response.headers["Vary"] == "Accept-Encoding"
            bundle = json.loads(gzip.decompress(response.read()))
        assert bundle["workspace_id"] == store.workspace_id and bundle["syncing"] is False
        with urlopen(Request(base + "/api/bundle-stream" + query, headers=headers)) as response:
            assert '"percent": 85' in response.read().decode()
        with urlopen(Request(base + "/api/events/status" + query, headers=headers)) as response:
            assert "syncProgress" in json.loads(response.read())
    finally:
        servers[0].shutdown()
        thread.join(5)


def test_pending_byte_estimate_and_codex_progress(cached_hub, monkeypatch):
    from traceatlas.codex_sessions import estimate_pending_codex_bytes, sync_codex_sessions

    hub, store = cached_hub
    sessions = hub.codex_home / "sessions"
    sessions.mkdir()
    file = sessions / "s.jsonl"
    file.write_text(json.dumps({"type": "session_meta", "payload": {"id": "s", "cwd": str(store.project)}}) + "\n", encoding="utf-8")
    expected = file.stat().st_size
    read_text = Path.read_text
    open_file = Path.open
    def guard_read(path, *args, **kw):
        assert path.suffix != ".jsonl", "estimator read transcript contents"
        return read_text(path, *args, **kw)
    def guard_open(path, *args, **kw):
        assert path.suffix != ".jsonl", "estimator opened transcript"
        return open_file(path, *args, **kw)
    with monkeypatch.context() as patch:
        patch.setattr(Path, "read_text", guard_read)
        patch.setattr(Path, "open", guard_open)
        assert estimate_pending_codex_bytes(store, hub.codex_home) == expected
    progress = []
    sync_codex_sessions(store, hub.codex_home, on_progress=lambda d,t:progress.append((d,t)))
    assert progress[0] == (0, expected) and progress[-1] == (expected, expected)
    assert estimate_pending_codex_bytes(store, hub.codex_home) == 0
    with file.open("a", encoding="utf-8") as handle:
        handle.write('{"type":"event_msg"}\n')
    assert estimate_pending_codex_bytes(store, hub.codex_home) == file.stat().st_size - expected


def test_large_sync_is_nonblocking_and_deduplicated(cached_hub, monkeypatch):
    import threading
    from traceatlas import ui_server

    hub, store = cached_hub
    entered, release, finished = threading.Event(), threading.Event(), threading.Event()
    calls = []
    monkeypatch.setattr(ui_server, "estimate_pending_codex_bytes", lambda *a: 2_000_000)
    def blocked_sync(*a, **kw):
        calls.append(1)
        entered.set()
        try:
            kw["on_progress"](10, 2_000_000)
            assert release.wait(5)
            return {"ingested": 0}
        finally:
            finished.set()
    monkeypatch.setattr(ui_server, "sync_workspace_sessions", blocked_sync)
    try:
        status = hub.sync(store.workspace_id)
        assert status["syncing"] and entered.wait(5)
        view = hub.bundle(store.workspace_id)
        assert view["syncing"] and view["syncProgress"]["done"] == 10
        assert len(calls) == 1
    finally:
        release.set()
        assert finished.wait(5)
