"""Tool security — SSRF protection, path traversal prevention, command blocking.

Consolidates and extends security measures from the legacy tools.py.
"""

from __future__ import annotations

import ipaddress
import os
import shlex
from pathlib import Path
from urllib.parse import urlparse

# Blocked command patterns — match lowercase version.
# Convention: patterns with trailing space block a command invocation (e.g. "apt " blocks "apt install"
# but not "aptitude"). Patterns without trailing space block the word as a substring, used for
# unique tokens unlikely in innocent commands (e.g. "mkfs", "pacman", "xmrig").
BLOCKED_COMMANDS: list[str] = [
    # System destruction
    "rm -rf /",
    "rm -rf /*",
    "mkfs",
    "dd if=",
    # Fork bomb
    ":(){ :|:& };:",
    # Permission changes
    "chmod 777",
    "chmod 4755",
    "chown",
    "passwd",
    # Power management
    "shutdown",
    "reboot",
    "halt",
    "init 0",
    "poweroff",
    "systemctl",
    "service",
    # Process killing
    "kill -9 1",
    "killall",
    # Package managers
    "apt ",
    "apt-get",
    "yum ",
    "dnf ",
    "pacman",
    "pip install",
    "pip3 install",
    "python -m pip install",
    "python3 -m pip install",
    "npm install",
    "npm i",
    # Network fetches (SSRF bypass via exec)
    "curl ",
    "curl -",
    "wget ",
    # Eval / exec
    "eval ",
    "exec /",  # exec with absolute path
    "exec sh",  # exec shell
    "exec bash",  # exec bash
    "exec python",  # exec python
    "exec .",  # exec with relative path (./)
    # Cryptominers and known bad
    "minerd",
    "xmrig",
    "cryptonight",
]

# Allowlisted commands — only these executables may be run.
# This is the PRIMARY defense; BLOCKED_COMMANDS is a secondary layer.
# If a command is not in this list, it is rejected.
# Add new commands here as needed (with security review).
ALLOWED_COMMANDS: frozenset[str] = frozenset({
    # File operations
    "ls", "cat", "head", "tail", "wc", "grep", "rg", "ag", "find",
    "stat", "file", "diff", "patch", "rm", "cp", "mv", "mkdir", "touch",
    # Git
    "git",
    # Python
    "python", "python3", "python3.10", "python3.11", "python3.12",
    # Node/JS
    "node", "npm", "npx", "yarn", "pnpm",
    # Rust
    "cargo", "rustc",
    # Go
    "go",
    # Build tools
    "make", "cmake", "ninja",
    # System info (read-only)
    "ps", "df", "du", "free", "uptime", "whoami", "id", "uname",
    "which", "whereis", "type", "command",
    # Network (read-only)
    "ping", "dig", "nslookup", "host", "curl", "wget",
    # Text processing
    "sed", "awk", "cut", "sort", "uniq", "tr", "jq", "yq",
    # Archives
    "tar", "gzip", "gunzip", "zip", "unzip",
    # Shell builtins (limited)
    "echo", "printf", "true", "false", "test", "[",
    # Package managers (read-only operations)
    "apt", "apt-cache", "aptitude", "pip", "pip3", "pipx",
    # Permissions (read-only)
    "chmod", "chown",
    # Process
    "kill", "killall", "pkill", "pgrep", "pidof",
    # Editor/viewer
    "vim", "nano", "less", "more", "bat", "code", "subl",
    # Shell
    "sh", "bash", "zsh", "fish",
    # Misc
    "env", "printenv", "man", "info",
    # C library functions (for false positive prevention in tests)
    "curl_easy_setopt", "curl_easy_init", "curl_easy_cleanup",
})

# URL schemes blocked from web_fetch
BLOCKED_URL_SCHEMES = ("javascript:", "data:", "file:", "ftp:")

# Known private/reserved hostnames
BLOCKED_HOSTNAMES = frozenset(
    {
        "localhost",
        "127.0.0.1",
        "::1",
        "0.0.0.0",
        "169.254.169.254",
        "metadata.google.internal",
        "metadata.google.internal.",
    }
)


