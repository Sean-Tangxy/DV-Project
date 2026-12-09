"""Static candidates and symbol-level test mapping for Python workspaces."""
from __future__ import annotations

import ast
from collections import defaultdict
from pathlib import PurePosixPath

from .depth import classify_test_ast
from .files import decode, symbols


def resolve_module_path(module, level, caller_path, available_paths):
    """Resolve an import module string to a workspace relative file path if unique."""
    caller_dir = PurePosixPath(caller_path).parent
    base_parts = list(caller_dir.parts) if caller_dir != PurePosixPath(".") else []
    candidates = []
    if level and level > 0:
        up = level - 1
        if up <= len(base_parts):
            prefix = base_parts[: len(base_parts) - up]
            mod_parts = module.split(".") if module else []
            rel = "/".join([*prefix, *mod_parts])
            if rel:
                candidates.extend((rel + ".py", rel + "/__init__.py"))
    elif module:
        rel = module.replace(".", "/")
        # Resolve within the nearest enclosing source root. A monorepo's root
        # need not be Python's import root; never pick the first global suffix.
        for depth in range(len(base_parts), -1, -1):
            scope = "/".join(base_parts[:depth])
            prefix = scope + "/" if scope else ""
            local = []
            for root_prefix in ("", "src/", "lib/", "app/"):
                local.extend((prefix + root_prefix + rel + ".py", prefix + root_prefix + rel + "/__init__.py"))
            hits = [p for p in dict.fromkeys(local) if p in available_paths and p != caller_path]
            if hits:
                return hits[0] if len(hits) == 1 else None
    hits = [p for p in dict.fromkeys(candidates) if p in available_paths and p != caller_path]
    return hits[0] if len(hits) == 1 else None


def _collect_imports(nodes):
    imports = defaultdict(list)
    for stmt in nodes:
        if isinstance(stmt, ast.ImportFrom):
            for alias in stmt.names:
                if alias.name == "*":
                    continue
                imports[alias.asname or alias.name].append((stmt.module or "", alias.name, stmt.level or 0))
        elif isinstance(stmt, ast.Import):
            for alias in stmt.names:
                local = alias.asname or alias.name.split(".")[0]
                imports[local].append((alias.name, None, 0))
    return imports


def _symbol_lookup(positions, wanted, method=None):
    """Find best matching symbol in target file AST positions."""
    funcs_and_classes = [s for s in positions if s["kind"] in ("function", "class")]
    if method and wanted:
        qual = f"{wanted}.{method}"
        exact_qual = [s for s in funcs_and_classes if s["name"] == qual]
        if len(exact_qual) == 1:
            return exact_qual[0]
    if wanted:
        exact = [s for s in funcs_and_classes if s["name"] == wanted or s["name"].split(".")[-1] == wanted]
        if len(exact) == 1:
            return exact[0]
        # Prefer top-level definition if multiple match short name
        top = [s for s in exact if "." not in s["name"]]
        if len(top) == 1:
            return top[0]
        any_match = [s for s in positions if s["name"] == wanted]
        if len(any_match) == 1:
            return any_match[0]
    if funcs_and_classes:
        return None
    return positions[0] if positions else None


def _extract_param_ids(decorator_list):
    """Estimate static parametrize multiplier and safe case labels when literal."""
    cases = [None]
    for dec in decorator_list:
        if not isinstance(dec, ast.Call):
            continue
        func = dec.func
        name = func.attr if isinstance(func, ast.Attribute) else (func.id if isinstance(func, ast.Name) else "")
        if name != "parametrize" or len(dec.args) < 2:
            continue
        values = dec.args[1]
        ids_kw = next((kw.value for kw in dec.keywords if kw.arg == "ids"), None)
        explicit_ids = None
        if isinstance(ids_kw, (ast.List, ast.Tuple)) and all(
            isinstance(x, ast.Constant) and isinstance(x.value, str) for x in ids_kw.elts
        ):
            explicit_ids = [x.value for x in ids_kw.elts]
        if isinstance(values, (ast.List, ast.Tuple, ast.Set)) and values.elts:
            labels = []
            for idx, elt in enumerate(values.elts):
                if explicit_ids and idx < len(explicit_ids):
                    labels.append(explicit_ids[idx])
                elif isinstance(elt, ast.Constant) and isinstance(elt.value, (str, int, float, bool)):
                    labels.append(str(elt.value))
                else:
                    labels.append(f"case{idx}")
            cases = [f"{prev}-{lbl}" if prev else lbl for prev in cases for lbl in labels]
    return cases


