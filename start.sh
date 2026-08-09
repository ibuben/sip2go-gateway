#!/bin/bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
BUILD_DIR="${PJPROJECT_DIR:-/usr/src/pjproject}"

export LD_LIBRARY_PATH="$BUILD_DIR/pjlib/lib:$BUILD_DIR/pjlib-util/lib:$BUILD_DIR/pjnath/lib:$BUILD_DIR/pjmedia/lib:$BUILD_DIR/pjsip/lib:$BUILD_DIR/third_party/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"

cd "$ROOT"
exec ./venv/bin/python run.py "$@"
