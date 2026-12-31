#!/bin/bash
# Reference solution: install the staged fan-out engine into /app and run it once
# on the visible dev dataset.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
APP_DIR="${APP_DIR:-/app}"
rm -rf "$APP_DIR/feed"
cp -R "$HERE/files/feed" "$APP_DIR/feed"
cd "$APP_DIR"
if [ -d "$APP_DIR/data/dev" ]; then
  rm -rf "$APP_DIR/out_dev"
  python3 -m feed.cli run --input "$APP_DIR/data/dev" --out "$APP_DIR/out_dev"
fi
echo "solve.sh done: feed engine installed into $APP_DIR/feed"
