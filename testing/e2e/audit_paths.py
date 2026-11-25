"""Shared path-audit helpers: frontend call extraction + OpenAPI path matching.

Regex over `apiFetch<T>(...)` breaks on nested generics in the type argument
(`Record<string, Foo[]>`), so calls are found with a scanner instead.
"""

from __future__ import annotations

import os
import re

FRONTEND = "/home/adi/Desktop/Cortex-Workspace/frontend/src"
SKIP_DIRS = {"node_modules", ".next", "__pycache__"}

CALL_NAMES = ("apiFetch", "apiFetchStream", "fetch")
METHOD_RE = re.compile(r"""method\s*:\s*["']([A-Za-z]+)["']""")


def sources(root: str = FRONTEND):
    for base, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for f in files:
            if f.endswith((".ts", ".tsx", ".js", ".jsx")):
                p = os.path.join(base, f)
                try:
                    yield p, open(p, encoding="utf-8", errors="replace").read()
                except OSError:
                    continue


def replace_interpolations(path: str) -> str:
    """Replace balanced ${...} groups with {x} (nested braces handled)."""
    out, i = [], 0
    while i < len(path):
        if path.startswith("${", i):
            depth, j = 0, i + 1
            while j < len(path):
                if path[j] == "{":
                    depth += 1
                elif path[j] == "}":
                    depth -= 1
                    if depth == 0:
                        break
                j += 1
            out.append("{x}")
            i = j + 1 if j < len(path) else len(path)
        else:
            out.append(path[i])
            i += 1
    return "".join(out)


CONST_RE = re.compile(r"""\bconst\s+([A-Z_][A-Z0-9_]*)\s*=\s*["']([^"']+)["']""")


def constants(text: str) -> dict[str, str]:
    """Simple module-level string constants (e.g. FOLDERS_API = "/awareness/repos")."""
    return {name: value for name, value in CONST_RE.findall(text)}


def normalize(path: str, consts: dict[str, str] | None = None) -> str:
    """Frontend path literal → OpenAPI-shaped path relative to /api/v1."""
    if path.startswith("http://") or path.startswith("https://"):
        return ""
    path = path.strip()
    # A leading interpolation is a base URL or a constant (e.g.
    # `${API_BASE}/api/v1/...` or `${FOLDERS_API}/browse`).
    if path.startswith("${"):
        depth, j = 0, 1
        while j < len(path):
            if path[j] == "{":
                depth += 1
            elif path[j] == "}":
                depth -= 1
                if depth == 0:
                    break
            j += 1
        name = path[2:j]
        rest = path[j + 1 :]
        if consts and name in consts:
            path = consts[name] + rest
        else:
            path = rest
    if path.startswith("/api/v1"):
        path = path[len("/api/v1") :]
    path = replace_interpolations(path)
    path = re.sub(r"\{[^}]*\}", "{x}", path)
    return path.split("?")[0].rstrip("/") or "/"


def shape_match(spec_path: str, call: str) -> bool:
    """Does a normalized frontend call match an OpenAPI path shape?"""
    a = spec_path.strip("/").split("/")
    variants = [call]
    stripped = re.sub(r"\{x\}$", "", call).rstrip("/")
    if stripped != call:
        variants.append(stripped)
    for v in variants:
        b = v.strip("/").split("/")
        if len(a) != len(b):
            continue
        if all(x.startswith("{") or y == "{x}" or x == y for x, y in zip(a, b)):
            return True
    return False


def scan_string(text: str, i: int) -> int:
    """Return the index of the closing quote for the string starting at text[i].

    Template literals may contain nested `${ ... }` expressions, which can hold
    further template literals — those must not terminate the outer string.
    """
    quote = text[i]
    j = i + 1
    while j < len(text):
        c = text[j]
        if c == "\\":
            j += 2
            continue
        if quote == "`" and text.startswith("${", j):
            depth, j = 0, j + 1
            while j < len(text):
                d = text[j]
                if d in "\"'`":
                    j = scan_string(text, j) + 1
                    continue
                if d == "{":
                    depth += 1
                elif d == "}":
                    depth -= 1
                    if depth == 0:
                        j += 1
                        break
                j += 1
            continue
        if c == quote:
            break
        j += 1
    return j


def extract_calls(text: str):
    """Yield (method, raw_path_literal, line_number) for each API call."""
    for name in CALL_NAMES:
        start = 0
        while True:
            idx = text.find(name, start)
            if idx == -1:
                break
            start = idx + len(name)
            # skip whitespace, an optional type argument, then the "("
            i = idx + len(name)
            while i < len(text) and text[i] in " \t\r\n":
                i += 1
            if i < len(text) and text[i] == "<":
                depth, j = 0, i
                while j < len(text):
                    if text[j] == "<":
                        depth += 1
                    elif text[j] == ">":
                        depth -= 1
                        if depth == 0:
                            break
                    j += 1
                i = j + 1
            while i < len(text) and text[i] in " \t\r\n":
                i += 1
            if i >= len(text) or text[i] != "(":
                continue
            i += 1
            while i < len(text) and text[i] in " \t\r\n":
                i += 1
            if i >= len(text) or text[i] not in "\"'`":
                continue
            j = scan_string(text, i)
            if j >= len(text):
                continue
            raw = text[i + 1 : j]
            # method: only from THIS call's options object
            k = j + 1
            while k < len(text) and text[k] in " \t\r\n":
                k += 1
            method = "GET"
            if k < len(text) and text[k] == ",":
                k += 1
                while k < len(text) and text[k] in " \t\r\n":
                    k += 1
                if k < len(text) and text[k] == "{":
                    depth, m = 0, k
                    while m < len(text):
                        ch = text[m]
                        if ch in "\"'`":
                            m = scan_string(text, m) + 1
                            continue
                        if ch == "{":
                            depth += 1
                        elif ch == "}":
                            depth -= 1
                            if depth == 0:
                                break
                        m += 1
                    mm = METHOD_RE.search(text[k : m + 1])
                    if mm:
                        method = mm.group(1).upper()
            line = text[:idx].count("\n") + 1
            yield method, raw, line
