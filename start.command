#!/bin/sh
set -eu
cd "$(dirname "$0")"

bundled_python="$HOME/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3"
for interpreter in .venv/bin/python "$bundled_python" python3; do
    if "$interpreter" -c 'import pdfplumber, mysql.connector' 2>/dev/null; then
        exec "$interpreter" watch_server.py "$@"
    fi
done

printf '%s\n' 'SweetBot needs Python with pdfplumber and the MySQL connector. See README.md for installation steps.' >&2
exit 1
