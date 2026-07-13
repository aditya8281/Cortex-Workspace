"""VRAM pressure monitor — decides when to unload Ollama models.

Avoids the worst of both worlds:
- "always unload" → every response pays cold-start penalty (5-30s)
- "never unload" → VRAM fills up, OOM kills processes, system swap thrashes

Instead: unload only when VRAM pressure exceeds threshold.
Keeps model warm for fast responses under normal load.
"""

from __future__ import annotations

import logging
import subprocess
import time

logger = logging.getLogger(__name__)

# Last VRAM check result + timestamp (module-level cache)
_last_vram_check: float = 0.0
_last_vram_usage: float | None = None


def get_vram_usage() -> float | None:
    """Return current VRAM usage as fraction (0.0-1.0), or None if unknown.

    Tries multiple backends:
      1. nvidia-smi (NVIDIA GPU, most reliable)
      2. rocm-smi  (AMD GPU)
    Returns None when no GPU or metrics are available — conservative choice:
    caller should assume no pressure when truth is unknown.
    """
    # ── NVIDIA via nvidia-smi ─────────────────────────────────────────
    try:
        result = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=memory.used,memory.total",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if result.returncode == 0 and result.stdout.strip():
            lines = result.stdout.strip().split("\n")
            # Pick the first GPU or the one with highest usage
            max_frac = 0.0
            for line in lines:
                parts = line.split(",")
                if len(parts) == 2:
                    used = float(parts[0].strip())
                    total = float(parts[1].strip())
                    if total > 0:
                        max_frac = max(max_frac, used / total)
            return max_frac if max_frac > 0 else None
    except (FileNotFoundError, subprocess.TimeoutExpired, ValueError, OSError):
        pass

    # ── AMD via rocm-smi ────────────────────────────────────────────
    try:
        result = subprocess.run(
            ["rocm-smi", "--showmeminfo", "vram", "--csv"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if result.returncode == 0:
            total = 0.0
            for line in result.stdout.strip().split("\n"):
                if "VRAM Total" in line:
                    total = float(line.split(",")[-1].strip())
                elif "VRAM Used" in line:
                    used = float(line.split(",")[-1].strip())
                    if total > 0:
                        return used / total
    except (FileNotFoundError, subprocess.TimeoutExpired, ValueError, OSError, IndexError):
        pass

    return None


def check_vram_pressure(threshold: float = 0.75, cooldown: int = 30) -> bool:
    """Return True if VRAM is under pressure (usage > threshold).

    Caches result for `cooldown` seconds to avoid polling nvidia-smi
    on every LLM response.  Returns False (no pressure) when VRAM
    can't be measured — safe default that keeps model loaded.
    """
    global _last_vram_check, _last_vram_usage

    now = time.monotonic()
    if now - _last_vram_check < cooldown and _last_vram_usage is not None:
        return _last_vram_usage > threshold

    _last_vram_check = now
    usage = get_vram_usage()
    _last_vram_usage = usage

    if usage is None:
        logger.debug("VRAM usage unknown — assuming no pressure, keeping model loaded")
        return False  # Unknown = safe default, keep model loaded

    under_pressure = usage > threshold
    if under_pressure:
        logger.info("VRAM pressure detected: %.1f%% (threshold %.0f%%)", usage * 100, threshold * 100)
    else:
        logger.debug("VRAM usage: %.1f%% (threshold %.0f%%)", usage * 100, threshold * 100)

    return under_pressure
