"""Deterministic, framework-independent command evidence (no project-specific rules).

Results describe observed output. Source/coverage enrichment is a separate step;
neither a filename nor a successful shell exit invents passing test instances.
"""
from __future__ import annotations

from collections import Counter
from pathlib import Path, PurePosixPath
import re
import shlex
import xml.etree.ElementTree as ET
from urllib.parse import urlsplit
from urllib.request import url2pathname

ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
PYTHON = re.compile(r"^(?:python(?:\d+(?:\.\d+)*)?|py)(?:\.exe)?$", re.I)
TEST_PATH = re.compile(
    r"(?:^|/)(?:tests?|__tests__|fixtures)(?:/|$)|"
    r"(?:^|[/_.-])(?:test|spec|verify|audit|probe)[_.-]|"
    r"(?:Test|Tests|Verification|Audit|Probe)(?:[A-Z_./]|$)|\.(?:test|spec)\.")
SOURCE_SUFFIXES = {".py", ".cs", ".js", ".ts", ".tsx", ".jsx", ".java", ".go", ".rs", ".cpp", ".c"}


def is_test_path(path: str) -> bool:
    path = path.replace("\\", "/")
    file = PurePosixPath(path)
    if any(p.lower() in {"test", "tests", "__tests__"} for p in file.parts[:-1]):
        return file.suffix.lower() in SOURCE_SUFFIXES | {".cjs", ".mjs", ".sh", ".ps1"}
    if file.suffix.lower() == ".py":
        return file.name == "conftest.py" or file.name.startswith("test_") or file.name.endswith("_test.py") or bool(re.match(r"(?:verify|audit|probe)_", file.name))
    if file.suffix.lower() in {".js", ".jsx", ".ts", ".tsx", ".cjs", ".mjs"}:
        return bool(re.search(r"\.(?:test|spec)\.", file.name, re.I))
    if file.suffix.lower() in {".cs", ".java"}:
        return bool(re.search(r"(?:Tests?|Verification|Audit|Probe)\.", file.name))
    return False


def command_segments(command: str) -> list[list[str]]:
    """Tokenize literal shell invocations without evaluating shell code.

    Quoted inline Python/source stays a single token. Dynamic scripts and aliases
    remain unclassified. Each pipeline/compound step keeps its own exit ambiguity.
    """
    try:
        lex = shlex.shlex(command, posix=False, punctuation_chars=";&|\n")
        lex.whitespace = " \t\r"
        lex.whitespace_split = True
        lex.commenters = "#"
        tokens = list(lex)
    except ValueError:
        return []
    segments, current = [], []
    for token in tokens:
        if token and all(c in ";&|\n" for c in token):
            if current:
                segments.append(current)
                current = []
        else:
            current.append(token.strip("\"'"))
    if current:
        segments.append(current)
    return segments


def _local_path(value):
    value = str(value)
    if value.lower().startswith("file://"):
        parts = urlsplit(value)
        value = url2pathname(parts.path)
        if parts.netloc and parts.netloc.lower() != "localhost":
            value = "//" + parts.netloc + "/" + value.lstrip("/\\")
    if value.startswith("\\\\?\\UNC\\"):
        value = "\\\\" + value[8:]
    elif value.startswith("\\\\?\\"):
        value = value[4:]
    return value


def _relative(path: str, cwd: str | None, project: str | Path | None) -> str | None:
    norm = path.replace("\\", "/")
    if not norm or norm.startswith("-") or any(c in norm for c in "$*?{}"):
        return None
    norm = norm.split("::", 1)[0]
    if project and cwd:
        try:
            p = Path(_local_path(path))
            full = p if p.is_absolute() else Path(_local_path(cwd)) / p
            return full.resolve().relative_to(Path(_local_path(project)).resolve()).as_posix()
        except (OSError, ValueError):
            return None
    if norm.startswith("/") or re.match(r"^[A-Za-z]:", norm) or ".." in norm.split("/"):
        return None
    return norm.removeprefix("./")


