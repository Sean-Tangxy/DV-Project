"""Adapt collector SQLite & blob store into the exact Group3 TraceAtlas view bundle."""
from __future__ import annotations

import ast
from bisect import bisect_left
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timezone
import fnmatch
import hashlib
import json
from pathlib import Path, PurePosixPath
from typing import Callable
import re
import shutil
import sqlite3
import tempfile

from .codex_sessions import parse_pytest_output
from .depth import ENGINE_MODULES, classify, classify_test_ast
from .files import allowed, decode, generated_dirs, ignored_paths, location, settings, symbols
from .pytest_static import analyze_test_file
from .verification import command_checks, is_test_path

TEST_PATH_RE = re.compile(
    r"(?:^|/)(?:tests?|__tests__)(?:/|$)|(?:^|[/_.-])(?:test|spec)[_.-]|[_.-](?:test|spec)\.[A-Za-z0-9]+$",
    re.I,
)
HUNK_HEADER_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
DECL_RE = re.compile(r"^ *(?:async +)?(?:def|class) +([A-Za-z_]\w*)\s*[(:\[]")
OUTCOME_TO_VIEW = {
    "passed": "pass",
    "failed": "fail",
    "error": "error",
    "skipped": "skipped",
    "xfailed": "xfailed",
    "xpassed": "xpassed",
    "interrupted": "error",
    "unknown": "unknown",
}


def is_test_file(path: str) -> bool:
    return is_test_path(path)


ATLASIGNORE_FILENAMES = ("atlasignore", ".atlasignore")


def load_atlasignore(state_dir: Path | None) -> list[str]:
    """Load gitignore-style render exclusion patterns from `.traceatlas/atlasignore`."""
    if not state_dir:
        return []
    patterns: list[str] = []
    for name in ATLASIGNORE_FILENAMES:
        path = Path(state_dir) / name
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for raw in text.splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            patterns.append(line)
    return patterns


def _match_atlasignore_rule(rel_posix: str, rule: str) -> bool:
    path = rel_posix.replace("\\", "/").lstrip("/")
    if not path:
        return False
    p_low = path.casefold()
    r = rule.strip().replace("\\", "/")
    dir_only = r.endswith("/")
    if dir_only:
        r = r.rstrip("/")
    anchored = r.startswith("/")
    r = r.lstrip("/")
    if r.startswith("./"):
        r = r[2:]
    if not r:
        return False
    r_low = r.casefold()

    parts = p_low.split("/")
    if dir_only:
        if "/" in r_low:
            if p_low.startswith(r_low + "/"):
                return True
            for i in range(1, len(parts)):
                if fnmatch.fnmatch("/".join(parts[:i]), r_low):
                    return True
            return False
        if anchored:
            return len(parts) > 1 and fnmatch.fnmatch(parts[0], r_low)
        return any(fnmatch.fnmatch(seg, r_low) for seg in parts[:-1])

    if "/" in r_low or anchored:
        if r_low.endswith("/**"):
            prefix = r_low[:-3].rstrip("/")
            return p_low == prefix or p_low.startswith(prefix + "/")
        if fnmatch.fnmatch(p_low, r_low):
            return True
        if not any(ch in r_low for ch in "*?[") and p_low.startswith(r_low + "/"):
            return True
        return False

    if any(fnmatch.fnmatch(seg, r_low) for seg in parts):
        return True
    return fnmatch.fnmatch(p_low, r_low)


def is_atlas_ignored(rel_path: str | None, patterns: list[str]) -> bool:
    """Evaluate gitignore-style patterns (last matching rule wins, `!` negates)."""
    if not rel_path or not patterns:
        return False
    norm = str(rel_path).replace("\\", "/").lstrip("/")
    if norm.startswith("./"):
        norm = norm[2:]
    ignored = False
    for raw in patterns:
        rule = raw.strip()
        if not rule or rule.startswith("#"):
            continue
        negated = rule.startswith("!")
        body = rule[1:].strip() if negated else rule
        if not body:
            continue
        if _match_atlasignore_rule(norm, body):
            ignored = not negated
    return ignored


def apply_atlasignore(bundle: dict, patterns: list[str]) -> dict:
    """Hide matched files from rendered islands/views without affecting raw event collection."""
    if not patterns or not isinstance(bundle, dict):
        return bundle

    def hidden(path: str | None) -> bool:
        return is_atlas_ignored(path, patterns)

    dataset = dict(bundle.get("dataset") or {})
    raw_maps = dataset.get("mapFiles")
    if isinstance(raw_maps, dict):
        filtered_maps = {p: v for p, v in raw_maps.items() if not hidden(p)}
    elif isinstance(raw_maps, list):
        filtered_maps = [item for item in raw_maps if not (isinstance(item, dict) and hidden(item.get("path")))]
    else:
        filtered_maps = raw_maps
    dataset["mapFiles"] = filtered_maps

    if isinstance(dataset.get("fileLifetimes"), dict):
        dataset["fileLifetimes"] = {p: v for p, v in dataset["fileLifetimes"].items() if not hidden(p)}
    if isinstance(dataset.get("testSources"), dict):
        dataset["testSources"] = {p: v for p, v in dataset["testSources"].items() if not hidden(p)}
    if isinstance(dataset.get("references"), list):
        dataset["references"] = [
            ref for ref in dataset["references"]
            if not hidden(ref.get("source")) and not hidden(ref.get("target"))
        ]

    if isinstance(dataset.get("events"), list):
        new_events = []
        for ev in dataset["events"]:
            if not isinstance(ev, dict):
                new_events.append(ev)
                continue
            files = ev.get("files")
            if isinstance(files, list) and files:
                kept_files = []
                for f in files:
                    fpath = f.get("path") if isinstance(f, dict) else (f if isinstance(f, str) else None)
                    if not hidden(fpath):
                        kept_files.append(f)
                if not kept_files and ev.get("type") in ("fileChange", "fileEdit", "write"):
                    continue
                ev = {**ev, "files": kept_files}
            new_events.append(ev)
        for idx, ev in enumerate(new_events):
            if isinstance(ev, dict):
                ev["ordinal"] = idx
        dataset["events"] = new_events

    raw_writes = bundle.get("writes")
    if isinstance(raw_writes, dict):
        filtered_writes = {}
        for tid, items in raw_writes.items():
            if not isinstance(items, list):
                filtered_writes[tid] = items
                continue
            kept = []
            for item in items:
                wpath = item[1] if isinstance(item, (list, tuple)) and len(item) >= 2 else (
                    item.get("path") if isinstance(item, dict) else None
                )
                if not hidden(wpath):
                    kept.append(item)
            if kept:
                filtered_writes[tid] = kept
    else:
        filtered_writes = raw_writes

    sym = bundle.get("symbolEvidence")
    if isinstance(sym, dict):
        edits = sym.get("edits")
        if isinstance(edits, dict):
            new_edits = {}
            for ev_id, fmap in edits.items():
                if isinstance(fmap, dict):
                    kf = {p: h for p, h in fmap.items() if not hidden(p)}
                    if kf:
                        new_edits[ev_id] = kf
            edits = new_edits
        inventories = sym.get("inventories")
        if isinstance(inventories, dict):
            inventories = {p: v for p, v in inventories.items() if not hidden(p)}
        sym = {**sym, "edits": edits, "inventories": inventories}

    pd = bundle.get("pytestDepth")
    if isinstance(pd, dict) and isinstance(pd.get("catalog"), list):
        new_catalog = []
        for entry in pd["catalog"]:
            if not isinstance(entry, (list, tuple)) or not entry:
                new_catalog.append(entry)
                continue
            nodeid = str(entry[0])
            test_file = nodeid.split("::", 1)[0]
            if hidden(test_file):
                continue
            if len(entry) >= 3 and isinstance(entry[2], dict):
                pruned_targets = {tp: tv for tp, tv in entry[2].items() if not hidden(tp)}
                entry = list(entry)
                entry[2] = pruned_targets
            new_catalog.append(entry)
        pd = {**pd, "catalog": new_catalog}

    noise = {".traceatlas", ".git", ".venv", "venv", "__pycache__", ".pytest_cache", "node_modules", ".idea", ".vscode", "dist", "build"}
    subdirs = set()
    map_iter = filtered_maps.keys() if isinstance(filtered_maps, dict) else (
        item.get("path", "") for item in (filtered_maps or []) if isinstance(item, dict)
    )
    for path in map_iter:
        parts = str(path).split("/")[:-1]
        if any(part.casefold() in noise for part in parts):
            continue
        for depth in (1, 2):
            if len(parts) >= depth:
                subdirs.add("/".join(parts[:depth]))

    return {
        **bundle,
        "subdirs": sorted(subdirs, key=lambda value: (value.casefold(), value))[:50],
        "dataset": dataset,
        "writes": filtered_writes,
        "symbolEvidence": sym,
        "pytestDepth": pd,
    }


def _iso_point(event: dict) -> str:
    return event.get("timestamp") or event["observed_at"]


def _epoch_ms(ts: str) -> float:
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp() * 1000.0
    except ValueError:
        return 0.0


def _clean_turn_id(raw_turn: str | None, fallback_prefix: str, seq: int) -> str:
    if raw_turn:
        return str(raw_turn).replace(":", "-")
    return f"{fallback_prefix}-e{seq}"


def _ast_qual_symbols(text: str | None) -> list[tuple[str, int, int]]:
    if not text:
        return []
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return []

    out = []

    def visit(node, prefix=""):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                name = prefix + child.name
                start = min([child.lineno] + [d.lineno for d in child.decorator_list])
                out.append((name, start, child.end_lineno))
                visit(child, name + ".")
            else:
                visit(child, prefix)

    visit(tree)
    return out


def _parse_unified_hunks(diff_text: str):
    groups = []
    for line in (diff_text or "").splitlines():
        m = HUNK_HEADER_RE.match(line)
        if m:
            old, size, new, new_size = m.groups()
            groups.append((int(old), int(size or 1), int(new), int(new_size or 1), []))
        elif groups and line[:1] in (" ", "+", "-"):
            groups[-1][-1].append(line)
    return groups


