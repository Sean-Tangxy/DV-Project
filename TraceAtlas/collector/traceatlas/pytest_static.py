"""Static candidates from versioned test globals and local Python imports."""
import ast
from collections import defaultdict
from pathlib import PurePosixPath

from .files import decode, symbols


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
        if not path or not version:
            return []
        tree, _ = self.parse(path)
        if tree is None:
            return []
        line = meta["line"]
        target = next((n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                       and n.name == name and line is not None and
                       min([n.lineno, *(d.lineno for d in n.decorator_list)]) <= line <= n.end_lineno), None)
        if not target:
            return []
        imports = defaultdict(list)
        for statement in tree.body:
            if isinstance(statement, ast.ImportFrom) and statement.level == 0 and statement.module:
                for alias in statement.names:
                    imports[alias.asname or alias.name].append((statement.module, alias.name))
            elif isinstance(statement, ast.Import):
                for alias in statement.names:
                    if alias.asname or "." not in alias.name:
                        imports[alias.asname or alias.name].append((alias.name, None))
        local = {a.arg for a in ast.walk(target) if isinstance(a, ast.arg)}
        local.update(n.id for n in ast.walk(target) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store))
        refs = {}
        for n in ast.walk(target):
            if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name):
                key, attr = n.value.id, n.attr
            elif isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load):
                key, attr = n.id, None
            else:
                continue
            if key in local or len(imports.get(key, [])) != 1:
                continue
            module, imported_name = imports[key][0]
            if not imported_name and not attr:
                continue
            rel = PurePosixPath(*module.split(".")).as_posix()
            paths = [p for p in (rel+".py", rel+"/__init__.py") if p in self.rows]
            if len(paths) != 1:
                continue
            project_path = paths[0]
            row = self.rows[project_path]
            _, positions = self.parse(project_path)
            wanted = imported_name or attr
            matches = [s for s in positions if s["name"] == wanted]
            symbol = matches[0]["symbol_id"] if len(matches) == 1 else None
            stamp = (key, wanted, n.lineno)
            refs[stamp] = {"test_id": meta["test_id"], "test_version_id": version, "source_path": path,
                           "source_line": n.lineno, "target_path": project_path, "file_id": row["file_id"],
                           "version_id": row["version_id"], "symbol_id": symbol, "name": wanted,
                           "relation_type": "static_reference", "status": "candidate",
                           "basis": "versioned AST simple global absolute import and name use"}
        return list(refs.values())