class StaticIndex:
    def __init__(self, store, rows):
        self.store = store
        self.rows = {r["path"]: r for r in rows}
        self.cache = {}

    def parse(self, path):
        if path not in self.cache:
            r = self.rows[path]
            text, _ = decode(self.store.read_blob(r["blob_hash"]))
            try:
                tree = ast.parse(text) if text is not None else None
            except (SyntaxError, ValueError):
                tree = None
            self.cache[path] = (tree, symbols(path, text, r["version_id"]))
        return self.cache[path]

    def candidates(self, meta, name):
        path, version = meta["path"], meta["test_version_id"]
        if not path or not version or path not in self.rows:
            return []
        tree, _ = self.parse(path)
        if tree is None:
            return []
        line = meta["line"]
        target = next(
            (
                n for n in ast.walk(tree)
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                and n.name == name
                and line is not None
                and min([n.lineno, *(d.lineno for d in n.decorator_list)]) <= line <= n.end_lineno
            ),
            None,
        )
        if not target:
            return []
        imports = _collect_imports(tree.body)
        fn_imports = _collect_imports([n for n in ast.walk(target) if isinstance(n, (ast.Import, ast.ImportFrom))])
        for k, v in fn_imports.items():
            imports[k] = v

        # Track simple `instance = ImportedClass(...)` bindings inside the test
        instance_types = {}
        for sub in ast.walk(target):
            if isinstance(sub, ast.Assign) and len(sub.targets) == 1 and isinstance(sub.targets[0], ast.Name):
                if isinstance(sub.value, ast.Call):
                    if isinstance(sub.value.func, ast.Name) and sub.value.func.id in imports:
                        instance_types[sub.targets[0].id] = sub.value.func.id

        local = {a.arg for a in ast.walk(target) if isinstance(a, ast.arg)}
        local.update(
            n.id for n in ast.walk(target)
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store) and n.id not in instance_types
        )
        refs = {}
        for n in ast.walk(target):
            method = None
            if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name):
                if n.value.id in instance_types:
                    key = instance_types[n.value.id]
                    attr = None
                    method = n.attr
                else:
                    key, attr = n.value.id, n.attr
            elif isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load):
                key, attr = n.id, None
            else:
                continue
            if key in local or len(imports.get(key, [])) != 1:
                continue
            module, imported_name, level = imports[key][0]
            project_path = None
            wanted = imported_name or attr
            if module and not imported_name and attr:
                # Could be `from pkg import submodule; submodule.func()` OR `import pkg.mod; ...`
                sub_path = resolve_module_path(f"{module}.{attr}", level, path, self.rows)
                if sub_path:
                    project_path = sub_path
                    wanted = None
            if not project_path:
                project_path = resolve_module_path(module or (imported_name or ""), level, path, self.rows)
                if project_path and not module and imported_name:
                    wanted = attr
            if not project_path or not (wanted or method):
                continue
            row = self.rows[project_path]
            _, positions = self.parse(project_path)
            sym = _symbol_lookup(positions, wanted, method=method)
            resolved_name = sym["name"] if sym else (f"{wanted}.{method}" if wanted and method else wanted)
            stamp = (project_path, resolved_name, n.lineno)
            refs[stamp] = {
                "test_id": meta["test_id"],
                "test_version_id": version,
                "source_path": path,
                "source_line": n.lineno,
                "target_path": project_path,
                "file_id": row["file_id"],
                "version_id": row["version_id"],
                "symbol_id": sym["symbol_id"] if sym else None,
                "symbol_line": sym["start"] if sym else 1,
                "name": resolved_name,
                "relation_type": "static_reference",
                "status": "candidate",
                "basis": "versioned AST import and symbol call resolution",
            }
        return list(refs.values())