def _local_owners(payload_lines, skip_prefix):
    stack = []
    owners = {}
    for idx, line in enumerate(payload_lines):
        if line[:1] == skip_prefix or not line[1:].strip():
            continue
        code = line[1:].expandtabs(8)
        indent = len(code) - len(code.lstrip())
        while stack and stack[-1][0] >= indent:
            stack.pop()
        m = DECL_RE.match(code)
        if m:
            stack.append((indent, m.group(1)))
        if stack:
            owners[idx] = ".".join(name for _, name in stack)
    return owners


def _attribute_diff_to_symbols(before_text: str | None, after_text: str | None, diff_text: str, is_python: bool, action: str):
    """Map +/- diff lines to qualified Python symbols (`[[symbol_name, [[lineno, '+...'], ...]], ...]`)."""
    before_syms = _ast_qual_symbols(before_text) if is_python and before_text else []
    after_syms = _ast_qual_symbols(after_text) if is_python and after_text else []
    groups = _parse_unified_hunks(diff_text)

    if not groups:
        # Handle Codex apply_patch hunkless +/- blocks or full-file creates/deletes
        raw_lines = (diff_text or "").splitlines()
        if action == "add" and after_text and not diff_text:
            raw_lines = ["+" + ln for ln in after_text.splitlines()]
        elif action == "delete" and before_text and not diff_text:
            raw_lines = ["-" + ln for ln in before_text.splitlines()]
        elif raw_lines and all(ln[:1] not in ("+", "-", "@") for ln in raw_lines):
            prefix = "-" if action == "delete" else "+"
            raw_lines = [prefix + ln for ln in raw_lines]

        if raw_lines:
            # Strip `@@` context markers without line numbers (Codex apply_patch format)
            body = [ln for ln in raw_lines if not ln.startswith("@@") and ln[:1] in (" ", "+", "-")]
            if body:
                # Match changed lines against after_text / before_text line numbers when available
                excerpts = defaultdict(list)
                after_lines = (after_text or "").splitlines()
                before_lines = (before_text or "").splitlines()
                # Index exact lines once: failed matches must not rescan the whole file.
                after_positions = defaultdict(list)
                before_positions = defaultdict(list)
                for pos, content in enumerate(after_lines):
                    after_positions[content].append(pos)
                for pos, content in enumerate(before_lines):
                    before_positions[content].append(pos)
                a_cursor = 0
                b_cursor = 0
                local_plus = _local_owners(body, "-") if is_python else {}
                local_minus = _local_owners(body, "+") if is_python else {}
                for idx, ln in enumerate(body):
                    tag = ln[0]
                    content = ln[1:]
                    if tag == "+":
                        lno = idx + 1
                        positions = after_positions.get(content, ())
                        match = bisect_left(positions, a_cursor)
                        if match < len(positions):
                            lno = positions[match] + 1
                            a_cursor = lno
                        owners = [name for name, a, b in after_syms if a <= lno <= b]
                        sym = owners[-1] if owners else local_plus.get(idx, "文件级改动")
                        excerpts[sym].append([lno, ln])
                    elif tag == "-":
                        lno = idx + 1
                        positions = before_positions.get(content, ())
                        match = bisect_left(positions, b_cursor)
                        if match < len(positions):
                            lno = positions[match] + 1
                            b_cursor = lno
                        owners = [name for name, a, b in before_syms if a <= lno <= b]
                        sym = owners[-1] if owners else local_minus.get(idx, "文件级改动")
                        excerpts[sym].append([lno, ln])
                if excerpts:
                    return sorted(excerpts.items())
        return [["文件级改动", []]]

    excerpts = defaultdict(list)
    for old_start, old_cnt, new_start, new_cnt, payload in groups:
        for side, start, count, other in (("-", old_start, old_cnt, "+"), ("+", new_start, new_cnt, "-")):
            inv = before_syms if side == "-" else after_syms
            local = _local_owners(payload, other) if is_python else {}
            line_no = start + (0 if count else 1)
            for offset, ln in enumerate(payload):
                if ln[:1] == other:
                    continue
                if ln[:1] == side:
                    owners = [name for name, a, b in inv if a <= line_no <= b]
                    sym = owners[-1] if owners else local.get(offset, "文件级改动")
                    excerpts[sym].append([line_no, ln])
                line_no += 1
    return sorted(excerpts.items()) if excerpts else [["文件级改动", []]]


def _extract_pytest_target_paths(command: str, known_test_paths: set[str]) -> tuple[set[str] | None, str | None]:
    """Check if pytest command restricted execution to specific test files or `-k` expression."""
    tokens = re.findall(r"[^\s\"']+|\"([^\"]*)\"|'([^']*)'", command or "")
    parts = []
    for m in re.finditer(r'"([^"]*)"|\'([^\']*)\'|(\S+)', command or ""):
        parts.append(m.group(1) or m.group(2) or m.group(3))

    # Locate `pytest` token
    start_idx = 0
    for idx, tok in enumerate(parts):
        if tok.lower().endswith(("pytest", "pytest.exe")):
            start_idx = idx + 1
            break

    explicit_files = set()
    explicit_nodeids = set()
    k_expr = None
    i = start_idx
    while i < len(parts):
        tok = parts[i]
        if tok in ("&&", "||", ";", "|"):
            break
        if tok == "-k" and i + 1 < len(parts):
            k_expr = parts[i + 1]
            i += 2
            continue
        if tok.startswith("-"):
            if tok in ("-m", "-o", "-c", "--rootdir", "--confcutdir", "--basetemp", "--maxfail", "-n") and i + 1 < len(parts):
                i += 2
            else:
                i += 1
            continue
        norm = tok.replace("\\", "/").lstrip("./")
        base_file = norm.split("::", 1)[0]
        if "::" in norm and base_file in known_test_paths:
            explicit_files.add(base_file)
            explicit_nodeids.add(norm)
        elif base_file in known_test_paths:
            explicit_files.add(base_file)
        else:
            # Directory prefix like `pytest tests/unit`
            prefix = base_file.rstrip("/") + "/"
            matched = {p for p in known_test_paths if p.startswith(prefix)}
            explicit_files.update(matched)
        i += 1
    return (explicit_files or None), (explicit_nodeids or k_expr)


def normalize_subdir(subdir):
    return (subdir or "").strip().replace("\\", "/").strip("/")


def _subdir_mapping_events(db_path):
    """Read a child log without creating SQLite sidecars in its state directory."""
    if not db_path.is_file():
        return []
    # A live WAL may contain the newest runs. Copy it as well, rather than using
    # immutable=1 against the live database (which would silently ignore WAL).
    with tempfile.TemporaryDirectory(prefix="traceatlas-subdir-") as temp:
        snapshot = Path(temp) / "events.sqlite3"
        shutil.copyfile(db_path, snapshot)
        wal = db_path.with_name(db_path.name + "-wal")
        if wal.is_file():
            shutil.copyfile(wal, snapshot.with_name(snapshot.name + "-wal"))
        with closing(sqlite3.connect(snapshot.as_uri() + "?mode=ro", uri=True)) as db:
            return [json.loads(row[0]) for row in db.execute(
                "SELECT raw FROM events WHERE event_type IN "
                "('coverage.recorded','execution.started','pytest.collected','code.static_reference') ORDER BY sequence"
            )]


