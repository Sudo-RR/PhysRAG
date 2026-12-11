"""Read-only compatibility probe for the secondary subscription CLI adapter.

This is intentionally not a Claude inference adapter: installation, subscription
overflow controls, source-tool isolation and usage fields must be verified locally
before enabling Claude benchmark runs. Never use --bare (it bypasses subscription
login), an extracted OAuth token, or an API-key fallback.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path


def probe() -> dict:
    executable = shutil.which("claude")
    if executable is None:
        for path in (
            Path.home() / ".local/bin/claude.exe",
            Path.home() / ".claude/local/claude.exe",
        ):
            if path.is_file():
                executable = str(path)
                break
    if executable is None:
        return {
            "available": False,
            "inference_enabled": False,
            "reason": "Claude Code executable absent from PATH and standard native locations",
        }
    env = {
        k: v
        for k, v in os.environ.items()
        if not any(
            s in k.upper()
            for s in ("API_KEY", "AUTH_TOKEN", "ANTHROPIC_BASE_URL", "CLAUDE_CODE_USE_")
        )
    }
    done = subprocess.run(  # noqa: S603 - resolved installed CLI, no upstream code
        [executable, "auth", "status"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    try:
        status = json.loads(done.stdout)
    except ValueError:
        return {
            "available": True,
            "inference_enabled": False,
            "reason": "Auth probe did not return JSON",
        }
    return {
        "available": True,
        "inference_enabled": False,
        "auth_method": status.get("authMethod"),
        "subscription_authenticated": done.returncode == 0
        and status.get("authMethod") == "claude.ai",
        "reason": (
            "Secondary inference remains gated pending local isolation, "
            "billing and telemetry smoke test"
        ),
    }


if __name__ == "__main__":
    import sys

    sys.stdout.write(json.dumps(probe(), indent=2) + "\n")