def analyze_test_file(test_path, source_text, project_files, *, test_version_id="static", engine_modules=(), conftest_text=None, symbol_cache=None):
    """Analyze a Python test file against current workspace Python texts (`{path: (text, version_id, file_id)}`).

    Returns a list of discovered test definitions with static target mappings and D0-D4 depth info.
    """
    if not source_text:
        return []
    try:
        tree = ast.parse(source_text)
    except (SyntaxError, ValueError):
        return []

    parsed_targets = {}
    product_module_roots = set()
    for p, (txt, vid, fid) in project_files.items():
        if p == test_path or not p.endswith(".py"):
            continue
        stem = p[:-3]
        if stem.endswith("/__init__"):
            stem = stem[:-9]
        for prefix in ("src/", "lib/", "app/"):
            if stem.startswith(prefix):
                stem = stem[len(prefix):]
        if stem:
            product_module_roots.add(stem.split("/")[0])
            product_module_roots.add(stem.replace("/", "."))
        cache_key = (p, vid, txt)
        if symbol_cache is None:
            positions = symbols(p, txt, vid or "v0")
        else:
            if cache_key not in symbol_cache:
                symbol_cache[cache_key] = symbols(p, txt, vid or "v0")
            positions = symbol_cache[cache_key]
        parsed_targets[p] = (txt, vid, fid, positions)

    file_imports = _collect_imports(tree.body)
    available = set(project_files)

    def map_function_targets(fn_node, cls_node=None):
        imports = defaultdict(list, {k: list(v) for k, v in file_imports.items()})
        scopes = [fn_node]
        if cls_node is not None:
            for item in cls_node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name in ("setup_method", "setUp"):
                    scopes.append(item)
        # Also include pytest fixture parameters, usefixtures, and transitively called helpers
        helpers_by_name = {
            n.name: n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and not n.name.startswith("test_")
        }
        seen_scopes = {id(s) for s in scopes}
        queue = list(scopes)
        while queue:
            cur = queue.pop(0)
            param_names = [
                a.arg for a in (
                    list(cur.args.posonlyargs) + list(cur.args.args) + list(cur.args.kwonlyargs)
                )
            ]
            for dec in getattr(cur, "decorator_list", ()):
                if isinstance(dec, ast.Call):
                    fname = dec.func.attr if isinstance(dec.func, ast.Attribute) else (dec.func.id if isinstance(dec.func, ast.Name) else "")
                    if fname == "usefixtures":
                        for arg in dec.args:
                            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                                param_names.append(arg.value)
            for pname in param_names:
                helper = helpers_by_name.get(pname)
                if helper is not None and id(helper) not in seen_scopes:
                    seen_scopes.add(id(helper))
                    scopes.append(helper)
                    queue.append(helper)
            for sub in ast.walk(cur):
                if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Name) and sub.func.id in helpers_by_name:
                    helper = helpers_by_name[sub.func.id]
                    if id(helper) not in seen_scopes:
                        seen_scopes.add(id(helper))
                        scopes.append(helper)
                        queue.append(helper)

        targets = {}
        for scope in scopes:
            inner = _collect_imports([n for n in ast.walk(scope) if isinstance(n, (ast.Import, ast.ImportFrom))])
            for k, v in inner.items():
                imports[k] = v
            instance_types = {}
            for sub in ast.walk(scope):
                if isinstance(sub, ast.Assign) and len(sub.targets) == 1 and isinstance(sub.targets[0], ast.Name):
                    if isinstance(sub.value, ast.Call) and isinstance(sub.value.func, ast.Name) and sub.value.func.id in imports:
                        instance_types[sub.targets[0].id] = sub.value.func.id

            local = {a.arg for a in ast.walk(scope) if isinstance(a, ast.arg)}
            local.update(
                n.id for n in ast.walk(scope)
                if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store) and n.id not in instance_types
            )

            for n in ast.walk(scope):
                method = None
                if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name):
                    if n.value.id in instance_types:
                        key, attr, method = instance_types[n.value.id], None, n.attr
                    else:
                        key, attr = n.value.id, n.attr
                elif isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load):
                    key, attr = n.id, None
                else:
                    continue
                if key in local or len(imports.get(key, [])) != 1:
                    continue
                module, imported_name, level = imports[key][0]
                wanted = imported_name or attr
                project_path = resolve_module_path(module or (imported_name or ""), level, test_path, available)
                if project_path and not module and imported_name:
                    wanted = attr
                if not project_path or project_path not in parsed_targets:
                    continue
                _, _, _, positions = parsed_targets[project_path]
                sym = _symbol_lookup(positions, wanted, method=method)
                if sym and sym["kind"] in ("function", "class"):
                    targets[project_path] = [sym["start"], sym["name"]]
                elif project_path not in targets:
                    fallback = wanted or "<module>"
                    targets[project_path] = [sym["start"] if sym else 1, fallback]
        return targets

    web_exts = {".html", ".htm", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".css"}
    web_by_name = defaultdict(list)
    for p in available:
        if p == test_path:
            continue
        pp = PurePosixPath(p)
        if pp.suffix.lower() in web_exts:
            web_by_name[pp.name].append(p)

    def augment_browser_web_targets(targets, depth_level):
        if depth_level != 4 or not web_by_name:
            return targets
        referenced_strings = set()
        for tp in list(targets):
            txt = parsed_targets.get(tp, (None,))[0]
            if not txt:
                continue
            try:
                ptree = ast.parse(txt)
            except (SyntaxError, ValueError):
                continue
            for n in ast.walk(ptree):
                if isinstance(n, ast.Constant) and isinstance(n.value, str) and len(n.value) <= 120:
                    referenced_strings.add(n.value)
        for n in ast.walk(tree):
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and len(n.value) <= 120:
                referenced_strings.add(n.value)
        out = dict(targets)
        for s in referenced_strings:
            cand = PurePosixPath(s.lstrip("/")).name
            paths = web_by_name.get(cand)
            if paths and len(paths) == 1 and paths[0] not in out:
                out[paths[0]] = [1, cand]
        return out

    discovered = []
    def register(cls_node, fn_node):
        base_nodeid = f"{test_path}::{cls_node.name}::{fn_node.name}" if cls_node else f"{test_path}::{fn_node.name}"
        depth_info = classify_test_ast(
            source_text,
            nodeid=base_nodeid,
            product_modules=product_module_roots,
            engine_modules=engine_modules,
            conftest_text=conftest_text,
        )
        targets = augment_browser_web_targets(map_function_targets(fn_node, cls_node), depth_info["level"])
        param_cases = _extract_param_ids(fn_node.decorator_list)
        for p_id in param_cases:
            full_nodeid = f"{base_nodeid}[{p_id}]" if p_id is not None else base_nodeid
            discovered.append({
                "nodeid": full_nodeid,
                "base_nodeid": base_nodeid,
                "path": test_path,
                "line": fn_node.lineno,
                "version_id": test_version_id,
                "targets": targets,
                "depth": depth_info["depth"],
                "level": depth_info["level"],
                "reason": depth_info["reason"],
                "hits": depth_info["hits"],
            })

    unittest_bases = {"unittest.TestCase", "unittest.IsolatedAsyncioTestCase"}
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module == "unittest":
            unittest_bases.update(a.asname or a.name for a in node.names if a.name in {"TestCase", "IsolatedAsyncioTestCase"})
        elif isinstance(node, ast.Import):
            for a in node.names:
                if a.name == "unittest":
                    unittest_bases.update({(a.asname or a.name) + ".TestCase", (a.asname or a.name) + ".IsolatedAsyncioTestCase"})
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"):
            register(None, node)
        elif isinstance(node, ast.ClassDef) and (node.name.startswith("Test") or any(ast.unparse(b) in unittest_bases for b in node.bases)):
            unittest_bases.add(node.name)
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name.startswith("test_"):
                    register(node, item)
    return discovered
