#!/usr/bin/env bash
# No arguments -> GUI (or a text prompt on a headless box). With arguments -> CLI.
cd "$(dirname "$0")/.."
if [ ! -x .venv-linux/bin/python ]; then
    echo "YTGrab is not installed yet - running the installer first..."
    bash ubuntu/install.sh
fi
exec .venv-linux/bin/python ytgrab.py "$@"
