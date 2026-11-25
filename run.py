#!/usr/bin/env python3
"""JDReader 启动入口：python3 run.py"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from jdreader.server import serve  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="读取 BOSS 直聘岗位 JD 的本地工具")
    parser.add_argument("--port", type=int, default=8790, help="本地端口，默认 8790")
    parser.add_argument("--no-open", action="store_true", help="不自动打开浏览器")
    args = parser.parse_args()
    return serve(port=args.port, open_browser=not args.no_open)


if __name__ == "__main__":
    raise SystemExit(main())
