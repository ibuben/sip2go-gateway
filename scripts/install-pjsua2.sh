#!/bin/bash
set -euo pipefail

PJ_VERSION="${PJ_VERSION:-2.15.1}"
VENV_PYTHON="${VENV_PYTHON:-$(cd "$(dirname "$0")/.." && pwd)/venv/bin/python}"
BUILD_DIR="${BUILD_DIR:-/usr/src/pjproject}"
PJ_LIB_PATH="$BUILD_DIR/pjlib/lib:$BUILD_DIR/pjlib-util/lib:$BUILD_DIR/pjnath/lib:$BUILD_DIR/pjmedia/lib:$BUILD_DIR/pjsip/lib:$BUILD_DIR/third_party/lib"

echo "==> Installing build dependencies..."
apt-get update -qq
apt-get install -y -qq \
    build-essential \
    swig \
    python3-dev \
    libssl-dev \
    libasound2-dev \
    libsamplerate0-dev \
    libspeex-dev \
    libopus-dev \
    git

echo "==> Fetching pjproject ${PJ_VERSION}..."
mkdir -p "$(dirname "$BUILD_DIR")"
if [ ! -d "$BUILD_DIR/.git" ]; then
    rm -rf "$BUILD_DIR"
    git clone --depth 1 --branch "${PJ_VERSION}" https://github.com/pjsip/pjproject.git "$BUILD_DIR"
fi

cd "$BUILD_DIR"

echo "==> Configuring pjproject..."
./configure CFLAGS="-fPIC" --enable-shared

echo "==> Building pjproject (this may take a few minutes)..."
make dep
make -j"$(nproc)"

echo "==> Building Python bindings..."
cd pjsip-apps/src/swig/python
make clean || true
make

echo "==> Installing pjsua2 into venv..."
"$VENV_PYTHON" setup.py install

echo ""
echo "==> Register PJSIP shared libraries (choose one):"
echo "  A) system-wide:  cd $BUILD_DIR && make install && ldconfig"
echo "  B) per-session:  use $(cd "$(dirname "$0")/.." && pwd)/start.sh"
echo ""

echo "==> Verifying import..."
LD_LIBRARY_PATH="$PJ_LIB_PATH${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}" \
    "$VENV_PYTHON" -c "import pjsua2; print('pjsua2 OK')"

echo "Done."
