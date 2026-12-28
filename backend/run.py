"""Single-process production launcher for EthioDeploy/container hosts.

Usage (from the repository root): ``python backend/run.py``.
Reads PORT (default 8000) and starts ONE uvicorn worker bound to 0.0.0.0.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import uvicorn


def main() -> int:
    backend_dir = Path(__file__).resolve().parent
    if str(backend_dir) not in sys.path:
        sys.path.insert(0, str(backend_dir))
    port = int(os.environ.get("PORT", "8000"))
    uvicorn.run(
        "app.main:app",
        host="0.0.0.0",
        port=port,
        workers=1,
        log_level="info",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
