#!/usr/bin/env python3
"""Unified launcher: starts daily post-close data updater + web UI server."""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.server import serve_forever


def main() -> None:
    ap = argparse.ArgumentParser(description="A股独立策略运行与实盘配置台账服务")
    ap.add_argument("--host", default=os.getenv("HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int, default=int(os.getenv("PORT", "8000")))
    ap.add_argument("--no-scheduler", action="store_true", help="Disable startup catch-up & daily close scheduler")
    args = ap.parse_args()
    serve_forever(host=args.host, port=args.port, enable_scheduler=not args.no_scheduler)


if __name__ == "__main__":
    main()