def _restore_subdir_mappings(dataset, depth, subdir, store):
    """Recover mappings that were unresolved or misclassified at the parent root."""
    maps = dataset.get("mapFiles", {})
    if not isinstance(maps, dict):
        return
    latest_files: dict[str, tuple[str | None, str, str]] = {
        path: ("", "head", "") for path in maps if path.endswith(".py")
    }
    for path, source in dataset.get("testSources", {}).items():
        if path.endswith(".py") and isinstance(source, dict) and source.get("text"):
            latest_files[path] = (source["text"], source.get("revision") or "head", "")
    if store is not None:
        with store.connection() as db:
            heads = {row["path"]: dict(row) for row in db.execute("SELECT * FROM file_heads")}
        prefix = subdir + "/"
        for path in heads:
            if path.startswith(prefix) and path.endswith(".py"):
                latest_files.setdefault(path[len(prefix):], ("", "head", ""))
        for path, fallback in list(latest_files.items()):
            head = heads.get(subdir + "/" + path, {})
            text = None
            if head.get("blob_hash"):
                try:
                    text = decode((store.state / "objects" / head["blob_hash"]).read_bytes())[0]
                except (OSError, ValueError):
                    pass
            if text is None:
                try:
                    text = (store.project / subdir / path).read_text(encoding="utf-8-sig")
                except (OSError, ValueError):
                    pass
            latest_files[path] = (text if text is not None else fallback[0],
                                  head.get("version_id") or fallback[1], head.get("file_id") or "")

    # analyze_test_file regards every supplied peer as a possible product module.
    # Restrict its peers here, so other tests cannot affect targets or depth.
    products = {p: row for p, row in latest_files.items() if maps.get(p) == "product" and not is_test_file(p)}
    analyzed = {}
    conftest = (latest_files.get("tests/conftest.py", (None, "", ""))[0]
                or latest_files.get("conftest.py", (None, "", ""))[0])
    engine_modules = tuple(settings(store).get("engine_modules") or ()) if store is not None else ()
    for path, (text, vid, fid) in latest_files.items():
        if maps.get(path) != "test" or not text:
            continue
        for item in analyze_test_file(path, text, {**products, path: (text, vid, fid)},
                                      test_version_id=vid, engine_modules=engine_modules, conftest_text=conftest):
            analyzed[item["nodeid"]] = item
            analyzed.setdefault(item["base_nodeid"], item)

    firsthand = defaultdict(dict)
    reference_evidence = defaultdict(list)

    def add_reference(nodeid, target, value, kind, at=None):
        source = nodeid.split("::", 1)[0]
        event = {
            "at": at or dataset.get("testSources", {}).get(source, {}).get("at"),
            "type": kind, "symbol": value[1],
            "excerpt": f"{nodeid} -> {value[1]} (L{value[0]})",
        }
        events = reference_evidence[(source, target)]
        if event not in events:
            events.append(event)

    for item in analyzed.values():
        for target, value in item["targets"].items():
            add_reference(item["nodeid"], target, value, "static_reference")

    if store is not None:
        try:
            events = _subdir_mapping_events(store.project / subdir / ".traceatlas" / "events.sqlite3")
            nodes = {}
            for event in events:
                payload = event["payload"]
                if payload.get("nodeid"):
                    for identity in (event.get("execution_id"), payload.get("test_id"), payload.get("collection_item_id")):
                        if identity:
                            nodes[identity] = payload["nodeid"].replace("\\", "/")
            # Apply derived candidates first; actual coverage overwrites them.
            for kind in ("code.static_reference", "coverage.recorded"):
                for event in events:
                    if event["event_type"] != kind:
                        continue
                    payload = event["payload"]
                    nodeid = payload.get("nodeid") or nodes.get(event.get("execution_id")) or nodes.get(payload.get("test_id"))
                    target = (payload.get("target_path") if kind == "code.static_reference" else payload.get("path")) or ""
                    target = target.replace("\\", "/")
                    if not nodeid or maps.get(target) != "product":
                        continue
                    nodeid = nodeid.replace("\\", "/")
                    if maps.get(nodeid.split("::", 1)[0]) != "test":
                        continue
                    line = (payload.get("lines") or [payload.get("symbol_line") or 1])[0]
                    name = payload.get("name")
                    if not name:
                        positions = symbols(target, latest_files.get(target, (None, "", ""))[0], "head")
                        hit = location(positions, line)
                        name = hit["name"] if hit and hit["kind"] in ("function", "class") else "<module>"
                    firsthand[nodeid][target] = [line, name]
                    add_reference(nodeid, target, [line, name],
                                  "dynamic_coverage" if kind == "coverage.recorded" else "static_reference",
                                  event.get("timestamp") or event.get("observed_at"))
        except (OSError, sqlite3.Error, ValueError):
            pass

    for row in depth.get("catalog", []):
        if not isinstance(row, list):
            continue
        nodeid, level, targets = row[:3]
        base = nodeid.split("[", 1)[0]
        item = analyzed.get(nodeid) or analyzed.get(base)
        targets = {p: value for p, value in targets.items() if maps.get(p) == "product"}
        if item:
            for path, value in item["targets"].items():
                if maps.get(path) == "product":
                    targets.setdefault(path, value)
            if level == 0 and item["level"] is not None:
                row[1] = max(level, item["level"])
        targets.update(firsthand.get(nodeid, firsthand.get(base, {})))
        row[2] = targets

    references = dataset["references"]
    existing = {(ref["source"], ref["target"]): ref for ref in references}
    used_ids = {ref.get("id") for ref in references}
    for pair, evs in sorted(reference_evidence.items()):
        if pair in existing:
            # Copy before extending: the full bundle's evidence is shared.
            ref = existing[pair]
            if "evidence" in ref:
                merged = list(ref["evidence"])
                merged.extend(ev for ev in evs if ev not in merged)
                ref["evidence"] = merged[:12]
            continue
        index = len(references)
        while f"ref_{index}" in used_ids:
            index += 1
        ref = {"id": f"ref_{index}", "source": pair[0], "target": pair[1], "evidence": evs[:12]}
        references.append(ref)
        used_ids.add(ref["id"])


def filter_bundle_by_subdir(bundle: dict, subdir: str | None, *, store=None) -> dict:
    """Slice the compiled bundle without touching its shared full-project structures."""
    subdir=normalize_subdir(subdir)
    if not subdir:
        return dict(bundle, activeSubdir="")
    prefix=subdir+"/"

    def under(path):
        return isinstance(path,str) and path.replace("\\", "/").startswith(prefix)

    def rebase(path):
        return path.replace("\\", "/")[len(prefix):]

    def record(item):
        if isinstance(item,str):
            return rebase(item) if under(item) else None
        if not isinstance(item,dict):
            return None
        out=dict(item)
        matched=False
        for key in ("path","file","target","source","nodeid"):
            value=item.get(key)
            if isinstance(value,str):
                if not under(value):
                    return None
                out[key]=rebase(value)
                matched=True
        for key in ("files","paths","nodeids","items","results","tests","coverage","targets"):
            if key in item:
                out[key]=collection(item[key])
                matched=matched or bool(out[key])
        return out if matched else None

    def pathmap(mapping, classify=False):
        out={}
        for path,value in mapping.items():
            if under(path):
                newpath=rebase(path)
                if classify:
                    value=classification(value,newpath)
                out[newpath]=value
        return out

    def classification(value,path):
        kind="test" if is_test_file(path) else "product"
        if isinstance(value,str):
            return kind
        if isinstance(value,list):
            return [classification(v,path) for v in value]
        if isinstance(value,dict):
            return {**value,**({"kind":kind} if "kind" in value else {}),
                    **({"isTest":kind=="test"} if "isTest" in value else {})}
        return value

    def turn_id(item):
        return item.get("turn",item.get("turn_id"))

    def turn_ids(value):
        return set(value) if isinstance(value,dict) else {turn_id(item) for item in value}

    def collection(value):
        if isinstance(value,dict):
            out={}
            for key,item in value.items():
                if under(key):
                    out[rebase(key)]=item
                elif key in ("files","paths","nodeids","items","results","tests","coverage","targets"):
                    converted=collection(item)
                    if converted:
                        out[key]=converted
                else:
                    converted=record(item)
                    if converted is not None:
                        out[key]=converted
            return out
        return [converted for item in value or [] if (converted:=record(item)) is not None]

    out=dict(bundle,activeSubdir=subdir)
    dataset=dict(bundle.get("dataset",bundle))
    source=bundle.get("dataset",bundle)
    maps=source.get("mapFiles",{})
    dataset["mapFiles"]=(pathmap(maps,True) if isinstance(maps,dict) else
        [dict(item,path=rebase(item["path"]),kind="test" if is_test_file(rebase(item["path"])) else "product",
              isTest=is_test_file(rebase(item["path"])))
         for item in maps if under(item.get("path"))])
    dataset["fileLifetimes"]=pathmap(source.get("fileLifetimes",{}),True)
    dataset["testSources"]=pathmap(source.get("testSources",{}))
    dataset["references"]=collection(source.get("references",[]))
    raw_writes=bundle.get("writes",{})
    if isinstance(raw_writes,dict):
        writes={}
        for tid,rows in raw_writes.items():
            converted=[]
            for row in rows:
                if isinstance(row,list):
                    if under(row[1]):
                        converted.append([row[0],rebase(row[1]),*row[2:]])
                else:
                    item=record(row)
                    if item is not None:
                        converted.append(item)
            if converted:
                writes[tid]=converted
        out["writes"]=writes
    else:
        out["writes"]=collection(raw_writes)

    depth=dict(bundle.get("pytestDepth",{}))
    catalog=[]
    indexes={}
    for idx,test in enumerate(depth.get("catalog",[])):
        if isinstance(test,list):
            if not under(test[0].split("::",1)[0]):
                continue
            converted=[rebase(test[0]),test[1],pathmap(test[2]),*test[3:]]
            if len(converted)>4 and isinstance(converted[4],dict) and converted[4].get("file"):
                converted[4]={**converted[4],"file":rebase(converted[4]["file"]) if under(converted[4]["file"]) else ""}
        else:
            converted=record(test)
            if converted is None:
                continue
        indexes[idx]=len(catalog)
        catalog.append(converted)
    depth["catalog"]=catalog
    runs={}
    for rid,run in depth.get("runs",{}).items():
        if isinstance(run,list):
            entries=[[indexes[row[0]],*row[1:]] for row in run[2] if row[0] in indexes]
            if not entries and not (run[6] if len(run)>6 else None):
                continue
            if not entries and not any(under(f.get("path", "")) for e in source.get("events", []) if e.get("id")==run[6] for f in e.get("files", [])):
                continue
            counts=defaultdict(int)
            for row in entries:
                counts[{"pass":"passed","fail":"failed"}.get(row[2],row[2])]+=1
            runs[rid]=[run[0],run[1],entries,0,run[4],dict(counts),*run[6:]]
        else:
            converted=record(run)
            if converted is not None:
                runs[rid]=converted
    depth["runs"]=runs
    kept_turns=turn_ids(out["writes"])
    kept_turns.update(run[0] if isinstance(run,list) else run.get("turn",run.get("turn_id")) for run in runs.values())
    run_events={run[6] for run in runs.values() if isinstance(run,list) and len(run)>6 and run[6]}
    events=[]
    all_events=source.get("events",[])
    for event in all_events:
        converted=record(event)
        if converted is not None or event.get("id") in run_events:
            events.append(converted if converted is not None else dict(event))
            kept_turns.add(event.get("turn",event.get("turn_id")))
    evidence=bundle.get("symbolEvidence",{})
    if isinstance(evidence,dict):
        inventories=pathmap(evidence.get("inventories",{}))
        edits={eid:paths for eid,rows in evidence.get("edits",{}).items() if (paths:=pathmap(rows))}
        out["symbolEvidence"]={**evidence,"edits":edits,"inventories":inventories}
    else:
        out["symbolEvidence"]=collection(evidence)
    _restore_subdir_mappings(dataset, depth, subdir, store)
    active_sessions={e.get("session") for e in all_events if e.get("turn") in kept_turns}
    # Only activity-free discussion turns may follow the session into this view.
    activity_turns={e.get("turn") for e in all_events if e.get("files") or e.get("type")=="commandExecution"}
    activity_turns.update(turn_ids(raw_writes))
    activity_turns.update(r[0] if isinstance(r,list) else r.get("turn") for r in bundle.get("pytestDepth",{}).get("runs",{}).values())
    discussion={e.get("turn") for e in all_events if e.get("session") in active_sessions and e.get("turn") not in activity_turns}
    kept_turns.update(discussion)
    event_ids={e.get("id") for e in events}
    for event in all_events:
        if event.get("turn") in kept_turns and event.get("id") not in event_ids:
            if event.get("type") in ("turnStart","userMessage","agentMessage"):
                events.append(dict(event,files=collection(event.get("files",[]))))
    events.sort(key=lambda e:e.get("ordinal",0))
    dataset["events"]=events
    dataset["sessions"]=[s for s in source.get("sessions",[]) if s.get("id") in active_sessions]
    out["dialogues"]={tid:dict(value,**{k:collection(value[k]) for k in ("files","paths") if k in value})
                      for tid,value in bundle.get("dialogues",{}).items() if tid in kept_turns}
    for owner,target in ((bundle,out),(source,dataset)):
        if "turns" in owner:
            turns=owner["turns"]
            def copy_turn(turn):
                return {**turn,**{key:collection(turn[key]) for key in ("files","paths","writes","edits","events","runs") if key in turn}}
            target["turns"]=({tid:copy_turn(turn) for tid,turn in turns.items() if tid in kept_turns}
                             if isinstance(turns,dict) else
                             [copy_turn(turn) for turn in turns if turn.get("id",turn_id(turn)) in kept_turns])
    claims=[]
    for claim in depth.get("claims",[]):
        converted=record(claim)
        if converted is None and claim.get("turn_id") in kept_turns and not any(k in claim for k in ("path","file","nodeid","files","nodeids")):
            converted=dict(claim)
        if converted is not None:
            for key in ("matching_same_turn_runs","nearby_prior_run_candidates"):
                if key in converted:
                    converted[key]=[rid for rid in converted[key] if rid in runs]
            claims.append(converted)
    depth["claims"]=claims
    out["pytestDepth"]=depth
    if "dataset" in bundle:
        out["dataset"]=dataset
    else:
        out.update({k:dataset[k] for k in ("mapFiles","fileLifetimes","testSources","references","events","sessions")})
    return out


