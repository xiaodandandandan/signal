"""A-share daily moving-average scanner with Chan stroke and hub structures."""

import sys

__version__ = "1.1.0"

MIN_PYTHON = (3, 10)

# Fail with a readable sentence instead of a SyntaxError deep inside an import.
if sys.version_info < MIN_PYTHON:
    raise SystemExit(
        "需要 Python %d.%d 或更高版本，当前解释器为 %d.%d.%d（%s）。\n"
        "请安装新版 Python 后重试，或用 py -3.12 scan.py 这类指定版本的方式启动。"
        % (*MIN_PYTHON, *sys.version_info[:3], sys.executable)
    )