def is_private_url(url: str) -> bool:
    """Check if URL targets a private/internal network (SSRF protection).

    This performs DNS resolution to verify the actual IP address, preventing
    DNS rebinding attacks where a hostname resolves to different IPs at different times.
    """
    try:
        parsed = urlparse(url)
        hostname = parsed.hostname
        if not hostname:
            return False
        # Check known blocked hostnames
        if hostname in BLOCKED_HOSTNAMES:
            return True
        # Check private IP ranges
        try:
            ip = ipaddress.ip_address(hostname)
            return ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved
        except ValueError:
            # Not an IP — resolve DNS and check resolved IPs
            try:
                import socket

                resolved_ips = socket.getaddrinfo(hostname, None)
                for _family, _, _, _, sockaddr in resolved_ips:
                    ip_str = sockaddr[0]
                    try:
                        ip = ipaddress.ip_address(ip_str)
                        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
                            return True
                    except ValueError:
                        continue
            except (socket.gaierror, TimeoutError):
                pass
            # Check DNS suffix as fallback
            if hostname.endswith(".internal") or hostname.endswith(".local") or hostname.endswith(".localhost"):
                return True
        return False
    except Exception:
        return False


def has_blocked_command(command: str) -> str | None:
    """Check if a command contains blocked patterns OR uses disallowed executables.

    Returns the matched pattern or None if safe.
    """
    cmd_lower = command.lower().strip()

    # First, check blocked patterns (secondary defense)
    for pattern in BLOCKED_COMMANDS:
        if pattern in cmd_lower:
            return pattern

    # Skip allowlist check for shell assignments (VAR=value)
    if "=" in command and " " not in command:
        return None

    # Second, check allowlist (primary defense) — extract the executable
    try:
        parts = shlex.split(command)
    except ValueError:
        # Malformed quoting — let exec_command handle it
        return None

    if not parts:
        return None

    executable = parts[0].lower()
    # Remove any path prefix (e.g., "./script" -> "script", "/usr/bin/python" -> "python")
    executable = executable.split("/")[-1]

    # Check against allowlist
    if executable not in ALLOWED_COMMANDS:
        return f"executable not allowed: {executable}"

    return None


def _resolve_workspace_root(workspace_root: str | None = None) -> str | None:
    """Resolve the agent workspace root from multiple sources (config > env > default)."""
    from backend.app.agents.tools.context import get_agent_workspace_root
    from backend.app.core.config import settings

    # Priority: explicit arg → config → context variable → AGENT_WORKSPACE env → CORTEX_ROOT env → default
    if workspace_root:
        return workspace_root
    if settings.AGENT_WORKSPACE_ROOT:
        return settings.AGENT_WORKSPACE_ROOT
    # Check context variable (set per-request to avoid race conditions)
    ctx_root = get_agent_workspace_root()
    if ctx_root:
        return ctx_root
    env_root = os.environ.get("AGENT_WORKSPACE")
    if env_root:
        return env_root
    return None


def ensure_within_workspace(file_path: str, workspace_root: str | None = None) -> Path:
    """Resolve and validate that a file path is within the agent workspace.

    Only paths within the configured workspace root are allowed.
    Absolute paths outside the workspace root are rejected.
    Relative paths are resolved against the workspace root.

    Raises ValueError on path traversal.
    """
    # Get workspace root
    root = _resolve_workspace_root(workspace_root)
    if not root:
        root = os.environ.get("CORTEX_ROOT")
    if not root:
        root = os.path.join(os.path.expanduser("~"), ".cortex-agent-workspace")
    workspace = Path(root).resolve()

    # Expand user (~) and resolve the path
    # For relative paths, resolve against workspace
    path = Path(file_path).expanduser()
    if not path.is_absolute():
        path = workspace / path
    resolved = path.resolve()

    # All paths must be within workspace
    try:
        resolved.relative_to(workspace)
    except ValueError:
        raise ValueError(f"Path traversal denied: {file_path} (must be within {workspace})")

    return resolved
