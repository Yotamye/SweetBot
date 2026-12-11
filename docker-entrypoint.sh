#!/bin/sh
set -eu

python -m database
exec python server.py --bind 0.0.0.0 "$@"
