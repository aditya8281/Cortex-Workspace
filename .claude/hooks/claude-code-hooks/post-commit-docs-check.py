#!/usr/bin/env python3
"""Post-commit hook: flag code changes that lack corresponding doc updates.

Runs after every commit. Compares changed files against known doc paths.
If code/API/config changed but no doc was updated, prints a warning.
"""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# Every code path maps to its doc source of truth.
# Pattern: (code_glob, [matched_doc_paths])
# If file matches code_glob but none of matched_doc_paths changed → warn.
DOC_MAP: list[tuple[str, list[str]]] = [
    # Backend core/config
    ("backend/app/core/config.py",
     ["docs/reference/api.md", "CLAUDE.md", "docs/architecture/overview.md"]),
    # Backend models
    ("backend/app/models/**/*.py",
     ["docs/reference/database.md"]),
    # Backend API routes
    ("backend/app/api/**/*.py",
     ["docs/reference/api.md"]),
    # Backend services
    ("backend/app/services/**/*.py",
     ["docs/architecture/overview.md"]),
    # Backend agents
    ("backend/app/agents/**/*.py",
     ["docs/architecture/overview.md"]),
    # Alembic migrations
    ("migrations/versions/*.py",
     ["docs/reference/database.md"]),
    # Frontend pages (new routes)
    ("frontend/src/app/**/page.tsx",
     ["docs/architecture/overview.md", "PRODUCT.md", "STATUS.md"]),
    # Frontend layout
    ("frontend/src/app/layout.tsx",
     ["docs/architecture/overview.md"]),
    # Skills / commands / hooks
    (".claude/skills/**/*",
     ["CLAUDE.md"]),
    (".claude/commands/project/*",
     ["CLAUDE.md"]),
    (".claude/hooks/**/*",
     [".claude/hooks/run_hooks.py"]),
]


def get_changed_files(ref: str = "HEAD~1") -> list[str]:
    """Return list of files changed in the last commit."""
    try:
        result = subprocess.run(
            ["git", "diff", "--name-only", ref, "HEAD"],
            capture_output=True, text=True, cwd=ROOT, timeout=10,
        )
        return [f for f in result.stdout.strip().split("\n") if f]
    except Exception:
        return []


def matches_glob(file: str, pattern: str) -> bool:
    """Simple glob matching (supports **/*.py and * at end)."""
    if "**/*" in pattern:
        prefix = pattern.split("**/*")[0]
        suffix = pattern.split("**/*")[1]
        return file.startswith(prefix) and file.endswith(suffix)
    if pattern.endswith("/*"):
        prefix = pattern[:-2]
        return file.startswith(prefix) and "/" not in file[len(prefix):]
    if "*" in pattern:
        parts = pattern.split("*")
        return file.startswith(parts[0]) and file.endswith(parts[1])
    return file == pattern


def main() -> int:
    changed = get_changed_files()
    if not changed:
        return 0

    changed_docs = {f for f in changed if f.endswith(".md")}
    warnings: list[str] = []

    for code_pattern, doc_paths in DOC_MAP:
        code_changed = any(matches_glob(f, code_pattern) for f in changed)
        if not code_changed:
            continue
        doc_updated = any(d in changed_docs for d in doc_paths)
        if not doc_updated:
            code_files = [f for f in changed if matches_glob(f, code_pattern)]
            warnings.append(
                f"⚠  Code changed: {code_pattern} ({len(code_files)} file(s))\n"
                f"   Docs may need update: {', '.join(doc_paths)}\n"
            )

    if warnings:
        print("\n" + "=" * 60)
        print("  DOCUMENTATION REMINDER")
        print("  Code changed without corresponding doc updates.")
        print("=" * 60)
        for w in warnings:
            print(w)
        print("  Update the files above if the change affects behavior, API, or architecture.")
        print("=" * 60 + "\n")

    return 0


if __name__ == "__main__":
    sys.exit(main())
