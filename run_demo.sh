#!/usr/bin/env bash
# Run the plant map demo on macOS or Linux:  ./run_demo.sh
set -e
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then
  echo "Setting up for the first time, this takes a minute..."
  python3 -m venv .venv
fi
.venv/bin/python -m pip install -q --disable-pip-version-check -r requirements.txt
exec .venv/bin/python run_demo.py "$@"