def build_group3_bundle(store, *, cloud_tpp_hint: dict | None = None, subdir=None,
                        on_progress: Callable[[int, int], None] | None = None) -> dict:
    """Build a complete Group3-compatible visualization bundle from `store`."""
    if on_progress:
        on_progress(0,1)
    raw_events = store.events()
    progress_total=max(1,len(raw_events)*3)
    as_of_sequence = raw_events[-1]["sequence"] if raw_events else 0
    cfg = settings(store)
    cfg = {**cfg, "_generated_dirs": sorted(generated_dirs(store, cfg)), "_git_ignored": ignored_paths(store, cfg)}
    engine_modules = tuple(cfg.get("engine_modules") or ())

    # 1. Read blobs helper with local memoization
    blob_text_cache: dict[str, str | None] = {}

    def read_text_blob(blob_hash: str | None) -> str | None:
        if not blob_hash:
            return None
        if blob_hash not in blob_text_cache:
            try:
                txt, _ = decode(store.read_blob(blob_hash))
            except (OSError, ValueError):
                txt = None
            blob_text_cache[blob_hash] = txt
        return blob_text_cache[blob_hash]

    # 2. Discover sessions
    sessions_map: dict[str, dict] = {}
    for ev in raw_events:
        sid = ev.get("session_id")
        if ev["event_type"] == "session.started" and sid:
            p = ev["payload"]
            sessions_map[sid] = {
                "id": sid,
                "title": p.get("title") or sid[:12],
                "role": "Codex 会话",
                "started_at": _iso_point(ev),
            }
        elif sid and sid not in sessions_map:
            sessions_map[sid] = {
                "id": sid,
                "title": sid[:16],
                "role": "Codex 会话",
                "started_at": _iso_point(ev),
            }

    default_session = next(iter(sessions_map), "workspace-local")
    if not sessions_map:
        first_ts = _iso_point(raw_events[0]) if raw_events else datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        sessions_map[default_session] = {
            "id": default_session,
            "title": f"{store.project.name} 工作区",
            "role": "本地采集",
            "started_at": first_ts,
        }

    sessions_list = sorted(sessions_map.values(), key=lambda s: s["started_at"])

    # 3. Reconstruct file versions, lifetimes, symbol inventories, and current texts
    map_files: dict[str, str] = {}
    file_lifetimes: dict[str, list[dict]] = defaultdict(list)
    version_blobs: dict[str, tuple[str, str | None]] = {}  # version_id -> (path, blob_hash)
    latest_files: dict[str, tuple[str | None, str | None, str | None]] = {}  # path -> (text, version_id, file_id)
    symbol_inventories: dict[str, list] = defaultdict(list)
    excluded_paths = set()

    earliest_ts = (
        min((_iso_point(e) for e in raw_events), key=_epoch_ms)
        if raw_events
        else datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    )

    for progress_index,ev in enumerate(raw_events):
        if on_progress and progress_index%25==0:
            on_progress(progress_index,progress_total)
        etype = ev["event_type"]
        p = ev["payload"]
        ts = _iso_point(ev)
        if etype in ("file.observed", "file.modified") and p.get("update_head"):
            path = p["path"].replace("\\", "/")
            if not allowed(store, path, cfg):
                excluded_paths.add(path)
                continue
            if path.endswith("/conftest.py") or path == "conftest.py":
                pass
            vid = p.get("version_id")
            bhash = p.get("blob_hash")
            fid = p.get("file_id")
            if vid:
                version_blobs[vid] = (path, bhash)
            exists = vid is not None and p.get("new_exists", True) is not False
            role = "test" if is_test_file(path) else "product"
            if path != "conftest.py" and not path.endswith("/conftest.py"):
                map_files[path] = role
            life_ts = earliest_ts if etype == "file.observed" else ts
            file_lifetimes[path].append({"at": life_ts, "present": bool(exists)})

            txt = read_text_blob(bhash) if exists else None
            if exists:
                latest_files[path] = (txt, vid, fid)
            else:
                latest_files.pop(path, None)

            if path.endswith(".py"):
                sid = ev.get("session_id") or "all"
                inv_names = sorted({name for name, _, _ in _ast_qual_symbols(txt)}) if txt is not None else None
                symbol_inventories[path.lower()].append([life_ts, "all", inv_names])
                if sid != "all":
                    symbol_inventories[path.lower()].append([life_ts, sid, inv_names])

    # Conftest helper text if any
    conftest_text = None
    for cpath in ("tests/conftest.py", "conftest.py"):
        if cpath in latest_files and latest_files[cpath][0]:
            conftest_text = latest_files[cpath][0]
            break

    # 4. Analyze Python test files for static targets, test sources, and D0-D4 AST depths
    # Also detect product modules that encapsulate real engines (e.g., `storage/run_store.py` importing `sqlite3`)
    inferred_engines = set(engine_modules)
    for path, (txt, _vid, _fid) in latest_files.items():
        if not path.endswith(".py") or map_files.get(path) == "test" or not txt:
            continue
        try:
            ptree = ast.parse(txt)
        except (SyntaxError, ValueError):
            continue
        pmods = set()
        for n in ast.walk(ptree):
            if isinstance(n, ast.Import):
                for al in n.names:
                    pmods.add(al.name)
            elif isinstance(n, ast.ImportFrom) and n.module:
                pmods.add(n.module)
        if any(m == pat or m.startswith(pat + ".") for m in pmods for pat in ENGINE_MODULES):
            inferred_engines.add(path[:-3].replace("/", "."))
    engine_modules = tuple(sorted(inferred_engines))

    test_sources: dict[str, dict] = {}
    discovered_by_file: dict[str, list[dict]] = {}
    discovered_by_nodeid: dict[str, dict] = {}
    references_map: dict[tuple[str, str], list[dict]] = defaultdict(list)
    analysis_symbols = {}

    for progress_index,(path, (txt, vid, fid)) in enumerate(latest_files.items()):
        if on_progress and progress_index%25==0:
            on_progress(len(raw_events)+int(len(raw_events)*progress_index/max(1,len(latest_files))),progress_total)
        if not path.endswith(".py") or map_files.get(path) != "test" or not txt:
            continue
        test_sources[path] = {
            "text": txt,
            "blob": vid or "",
            "revision": vid or "head",
            "at": earliest_ts,
        }
        items = analyze_test_file(
            path,
            txt,
            latest_files,
            test_version_id=vid or "head",
            engine_modules=engine_modules,
            conftest_text=conftest_text,
            symbol_cache=analysis_symbols,
        )
        discovered_by_file[path] = items
        for item in items:
            discovered_by_nodeid[item["nodeid"]] = item
            discovered_by_nodeid.setdefault(item["base_nodeid"], item)
            for target_path, (line_no, sym_name) in item["targets"].items():
                references_map[(path, target_path)].append({
                    "at": earliest_ts,
                    "type": "static_reference",
                    "symbol": sym_name,
                    "excerpt": f"{item['nodeid']} -> {sym_name} (L{line_no})",
                })

    # 5. Pre-index explicit conversation turns & align untagged local work rounds
    explicit_turns: dict[str, dict] = {}
    for ev in raw_events:
        raw_tid = ev.get("turn_id")
        if not raw_tid:
            continue
        sid = ev.get("session_id") or default_session
        tid = _clean_turn_id(raw_tid, sid, ev["sequence"])
        info = explicit_turns.setdefault(
            tid,
            {
                "tid": tid,
                "sid": sid,
                "explicit_times": [],
                "fallback_times": [],
                "ended": False,
            },
        )
        if ev.get("timestamp"):
            info["explicit_times"].append(ev["timestamp"])
        elif ev.get("observed_at"):
            info["fallback_times"].append(ev["observed_at"])
        if ev["event_type"] == "turn.ended" or (
            ev["event_type"] == "message.completed" and (ev.get("payload") or {}).get("role") == "assistant"
        ):
            info["ended"] = True

    for info in explicit_turns.values():
        pool = info["explicit_times"] or info["fallback_times"] or [earliest_ts]
        start_iso = min(pool, key=_epoch_ms)
        end_iso = max(pool, key=_epoch_ms)
        info["start_iso"] = start_iso
        info["end_iso"] = end_iso
        info["start_ms"] = _epoch_ms(start_iso)
        info["end_ms"] = _epoch_ms(end_iso)

    sorted_explicit = sorted(explicit_turns.values(), key=lambda x: x["start_ms"])

    def _effective_ts(ev: dict, tid: str | None) -> str:
        if ev.get("timestamp"):
            return ev["timestamp"]
        if tid and tid in explicit_turns and ev["event_type"].startswith("history."):
            return explicit_turns[tid]["end_iso"]
        return _iso_point(ev)

    # Assign untagged (`turn_id is None`) work events: snap into matching explicit turn windows, else coalesce by 4-min bursts
    WORK_EVENT_TYPES = {"file.modified", "run.started", "codex.pytest_observed", "history.pytest_result"}
    untagged_work = []
    for ev in raw_events:
        if ev.get("turn_id"):
            continue
        et = ev["event_type"]
        if et not in WORK_EVENT_TYPES:
            continue
        if et == "file.modified" and not (ev.get("payload") or {}).get("update_head"):
            continue
        untagged_work.append((_epoch_ms(_iso_point(ev)), ev["sequence"], ev))
    untagged_work.sort(key=lambda item: (item[0], item[1]))

    # Inspect complete bursts before assigning turns: a run may follow its edits.
    run_burst_sequences: set[int] = set()
    burst_work = untagged_work + [
        (_epoch_ms(_iso_point(ev)), ev["sequence"], ev) for ev in raw_events
        if ev.get("turn_id") and ev["event_type"] in WORK_EVENT_TYPES - {"file.modified"}
    ]
    burst_work.sort(key=lambda item: (item[0], item[1]))
    burst = []
    for work in burst_work:
        if burst and work[0] - burst[-1][0] > 240_000.0:
            if any(item[2]["event_type"] != "file.modified" for item in burst):
                run_burst_sequences.update(item[1] for item in burst)
            burst = []
        burst.append(work)
    if any(item[2]["event_type"] != "file.modified" for item in burst):
        run_burst_sequences.update(item[1] for item in burst)
    ignored_edit_sequences: set[int] = set()

    seq_to_turn_session: dict[int, tuple[str, str]] = {}
    local_sid = "workspace-local" if any(k != "workspace-local" for k in sessions_map) else default_session
    burst_idx = 0
    burst_last_ms: float | None = None
    burst_tid: str | None = None
    local_round_first_iso: str | None = None
    synthetic_local_turns: list[str] = []

    for t_ms, seq, ev in untagged_work:
        matched_info = None
        # 1) Inside `[start - 5s, end + 25s]` of an explicit turn
        containing = [
            inf for inf in sorted_explicit
            if (inf["start_ms"] - 5_000.0) <= t_ms <= (inf["end_ms"] + 25_000.0)
        ]
        if containing:
            matched_info = min(containing, key=lambda inf: abs(t_ms - inf["start_ms"]))
        else:
            # 2) Active un-ended turn within 10 minutes where no newer turn started yet
            open_candidates = [
                inf for idx, inf in enumerate(sorted_explicit)
                if not inf["ended"]
                and 0.0 <= (t_ms - inf["end_ms"]) <= 600_000.0
                and (idx + 1 == len(sorted_explicit) or t_ms < sorted_explicit[idx + 1]["start_ms"])
            ]
            if open_candidates:
                matched_info = open_candidates[-1]
                matched_info["end_ms"] = max(matched_info["end_ms"], t_ms)

        if matched_info is not None:
            seq_to_turn_session[seq] = (matched_info["sid"], matched_info["tid"])
        else:
            if explicit_turns and ev["event_type"] == "file.modified" and seq not in run_burst_sequences:
                ignored_edit_sequences.add(seq)
                continue
            if burst_tid is None or burst_last_ms is None or (t_ms - burst_last_ms) > 240_000.0:
                burst_idx += 1
                burst_tid = f"{local_sid}-r{burst_idx}"
                synthetic_local_turns.append(burst_tid)
                if local_round_first_iso is None:
                    local_round_first_iso = _iso_point(ev)
            burst_last_ms = t_ms
            seq_to_turn_session[seq] = (local_sid, burst_tid)

    raw_events = [ev for ev in raw_events if ev["sequence"] not in ignored_edit_sequences]

    if synthetic_local_turns and local_sid not in sessions_map:
        sessions_map[local_sid] = {
            "id": local_sid,
            "title": f"{store.project.name} 本机实测",
            "role": "本地采集",
            "started_at": local_round_first_iso or earliest_ts,
        }
    sessions_list = sorted(sessions_map.values(), key=lambda s: s["started_at"])

    def resolve_turn_session(ev: dict) -> tuple[str, str]:
        seq = ev["sequence"]
        if seq in seq_to_turn_session:
            return seq_to_turn_session[seq]
        sid = ev.get("session_id") or default_session
        raw_tid = ev.get("turn_id")
        if raw_tid:
            return sid, _clean_turn_id(raw_tid, sid, seq)
        return sid, _clean_turn_id(None, sid, seq)

    # Build turn-aligned events, dialogues, writes, and symbol edits
    view_events: list[dict] = []
    dialogues: dict[str, dict] = {}
    writes: dict[str, list] = defaultdict(list)
    symbol_edits: dict[str, dict] = defaultdict(dict)
    patched_in_turn: set[tuple[str, str]] = set()
    modified_in_turn: set[tuple[str, str]] = set()

    patch_turns: dict[str, list[tuple[str, float]]] = defaultdict(list)
    for ev in raw_events:
        et = ev["event_type"]
        if et == "codex.patch_observed":
            sid, tid = resolve_turn_session(ev)
            t_ms = _epoch_ms(_effective_ts(ev, tid))
            for ch in ev["payload"].get("changes") or []:
                pnorm = ch["path"].replace("\\", "/")
                patched_in_turn.add((tid, pnorm))
                patch_turns[pnorm].append((tid, t_ms))
        elif et == "file.modified" and (ev.get("payload") or {}).get("update_head"):
            _, tid = resolve_turn_session(ev)
            pnorm = ev["payload"]["path"].replace("\\", "/")
            if (tid, pnorm) not in patched_in_turn:
                modified_in_turn.add((tid, pnorm))

    seen_turns: set[str] = set()

    def ensure_turn_marker(tid: str, sid: str, ts: str):
        if tid not in seen_turns:
            seen_turns.add(tid)
            marker_ts = explicit_turns[tid]["start_iso"] if tid in explicit_turns else ts
            view_events.append({
                "id": f"{tid}:turn",
                "turn": tid,
                "session": sid,
                "type": "turnStart",
                "time": marker_ts,
                "summary": "轮次开始",
                "files": [],
            })

    for ev in raw_events:
        seq = ev["sequence"]
        etype = ev["event_type"]
        p = ev["payload"]
        sid, tid = resolve_turn_session(ev)
        ts = _effective_ts(ev, tid)

        if etype == "message.received" and p.get("role") == "user":
            ensure_turn_marker(tid, sid, ts)
            txt = p.get("text") or ""
            dialogues.setdefault(tid, {"prompt": txt, "reply": "", "explicitFinal": True})["prompt"] = txt
            view_events.append({
                "id": f"{tid}:user:{seq}",
                "turn": tid,
                "session": sid,
                "type": "userMessage",
                "time": ts,
                "summary": txt.splitlines()[0][:80] if txt else "用户提问",
                "input": txt,
                "files": [],
            })
        elif etype == "message.completed" and p.get("role") == "assistant":
            ensure_turn_marker(tid, sid, ts)
            txt = p.get("text") or ""
            d = dialogues.setdefault(tid, {"prompt": "", "reply": "", "explicitFinal": True})
            d["reply"] = (d["reply"] + "\n\n" + txt).strip() if d["reply"] else txt
            view_events.append({
                "id": f"{tid}:agent:{seq}",
                "turn": tid,
                "session": sid,
                "type": "agentMessage",
                "time": ts,
                "summary": "Agent 回答",
                "output": txt,
                "files": [],
            })
        elif etype == "codex.patch_observed":
            ensure_turn_marker(tid, sid, ts)
            ev_id = f"{tid}:patch:{seq}"
            ev_files = []
            for ch in p.get("changes") or []:
                cpath = ch["path"].replace("\\", "/")
                if cpath not in map_files and cpath != "conftest.py" and not cpath.endswith("/conftest.py"):
                    map_files[cpath] = "test" if is_test_file(cpath) else "product"
                    file_lifetimes[cpath].append({"at": ts, "present": ch.get("action") != "delete"})
                diff_txt = ch.get("diff") or ""
                cur_txt = latest_files.get(cpath, (None, None, None))[0]
                hits = _attribute_diff_to_symbols(
                    cur_txt if ch.get("action") == "delete" else None,
                    cur_txt if ch.get("action") != "delete" else None,
                    diff_txt,
                    cpath.endswith(".py"),
                    ch.get("action") or "update",
                )
                symbol_edits[ev_id][cpath.lower()] = hits
                writes[tid].append([ts, cpath])
                ev_files.append({"path": cpath, "action": ch.get("action") or "update", "diff": diff_txt})
            if ev_files:
                view_events.append({
                    "id": ev_id,
                    "turn": tid,
                    "session": sid,
                    "type": "fileChange",
                    "time": ts,
                    "summary": ", ".join(f["path"] for f in ev_files[:3]),
                    "files": ev_files,
                })
        elif etype == "history.file_reference":
            cpath = (p.get("path") or "").replace("\\", "/")
            if not cpath or (tid, cpath) in modified_in_turn or (tid, cpath) in patched_in_turn:
                continue
            ensure_turn_marker(tid, sid, ts)
            ev_id = f"{tid}:href:{seq}"
            op = {"add": "add", "create": "add", "delete": "delete"}.get(p.get("operation"), "update")
            if cpath not in map_files and cpath != "conftest.py" and not cpath.endswith("/conftest.py"):
                map_files[cpath] = "test" if is_test_file(cpath) else "product"
                file_lifetimes[cpath].append({"at": ts, "present": op != "delete"})
            diff_txt = p.get("diff") or ""
            cur_txt = latest_files.get(cpath, (None, None, None))[0]
            hits = _attribute_diff_to_symbols(
                cur_txt if op == "delete" else None,
                cur_txt if op != "delete" else None,
                diff_txt,
                cpath.endswith(".py"),
                op,
            )
            symbol_edits[ev_id][cpath.lower()] = hits
            writes[tid].append([ts, cpath])
            view_events.append({
                "id": ev_id,
                "turn": tid,
                "session": sid,
                "type": "fileChange",
                "time": ts,
                "summary": cpath,
                "files": [{"path": cpath, "action": op, "diff": diff_txt}],
            })
        elif etype == "file.modified" and p.get("update_head"):
            cpath = p["path"].replace("\\", "/")
            t_ms = _epoch_ms(ts)
            if (tid, cpath) in patched_in_turn or any(abs(t_ms - pt_ms) <= 15000 for _, pt_ms in patch_turns.get(cpath, ())):
                continue
            ensure_turn_marker(tid, sid, ts)
            ev_id = f"{tid}:edit:{seq}"
            diff_info = p.get("diff") or {}
            diff_txt = read_text_blob(diff_info.get("diff_blob")) or ""
            before_txt = read_text_blob(p.get("before_hash"))
            after_txt = read_text_blob(p.get("blob_hash"))
            op = {"create": "add", "delete": "delete"}.get(p.get("operation"), "update")
            hits = _attribute_diff_to_symbols(before_txt, after_txt, diff_txt, cpath.endswith(".py"), op)
            symbol_edits[ev_id][cpath.lower()] = hits
            writes[tid].append([ts, cpath])
            view_events.append({
                "id": ev_id,
                "turn": tid,
                "session": sid,
                "type": "fileChange",
                "time": ts,
                "summary": cpath,
                "files": [{"path": cpath, "action": op, "diff": diff_txt}],
            })
        elif etype == "tool.ended" and p.get("tool_type") == "commandExecution":
            ensure_turn_marker(tid, sid, ts)
            view_events.append({
                "id": f"{tid}:cmd:{seq}",
                "turn": tid,
                "session": sid,
                "type": "commandExecution",
                "time": p.get("started_at") or ts,
                "summary": "命令执行",
                "input": {"command": p.get("command") or ""},
                "output": p.get("output") or "",
                "exit_code": p.get("exit_code"),
                "status": "completed",
                "cwd": p.get("cwd") or str(store.project),
                "tool_call_id": ev.get("tool_call_id") or p.get("call_id"),
                "started_at": p.get("started_at"),
                "ended_at": ts,
                "files": [],
            })

    if on_progress:
        on_progress(len(raw_events)*2,progress_total)

    # 6. Build pytestDepth catalog, runs, and claims (merging Tier 1 plugin runs + Tier 2/3 transcript/cache runs)
    catalog: list[list] = []
    catalog_index: dict[tuple, int] = {}

    def observed_definition(nodeid, cwd=None):
        from .verification import _relative
        file, sep, identity = nodeid.partition("::")
        rebased = _relative(file, cwd, store.project) if cwd else None
        if rebased and sep:
            candidate = rebased + "::" + identity
            definition = discovered_by_nodeid.get(candidate) or discovered_by_nodeid.get(candidate.split("[", 1)[0])
            if definition:
                return definition
        return discovered_by_nodeid.get(nodeid) or discovered_by_nodeid.get(nodeid.split("[", 1)[0])

    def intern_catalog(nodeid: str, level: int | None, targets: dict, version_tag: str | None, metadata=None) -> int:
        frozen_targets = tuple(sorted((k, v[0], v[1]) for k, v in (targets or {}).items()))
        key = (nodeid, level, frozen_targets, version_tag or "", json.dumps(metadata, sort_keys=True))
        if key not in catalog_index:
            catalog_index[key] = len(catalog)
            catalog.append([nodeid, level, targets or {}, version_tag, metadata or {}])
        return catalog_index[key]

    runs_out: dict[str, list] = {}
    plugin_run_windows: list[tuple[float, float]] = []
    plugin_sources = {}

    # 6a. Tier 1: Rich `pytest_plugin.py` runs (`run.started`)
    run_starts = [e for e in raw_events if e["event_type"] == "run.started" and e.get("run_id")]
    events_by_run: dict[str, list[dict]] = defaultdict(list)
    for ev in raw_events:
        if ev.get("run_id"):
            events_by_run[ev["run_id"]].append(ev)

    # Reuse symbol inventories and line lookups within this build across test executions.
    coverage_symbols = {}
    coverage_locations = {}
    for r_ev in run_starts:
        rid = r_ev["run_id"]
        sid, tid = resolve_turn_session(r_ev)
        r_seq = r_ev["sequence"]
        start_ts = _effective_ts(r_ev, tid)
        ensure_turn_marker(tid, sid, start_ts)

        r_events = events_by_run[rid]
        end_ev = next((e for e in reversed(r_events) if e["event_type"] == "run.ended"), None)
        end_ts = _effective_ts(end_ev, tid) if end_ev else start_ts
        plugin_run_windows.append((_epoch_ms(start_ts), _epoch_ms(end_ts)))

        exec_starts = [e for e in r_events if e["event_type"] == "execution.started" and e.get("execution_id")]
        ends_by_eid = {e["execution_id"]: e["payload"] for e in r_events if e["event_type"] == "execution.ended" and e.get("execution_id")}
        cov_by_eid = defaultdict(list)
        env_by_eid = defaultdict(list)
        for e in r_events:
            eid = e.get("execution_id")
            if not eid:
                continue
            if e["event_type"] == "coverage.recorded":
                cov_by_eid[eid].append(e["payload"])
            elif e["event_type"] == "environment.observed":
                env_by_eid[eid].append(e)

        entries = []
        outcomes_counter: dict[str, int] = defaultdict(int)
        for ex_ev in exec_starts:
            eid = ex_ev["execution_id"]
            xp = ex_ev["payload"]
            nodeid = xp["nodeid"].replace("\\", "/")
            tpath = (xp.get("path") or nodeid.split("::")[0]).replace("\\", "/")
            if tpath not in map_files:
                map_files[tpath] = "test"
                file_lifetimes[tpath].append({"at": start_ts, "present": True})

            end_p = ends_by_eid.get(eid) or {}
            raw_outcome = end_p.get("outcome") or "unknown"
            outcomes_counter[raw_outcome] += 1
            view_res = OUTCOME_TO_VIEW.get(raw_outcome, "unknown")

            dyn_targets = {}
            covered_product = False
            for cov in cov_by_eid.get(eid, ()):
                cpath = (cov.get("path") or "").replace("\\", "/")
                if not cpath or cpath == tpath or map_files.get(cpath) == "test":
                    continue
                covered_product = True
                if cpath not in map_files:
                    map_files[cpath] = "product"
                    file_lifetimes[cpath].append({"at": start_ts, "present": True})
                c_vid = cov.get("version_id")
                c_txt = read_text_blob(cov.get("loaded_hash")) or latest_files.get(cpath, (None, None, None))[0]
                symbol_key = (cpath, c_vid, c_txt)
                if symbol_key not in coverage_symbols:
                    pos_list = symbols(cpath, c_txt, c_vid or "head") if c_txt else []
                    coverage_symbols[symbol_key] = (pos_list, {s["symbol_id"]: s for s in pos_list})
                pos_list, sym_by_id = coverage_symbols[symbol_key]
                chosen_sym = None
                chosen_line = (cov.get("lines") or [1])[0]
                for hit in cov.get("symbols") or []:
                    cand = sym_by_id.get(hit["symbol_id"])
                    if cand and cand["kind"] in ("function", "class"):
                        chosen_sym = cand["name"]
                        chosen_line = hit["lines"][0] if hit.get("lines") else cand["start"]
                        break
                if not chosen_sym and pos_list:
                    location_key = (symbol_key, chosen_line)
                    if location_key not in coverage_locations:
                        coverage_locations[location_key] = location(pos_list, chosen_line)
                    loc = coverage_locations[location_key]
                    if loc and loc["kind"] in ("function", "class"):
                        chosen_sym = loc["name"]
                dyn_targets[cpath] = [chosen_line, chosen_sym or "<module>"]
                references_map[(tpath, cpath)].append({
                    "at": start_ts,
                    "type": "dynamic_coverage",
                    "symbol": chosen_sym or "<module>",
                    "excerpt": f"{nodeid} 动态覆盖 {len(cov.get('lines') or ())} 行",
                })

            static_def = discovered_by_nodeid.get(nodeid) or discovered_by_nodeid.get(nodeid.split("[", 1)[0])
            targets = dyn_targets or (static_def["targets"] if static_def else {})

            explicit_cls = classify(env_by_eid.get(eid, ()))
            if explicit_cls["depth"] != "unknown":
                level = int(explicit_cls["depth"][1])
            else:
                probe_signals = {"covered_product": covered_product}
                for env_e in env_by_eid.get(eid, ()):
                    if env_e["payload"].get("kind") == "runtime_probe":
                        for sig in env_e["payload"].get("signals") or ():
                            probe_signals[sig] = True
                t_vid = xp.get("test_version_id")
                t_txt = read_text_blob(version_blobs.get(t_vid, (None, None))[1]) if t_vid in version_blobs else latest_files.get(tpath, (None, None, None))[0]
                ast_cls = classify_test_ast(
                    t_txt,
                    nodeid=nodeid,
                    product_modules=[k[:-3].replace("/", ".") for k, v in map_files.items() if v == "product" and k.endswith(".py")],
                    engine_modules=engine_modules,
                    conftest_text=conftest_text,
                    runtime_signals=probe_signals,
                )
                level = ast_cls["level"]

            c_idx = intern_catalog(nodeid, level, targets, xp.get("test_version_id"),
                                   {"target_basis": "dynamic_coverage" if dyn_targets else "static_reference",
                                    "version_basis": "captured" if xp.get("test_version_id") else "unknown"})
            entries.append([c_idx, "collector_observed", view_res])

        if not entries and not any(v for k, v in outcomes_counter.items() if k != "deselected"):
            continue
        cmd_ev_id = f"{tid}:pgrun:{r_seq}"
        argv = r_ev["payload"].get("argv") or ["pytest"]
        out_preview = ""
        if end_ev and end_ev["payload"].get("stdout"):
            out_preview = read_text_blob(end_ev["payload"]["stdout"].get("blob_hash")) or ""
        view_events.append({
            "id": cmd_ev_id,
            "turn": tid,
            "session": sid,
            "type": "commandExecution",
            "time": start_ts,
            "summary": "pytest 运行",
            "input": {"command": " ".join(str(x) for x in argv)},
            "output": out_preview,
            "exit_code": (end_ev or {}).get("payload", {}).get("exit_code"),
            "status": "completed",
            "providedChecks": [],
            "files": [],
        })
        runs_out[rid] = [tid, start_ts, entries, 0, end_ts, dict(outcomes_counter), cmd_ev_id]
        plugin_sources[rid] = r_ev

    # Prefer exact call/run IDs. Autoloaders without call IDs may be associated
    # only when one enclosing pytest invocation has matching observed results;
    # keep that association explicitly marked as a candidate.
    def _exec_outcomes(out):
        return {k: v for k, v in (out or {}).items() if k != "deselected" and v}

    used_commands = set()
    for rid, run in runs_out.items():
        origin = plugin_sources[rid]
        r_s = _epoch_ms(run[1])
        r_e = _epoch_ms(run[4] or run[1])
        r_exec = _exec_outcomes(run[5])
        candidates = []
        for event in view_events:
            if event.get("type") != "commandExecution" or event["id"] == run[6] or event["id"] in used_commands:
                continue
            call = origin.get("tool_call_id")
            exact = bool(call and event.get("tool_call_id") == call)
            if not exact:
                if origin.get("session_id") and event.get("session") != origin["session_id"]:
                    continue
                ev_s = _epoch_ms(event.get("started_at") or event["time"])
                ev_e = _epoch_ms(event.get("ended_at") or event["time"])
                if not (ev_s - 1000 <= r_e and r_s <= ev_e + 1000):
                    continue
                checks = command_checks(event.get("input", {}).get("command", ""), event.get("output", ""), event.get("exit_code"))
                if len(checks) != 1 or checks[0]["runner"] != "pytest":
                    continue
                parsed = parse_pytest_output(event.get("output", ""))
                if not _exec_outcomes(parsed["outcomes"]) or _exec_outcomes(parsed["outcomes"]) != r_exec:
                    continue
            candidates.append((event, exact))
        exacts = [(e, x) for e, x in candidates if x]
        candidates = exacts or candidates
        if len(candidates) != 1:
            continue
        event, exact = candidates[0]
        used_commands.add(event["id"])
        synthetic_id = run[6]
        run[0], run[6] = event["turn"], event["id"]
        run.append({"runner": "pytest", "kind": "test", "unit": "instance", "source_event_id": event["id"],
                    "association": "call_id" if exact else "output_and_interval_candidate"})
        view_events[:] = [e for e in view_events if e["id"] != synthetic_id]
        event["checksParsed"] = True

    # 6b. Tier 2 & Tier 3: Transcript / Desktop-import / `.pytest_cache` runs
    known_test_paths = {p for p, role in map_files.items() if role == "test"}
    for ev in raw_events:
        if ev["event_type"] not in ("codex.pytest_observed", "history.pytest_result"):
            continue
        p = ev["payload"]
        sid, tid = resolve_turn_session(ev)
        eff_iso = _effective_ts(ev, tid)
        start_ts = p.get("started_at") or eff_iso
        end_ts = p.get("ended_at") or eff_iso
        s_ms = _epoch_ms(start_ts)
        e_ms = _epoch_ms(end_ts)
        # A nearby timestamp alone never proves two sources describe one run.
        call_id = ev.get("tool_call_id") or p.get("call_id")
        linked_command = next((e["id"] for e in view_events if call_id and e.get("tool_call_id") == call_id), None)
        if linked_command and linked_command in used_commands:
            continue

        ensure_turn_marker(tid, sid, start_ts)
        rid = ev.get("run_id") or f"crun_{ev['sequence']}"
        outcomes = {}
        for k, v in (p.get("outcomes") or {}).items():
            norm_k = "error" if str(k).lower().startswith("error") else str(k).lower()
            outcomes[norm_k] = outcomes.get(norm_k, 0) + int(v)
        node_outcomes = dict(p.get("node_outcomes") or {})
        if (not outcomes or not node_outcomes) and p.get("output"):
            reparsed = parse_pytest_output(p["output"])
            if not outcomes:
                outcomes = reparsed["outcomes"]
            if not node_outcomes:
                node_outcomes = reparsed["node_outcomes"]

        entries = []
        matched_nodeids = set()
        for n_id, raw_st in node_outcomes.items():
            d = observed_definition(n_id, p.get("cwd"))
            n_id = d["path"] + "::" + n_id.split("::", 1)[1] if d and "::" in n_id else n_id
            tpath = n_id.split("::", 1)[0]
            if tpath not in map_files:
                map_files[tpath] = "test"
                file_lifetimes[tpath].append({"at": start_ts, "present": True})
            level = d["level"] if d else None
            targets = d["targets"] if d else {}
            ver = d["version_id"] if d else None
            c_idx = intern_catalog(n_id, level, targets, ver, {"target_basis": "static_reference", "version_basis": "snapshot_candidate"})
            entries.append([c_idx, "command_or_output", OUTCOME_TO_VIEW.get(raw_st, "unknown")])
            matched_nodeids.add(n_id)
            if d:
                matched_nodeids.add(d["nodeid"])

        total_reported = sum(v for k, v in outcomes.items() if k != "deselected")
        missing_count = max(0, total_reported - len(entries))
        c_exec = _exec_outcomes(outcomes)
        if not entries and not c_exec:
            continue
        # Deduplicate against Tier 1 plugin runs from the same execution window & outcome counts.
        dup_tier1 = False
        for t1_rid, t1_origin in plugin_sources.items():
            t1_run = runs_out.get(t1_rid)
            if not t1_run or t1_run[0] != tid:
                continue
            t1_call = t1_origin.get("tool_call_id")
            if call_id and t1_call and call_id != t1_call:
                continue
            t1_s = _epoch_ms(t1_run[1])
            t1_e = _epoch_ms(t1_run[4] or t1_run[1])
            if (s_ms - 1000 <= t1_e and t1_s <= e_ms + 1000) and _exec_outcomes(t1_run[5]) == c_exec:
                dup_tier1 = True
                break
        if dup_tier1:
            if linked_command:
                used_commands.add(linked_command)
            continue
        call_id = ev.get("tool_call_id") or p.get("call_id")
        cmd_ev_id = next((e["id"] for e in view_events if call_id and e.get("tool_call_id") == call_id), None)
        if ev["event_type"] == "history.pytest_result":
            cmd_ev_id = f"{tid}:hpy:{ev['sequence']}"
            view_events.append({
                "id": cmd_ev_id,
                "turn": tid,
                "session": sid,
                "type": "commandExecution",
                "time": start_ts,
                "summary": "pytest 运行",
                "input": {"command": p.get("command") or "pytest"},
                "output": p.get("output") or "",
                "exit_code": p.get("exit_code"),
                "status": "completed",
                "providedChecks": [],
                "files": [],
            })
        runs_out[rid] = [tid, start_ts, entries, missing_count, end_ts, outcomes, cmd_ev_id]

    # 6c. Shared command adapters: unittest, standalone checks, builds, and other
    # runners. Both historical imports and live hooks reach this exact pathway.
    represented_events = {r[6] for r in runs_out.values() if len(r) > 6 and r[6]} | used_commands
    unittest_names = defaultdict(list)
    for definition in discovered_by_nodeid.values():
        nodeid = definition["nodeid"]
        path, *symbols_ = nodeid.split("::")
        if len(symbols_) < 2:
            continue
        module = path.removesuffix(".py").replace("/", ".")
        for prefix in {module, module.rsplit(".", 1)[-1]}:
            name = ".".join([prefix, *symbols_])
            if not any(d["nodeid"] == nodeid for d in unittest_names[name]):
                unittest_names[name].append(definition)

    for event in list(view_events):
        if event.get("type") != "commandExecution" or event["id"] in represented_events:
            continue
        checks = command_checks(event.get("input", {}).get("command", ""), event.get("output", ""), event.get("exit_code"),
                                cwd=event.get("cwd") or str(store.project), project=store.project,
                                test_paths={p for p, role in map_files.items() if role == "test"})
        if not checks:
            continue
        for index, check in enumerate(checks):
            entries = []
            if check["runner"] == "pytest":
                # The transcript adapter normally owns these. Preserve a summary
                # if a different transcript schema did not emit its rich record.
                parsed = parse_pytest_output(event.get("output", ""))
                check["outcomes"] = parsed["outcomes"]
                check["total"] = sum(v for k, v in parsed["outcomes"].items() if k != "deselected") or None
                check["unit"] = "instance"
                check["items"] = [{"identity": n, "result": OUTCOME_TO_VIEW.get(s, "unknown")} for n, s in parsed["node_outcomes"].items()]
                if not check["items"] and not _exec_outcomes(check["outcomes"]):
                    continue
                ev_s = _epoch_ms(event.get("started_at") or event["time"])
                ev_e = _epoch_ms(event.get("ended_at") or event["time"])
                v_exec = _exec_outcomes(check["outcomes"])
                ev_call = event.get("tool_call_id")
                if any(
                    runs_out.get(t1_rid) and runs_out[t1_rid][0] == event["turn"]
                    and not (ev_call and t1_origin.get("tool_call_id") and ev_call != t1_origin.get("tool_call_id"))
                    and _exec_outcomes(runs_out[t1_rid][5]) == v_exec
                    and (ev_s - 1000 <= _epoch_ms(runs_out[t1_rid][4] or runs_out[t1_rid][1])
                         and _epoch_ms(runs_out[t1_rid][1]) <= ev_e + 1000)
                    for t1_rid, t1_origin in plugin_sources.items()
                ):
                    continue
            for observed in check.get("items", []):
                identity = observed["identity"]
                candidates = unittest_names.get(identity, [])
                definition = candidates[0] if len(candidates) == 1 else observed_definition(identity, event.get("cwd"))
                path = definition["path"] if definition else identity.split("::")[0] if "::" in identity else ""
                if not path and observed.get("path"):
                    from .verification import _relative
                    path = _relative(observed["path"], event.get("cwd") or str(store.project), store.project) or ""
                if path and path not in map_files:
                    map_files[path] = "test"
                    file_lifetimes[path].append({"at": event["time"], "present": True})
                item_meta = {"file": path, "unit": "instance", "target_basis": "static_reference" if definition else "unknown",
                             "version_basis": "snapshot_candidate" if definition else "unknown", "result_basis": "output"}
                cidx = intern_catalog(definition["nodeid"] if definition else identity,
                                      definition["level"] if definition else None,
                                      definition["targets"] if definition else {},
                                      definition["version_id"] if definition else None, item_meta)
                entries.append([cidx, "command_or_output", observed["result"]])
            if check["unit"] == "check":
                paths = [p for p in check["paths"] if p in map_files]
                # One operation is one check, even when its command names N files.
                file = paths[0] if check["kind"] == "script" and paths else ""
                targets = {p: [1, "命令指定范围"] for p in paths if p != file}
                relation = "command_target"
                if file and file.endswith(".py") and file in latest_files:
                    # Script imports are source candidates, never dynamic coverage.
                    from .pytest_static import resolve_module_path
                    try:
                        script_tree = ast.parse(latest_files[file][0] or "")
                    except (SyntaxError, ValueError):
                        script_tree = None
                    for node in ast.walk(script_tree) if script_tree else ():
                        mods = [(node.module, node.level)] if isinstance(node, ast.ImportFrom) else [(a.name, 0) for a in node.names] if isinstance(node, ast.Import) else []
                        for module, level in mods:
                            target = resolve_module_path(module or "", level, file, latest_files)
                            if target and map_files.get(target) == "product":
                                targets[target] = [1, "模块导入"]
                                relation = "static_reference"
                metadata = {"file": file, "unit": "check", "target_basis": "command_target", "version_basis": "unknown"}
                metadata.update(target_basis=relation, version_basis="snapshot_candidate" if relation=="static_reference" else "unknown")
                cidx = intern_catalog((file + "::" if file else "") + check["label"],
                                      0 if check["kind"] == "static" else None, targets, None, metadata)
                entries.append([cidx, "command_or_output", check["status"]])
            total = check.get("total")
            metadata = {k: check[k] for k in ("runner", "kind", "unit", "label", "status", "proof", "compound", "exit_code")}
            metadata.update({"reported_total": total, "granularity": check.get("granularity", "case" if check.get("items") else "command"),
                             "source_event_id": event["id"], "version_basis": "snapshot_candidate" if check.get("items") else "unknown"})
            rid = f"verify_{event['id']}_{index}"
            runs_out[rid] = [event["turn"], event.get("started_at") or event["time"], entries,
                            max(0, total - len(entries)) if total is not None else 0,
                            event.get("ended_at") or event["time"], check["outcomes"], event["id"], metadata]
        represented_events.add(event["id"])

    runs_out = dict(sorted(runs_out.items(), key=lambda kv: _epoch_ms(kv[1][1])))

    # 6d. Populate concise factual notes for local-only / TPP synthetic rounds lacking chat text
    for stid in synthetic_local_turns:
        if stid in dialogues:
            continue
        round_files = sorted({w[1] for w in writes.get(stid, ())})
        round_runs = [r for r in runs_out.values() if r[0] == stid]
        parts = []
        if round_files:
            parts.append(f"文件变更（{len(round_files)}）：" + "、".join(round_files[:8]) + (" 等" if len(round_files) > 8 else ""))
        if round_runs:
            total_p = sum(int((r[5] or {}).get("passed", 0)) for r in round_runs)
            total_f = sum(int((r[5] or {}).get("failed", 0)) + int((r[5] or {}).get("error", 0)) for r in round_runs)
            parts.append(f"测试运行：{len(round_runs)} 次（{total_p} 通过" + (f"，{total_f} 失败" if total_f else "") + "）")
        if cloud_tpp_hint:
            parts.append(
                f"提示：检测到桌面端云端项目会话「{cloud_tpp_hint['title']}」（云端对话正文不自动落盘本机）。"
                "如需实时同步提问与 AI 声明，请在 Codex 中使用本地工作区会话，或在顶部会话菜单选择「导入桌面聊天记录 (.json)」。"
            )
        dialogues[stid] = {
            "prompt": "（本机实时采集轮次）",
            "reply": "\n".join(parts) if parts else "本机监控记录到的项目变更。",
            "explicitFinal": True,
        }

    # 7. Extract & link Claims
    claims_out = []
    runs_by_turn: dict[str, list[tuple[str, float]]] = defaultdict(list)
    runs_by_session: dict[str, list[tuple[str, float]]] = defaultdict(list)
    turn_to_session = {e["turn"]: e["session"] for e in view_events if "turn" in e}

    for rid, r_tuple in runs_out.items():
        rtid = r_tuple[0]
        rt_ms = _epoch_ms(r_tuple[4] or r_tuple[1])
        rsid = turn_to_session.get(rtid, default_session)
        runs_by_turn[rtid].append((rid, rt_ms))
        runs_by_session[rsid].append((rid, rt_ms))

    explicit_links: dict[str, list[str]] = defaultdict(list)
    for ev in raw_events:
        if ev["event_type"] == "claim.linked":
            cid = ev["payload"].get("claim_id")
            rid = ev["payload"].get("run_id") or ev.get("run_id")
            if cid and rid and rid in runs_out:
                explicit_links[cid].append(rid)

    for ev in raw_events:
        if ev["event_type"] != "claim.extracted":
            continue
        p = ev["payload"]
        sid, tid = resolve_turn_session(ev)
        ts = _effective_ts(ev, tid)
        ensure_turn_marker(tid, sid, ts)
        c_ms = _epoch_ms(ts)
        cid = p.get("claim_id")
        same_turn = explicit_links.get(cid) or [rid for rid, rt_ms in runs_by_turn.get(tid, ()) if rt_ms <= c_ms + 30_000]
        prior = [rid for rid, rt_ms in runs_by_session.get(sid, ()) if rt_ms <= c_ms and rid not in same_turn][-3:]
        claims_out.append({
            "claim_id": cid,
            "turn_id": tid,
            "at": ts,
            "text": p.get("text") or "",
            "reported_passes": int(p.get("claimed_passed") or 0),
            "matching_same_turn_runs": same_turn,
            "nearby_prior_run_candidates": prior,
            "source": {"source_id": p.get("message_id") or ev["event_id"], "line": 1},
        })

    if not view_events:
        init_tid = f"{default_session}-t0"
        view_events.append({
            "id": f"{init_tid}:turn",
            "turn": init_tid,
            "session": default_session,
            "type": "turnStart",
            "time": earliest_ts,
            "summary": "工作区已接入，等待 Codex 对话或测试运行",
            "files": [],
        })

    view_events.sort(key=lambda e: (_epoch_ms(e["time"]), 0 if e["type"] == "turnStart" else 1))
    for idx, ev in enumerate(view_events):
        ev["ordinal"] = idx

    references = [
        {
            "id": f"ref_{idx}",
            "source": src,
            "target": dst,
            "evidence": evs[:12],
        }
        for idx, ((src, dst), evs) in enumerate(sorted(references_map.items()))
    ]

    dataset_obj = {
        "project": store.project.name,
        "source": "TraceAtlas Collector",
        "historyComplete": False,
        "sharedWorkspace": True,
        "sessions": sessions_list,
        "events": view_events,
        "mapFiles": map_files,
        "fileLifetimes": dict(file_lifetimes),
        "references": references,
        "testSources": test_sources,
        "captureSummary": {"excludedFiles": len(excluded_paths), "generatedDirectories": sorted(generated_dirs(store, cfg)),
                           "history": "partial", "executionCoverage": "recorded_sources_only"},
    }
    # Apply the same policy to already-recorded changes; excluding baseline
    # files alone would allow old patch events to reintroduce generated files.
    for event in view_events:
        if event.get("files"):
            event["files"] = [f for f in event["files"] if not f.get("path") or allowed(store, f["path"], cfg)]

    noise={".traceatlas",".git",".venv","venv","__pycache__",".pytest_cache","node_modules",".idea",".vscode","dist","build"}
    subdirs=set()
    for path in map_files:
        parts=path.split("/")[:-1]
        if any(part.casefold() in noise for part in parts):
            continue
        for depth in (1,2):
            if len(parts)>=depth:
                subdirs.add("/".join(parts[:depth]))
    if on_progress:
        on_progress(progress_total,progress_total)
    built_bundle = {
        "subdirs": sorted(subdirs,key=lambda value:(value.casefold(),value))[:50],
        "activeSubdir": "",
        "as_of_sequence": as_of_sequence,
        "project_name": store.project.name,
        "project_path": str(store.project),
        "cloud_tpp_hint": cloud_tpp_hint,
        "dataset": dataset_obj,
        "pytestDepth": {
            "catalog": catalog,
            "runs": runs_out,
            "claims": claims_out,
        },
        "symbolEvidence": {
            "edits": dict(symbol_edits),
            "inventories": dict(symbol_inventories),
        },
        "dialogues": dialogues,
        "writes": dict(writes),
    }
    atlas_ignore_patterns = load_atlasignore(store.state)
    if atlas_ignore_patterns:
        built_bundle = apply_atlasignore(built_bundle, atlas_ignore_patterns)
    return filter_bundle_by_subdir(built_bundle, subdir, store=store)