def parse_unittest_output(output: str) -> list[dict]:
    """Recover separate unittest summaries and explicitly named verbose results."""
    text = ANSI.sub("", output or "")
    summaries = list(re.finditer(r"^Ran (\d+) tests? in ([\d.]+)s\s*$", text, re.M))
    results, start = [], 0
    for i, summary in enumerate(summaries):
        stop = summaries[i + 1].start() if i + 1 < len(summaries) else len(text)
        status_line = re.search(r"^(OK|FAILED)(?:\s*\(([^\n]*)\))?\s*$", text[summary.end():stop], re.M)
        end = summary.end() + status_line.end() if status_line else summary.end()
        block = text[start:end]
        counts = Counter()
        if status_line:
            for key, value in re.findall(r"([A-Za-z ]+)=(\d+)", status_line[2] or ""):
                key = {"failures": "failed", "errors": "error", "expected failures": "xfailed", "unexpected successes": "xpassed"}.get(key.strip(), key.strip())
                counts[key] += int(value)
            # A complete OK/FAILED summary accounts for the executed count only.
            counts["passed"] = max(0, int(summary[1]) - sum(counts.values()))
        cases = []
        row_pattern = r"^(test\S*)\s+\(([^)\n]+)\)(?:[^\n]*?)\s+\.\.\.\s+(ok|FAIL|ERROR|skipped\b[^\n]*|expected failure|unexpected success)\s*$"
        for row in re.finditer(row_pattern, block, re.M):
            name, owner, state = row.groups()
            # Python 3.11+ includes the method in the owner; older versions don't.
            owner = owner.removesuffix("." + name)
            identity = owner + "." + name
            outcome = {"ok": "pass", "FAIL": "fail", "ERROR": "error", "expected failure": "xfailed", "unexpected success": "xpassed"}.get(state, "skipped")
            cases.append({"identity": identity, "name": name, "owner": owner, "result": outcome})
        results.append({"total": int(summary[1]), "duration": float(summary[2]), "outcomes": dict(counts), "items": cases,
                        "status": "pass" if status_line and status_line[1] == "OK" else "fail" if status_line else "unknown",
                        "proof": summary[0] + ("\n" + status_line[0] if status_line else "")})
        start = end
    return results


def parse_junit_xml(text: str) -> dict | None:
    """Parse explicitly supplied JUnit XML; never discover/attach stale reports."""
    if "<!DOCTYPE" in text.upper() or "<!ENTITY" in text.upper():
        return None
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return None
    if root.tag.rsplit("}", 1)[-1] not in {"testsuite", "testsuites"}:
        return None
    items = []
    for case in root.iter():
        if case.tag.rsplit("}", 1)[-1] != "testcase":
            continue
        tags = {c.tag.rsplit("}", 1)[-1] for c in case}
        result = "error" if "error" in tags else "fail" if "failure" in tags else "skipped" if "skipped" in tags else "pass"
        items.append({"identity": ".".join(filter(None, (case.get("classname"), case.get("name")))),
                      "name": case.get("name", ""), "owner": case.get("classname", ""), "path": case.get("file"), "result": result})
    counts = Counter({})
    for item in items:
        counts[{"pass": "passed", "fail": "failed"}.get(item["result"], item["result"])] += 1
    return {"items": items, "total": len(items), "outcomes": dict(counts), "status": "fail" if counts["failed"] or counts["error"] else "pass" if items else "unknown"}


