#!/bin/sh
# Start the local dashboard on macOS / Linux. A scan only runs when the
# "重新扫描" button on the page is pressed; starting the server never scans.
set -e
cd "$(dirname "$0")"

if [ -x ".venv/bin/python" ]; then
    PY=".venv/bin/python"
elif command -v python3 >/dev/null 2>&1; then
    PY="python3"
elif command -v python >/dev/null 2>&1; then
    PY="python"
else
    echo "未找到 Python。请先安装 Python 3.10 或更高版本：https://www.python.org/downloads/" >&2
    exit 1
fi

exec "$PY" dashboard.py "$@"
