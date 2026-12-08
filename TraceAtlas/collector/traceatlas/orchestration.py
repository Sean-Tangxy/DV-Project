"""Read literal child calls from recorded JS orchestration; never execute code.

Dynamic expressions are deliberately unsupported. Results are associated only
for a single literal child call with a structured receipt, including later waits.
Multiple children are skipped because output order need not equal source order.
"""
from __future__ import annotations
import json
import re

TOKENS = re.compile(r'//[^\n]*|/\*[\s\S]*?\*/|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|`(?:\\.|[^`\\])*`|[A-Za-z_$][\w$]*|\d+(?:\.\d+)?|[^\s]', re.M)


def literal_string(token):
    if token.startswith('"'):
        return json.loads(token)
    if token.startswith("'"):
        # JSON escapes plus the JS single-quote escape; reject unsupported forms.
        body = token[1:-1].replace('\\\'', "'").replace('"', '\\"')
        return json.loads('"' + body + '"')
    raise ValueError("not a literal string")


def literal_calls(code):
    if not isinstance(code, str):
        return []
    tokens = [m.group() for m in TOKENS.finditer(code or "") if not m.group().startswith(("//", "/*"))]
    calls = []
    for i in range(len(tokens) - 5):
        if tokens[i:i+2] != ["tools", "."] or tokens[i+2] not in {"exec_command", "write_stdin"} or tokens[i+3] != "(":
            continue
        if tokens[i+4] != "{":
            return []
        method, j, args, valid = tokens[i+2], i+5, {}, True
        while j < len(tokens) and tokens[j] != "}":
            key = tokens[j]
            try:
                key = literal_string(key) if key.startswith(('"', "'")) else key
                if tokens[j+1] != ":": raise ValueError()
                value = tokens[j+2]
                if value.startswith(('"', "'")):
                    value = literal_string(value)
                elif value in {"true", "false", "null"}:
                    value = {"true": True, "false": False, "null": None}[value]
                elif re.fullmatch(r"\d+(?:\.\d+)?", value):
                    value = float(value) if "." in value else int(value)
                else:
                    raise ValueError()
                args[key] = value
                j += 3
                if tokens[j] == ",": j += 1
                elif tokens[j] != "}": raise ValueError()
            except (ValueError, IndexError, json.JSONDecodeError):
                valid = False
                break
        if valid and (method == "exec_command" and isinstance(args.get("cmd"), str) or method == "write_stdin" and isinstance(args.get("session_id"), int)):
            calls.append({"method": method, **args})
        else:
            return []
    return calls if len(calls) <= 1 else []


def result_envelopes(text):
    """Extract only structured tool receipts, not an arbitrary PASS in output."""
    text = text or ""
    offset = text.find("Output:\n")
    if offset >= 0: text = text[offset+8:]
    rows, decoder, index = [], json.JSONDecoder(), 0
    while index < len(text):
        start = text.find("{", index)
        if start < 0: break
        try:
            row, end = decoder.raw_decode(text, start)
        except ValueError:
            index = start + 1
            continue
        index = end
        if isinstance(row, dict) and isinstance(row.get("output"), str) and ("exit_code" in row or "session_id" in row):
            rows.append(row)
    return rows


def waiting_cell(text):
    match = re.search(r"Script (?:still )?running with cell ID ([^\s]+)", text or "")
    return match[1] if match else None
