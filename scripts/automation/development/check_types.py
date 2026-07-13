#!/usr/bin/env python3
"""Development validation: Type checking via mypy.

Wraps `make lint` but focuses on type-checking output.
"""

import os
import subprocess
import sys

_REPO_ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))


def check_types():
    print("Running mypy type check...")
    result = subprocess.run(
        ["make", "lint"],
        capture_output=True,
        text=True,
        cwd=_REPO_ROOT,
    )

    if result.returncode == 0:
        print("✓ Type check passed")
        return 0

    print("Type check failed:")
    print(result.stdout)
    if result.stderr:
        print(result.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(check_types())
