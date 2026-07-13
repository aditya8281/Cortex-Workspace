#!/usr/bin/env python3
"""Completion validation: Verify all tests pass."""

import os
import subprocess
import sys

_REPO_ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))


def check_tests():
    print("Running backend tests...")
    result = subprocess.run(
        ["uv", "run", "pytest", "-v", "--tb=short"],
        capture_output=True, text=True,
        cwd=_REPO_ROOT,
    )
    if result.returncode != 0:
        print("Backend tests FAILED:")
        print(result.stdout[-1000:])
        return 1

    # Count passed tests
    passed = result.stdout.count(" PASSED")
    failed = result.stdout.count(" FAILED")
    print(f"Backend: {passed} passed, {failed} failed ✓")
    return 0


if __name__ == "__main__":
    sys.exit(check_tests())