def command_checks(command: str, output: str, exit_code=None, *, cwd=None, project=None, test_paths=()) -> list[dict]:
    """Classify supported literal invocations, retaining mixed-command uncertainty."""
    segments = command_segments(command or "")
    invocations = []
    for tokens in segments:
        if not tokens:
            continue
        # cmd /c and env wrappers with literal argv only.
        if tokens[0].lower() == "env":
            tokens = tokens[1:]
            while tokens and "=" in tokens[0]:
                tokens = tokens[1:]
        if not tokens:
            continue
        executable = tokens[0].replace("\\", "/").rsplit("/", 1)[-1]
        args = tokens[1:]
        if PYTHON.match(executable) and args and re.fullmatch(r"-\d+(?:\.\d+)?", args[0]):
            args = args[1:]
        if PYTHON.match(executable):
            while args and args[0] in {"-u", "-B", "-I", "-s", "-S", "-E", "-O", "-OO"}:
                args = args[1:]
        runner, kind, paths = None, None, []
        if PYTHON.match(executable):
            if len(args) >= 2 and args[0] == "-m":
                module = args[1].lower()
                runner = module if module in {"pytest", "unittest", "py_compile", "compileall", "pyinstaller", "build"} else None
                kind = "test" if runner in {"pytest", "unittest"} else "static" if runner in {"py_compile", "compileall"} else "build" if runner else None
                paths = [p for a in args[2:] if (p := _relative(a, cwd, project)) and PurePosixPath(p).suffix in SOURCE_SUFFIXES]
            elif args and args[0].lower().endswith(".py"):
                path = _relative(args[0], cwd, project)
                if path and (path in test_paths or is_test_path(path)):
                    runner, kind, paths = "python-script", "script", [path]
        elif executable.lower() in {"pytest", "pytest.exe"}:
            runner, kind = "pytest", "test"
        elif executable.lower() in {"npm", "npm.cmd", "pnpm", "yarn", "bun"} and args and args[0] in {"test", "build"}:
            runner, kind = executable + " " + args[0], "test" if args[0] == "test" else "build"
        elif executable.lower() in {"npx", "npx.cmd"} and args and args[0] in {"jest", "vitest"}:
            runner, kind = args[0], "test"
        elif executable.lower() in {"dotnet", "dotnet.exe", "cargo", "go"} and args and args[0] in {"test", "build", "check"}:
            runner, kind = executable + " " + args[0], "test" if args[0] == "test" else "static" if args[0] == "check" else "build"
        elif executable.lower() in {"node", "node.exe"} and "--test" in args:
            runner, kind = "node --test", "test"
        elif executable.lower() in {"powershell", "powershell.exe", "pwsh", "pwsh.exe"} and any(a.lower() == "-file" for a in args):
            for j, a in enumerate(args[:-1]):
                if a.lower() == "-file" and re.match(r"(?:build|compile|verify|test|check)(?:[_.-]|\.)", PurePosixPath(args[j + 1]).name, re.I):
                    runner, kind = "shell-script", "build" if PurePosixPath(args[j + 1]).stem.lower() == "build" else "script"
                    paths = [p] if (p := _relative(args[j + 1], cwd, project)) else []
        if runner:
            invocations.append({"runner": runner, "kind": kind, "paths": paths, "argv": tokens, "label": runner})

    unittest_summaries = parse_unittest_output(output) if any(i["runner"] == "unittest" for i in invocations) else []
    unittest_count = sum(i["runner"] == "unittest" for i in invocations)
    results, uindex = [], 0
    for index, invocation in enumerate(invocations):
        check = {**invocation, "unit": "instance" if invocation["kind"] == "test" else "check", "items": [], "outcomes": {}, "total": None,
                 "status": "unknown", "proof": "仅记录命令；没有可归属到该步骤的结果。", "step": index,
                 "exit_code": exit_code if len(segments) == 1 else None,
                 "compound": len(segments) > 1}
        # An enclosing shell status is not an individual step's exit code.
        if len(segments) == 1 and exit_code is not None:
            check["status"] = "completed" if exit_code == 0 else "fail"
            check["proof"] = f"命令退出码：{exit_code}。脚本退出成功不等于测试用例通过。"
            if check["kind"] in {"static", "build"}:
                check["status"] = "pass" if exit_code == 0 else "fail"
        if check["runner"] == "unittest":
            # Only attach summaries when all invocations can be accounted for.
            if len(unittest_summaries) == unittest_count:
                check.update(unittest_summaries[uindex])
                check["unit"] = "instance"
                check["granularity"] = "case" if check["items"] else "summary"
                uindex += 1
            check["label"] = "unittest"
        if check["runner"] == "python-script":
            check["label"] = check["paths"][0]
        if check["kind"] == "test" and len(invocations) == 1 and not check["items"]:
            report = parse_junit_xml(output.strip()) if (output or "").lstrip().startswith("<") else None
            if report:
                check.update(report)
                check["granularity"] = "case"
                check["proof"] = "本次调用输出中的 JUnit XML。"
        results.append(check)
    return results
