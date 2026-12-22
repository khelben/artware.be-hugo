#!/usr/bin/env bash
# Collect the processing Lambda and its libraries (for Lambda's Linux on ARM) in build/.
set -euo pipefail
cd "$(dirname "$0")"
rm -rf build
python3 -m pip install --quiet --disable-pip-version-check --target build \
    --platform manylinux_2_28_aarch64 --python-version 3.13 --implementation cp \
    --only-binary=:all: --no-compile -r requirements.txt
cp app/*.py ../admin/app/gallery.py ../../assets/images/logo.png build/
