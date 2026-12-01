# coding: utf-8
"""flames-ws-cli 打包入口：直接调用 scripts.cli.main()。

强制 stdout/stderr 使用 UTF-8，避免 Windows 控制台与管道重定向时中文乱码。
显式导入 openpyxl，确保 PyInstaller 静态分析能收集该依赖（content_reader 在函数内动态导入）。
"""
import sys
import io

if sys.stdout and sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
    try:
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    except Exception:
        pass
if sys.stderr and sys.stderr.encoding and sys.stderr.encoding.lower() != "utf-8":
    try:
        sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")
    except Exception:
        pass

import openpyxl  # noqa: F401  提前收集依赖

from scripts.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
