#!/usr/bin/env bash
# CodeMRI launcher.
#   codemri.sh [project] [--port N] [--no-open]    start the viewer
#   codemri.sh wire|unwire <project>|--user        add or remove the Claude Code recorder
#   codemri.sh sample                              rebuild the fictional sample project
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export TOS_HOME="${TOS_HOME:-$(dirname "$SCRIPT_DIR")}"
PY=$(command -v python3 || command -v python)
case "$1" in
    wire|unwire) exec "$PY" "$SCRIPT_DIR/record.py" "$@" ;;
    sample)      exec "$PY" "$SCRIPT_DIR/make_sample.py" ;;
    *)           exec "$PY" "$SCRIPT_DIR/serve.py" "$@" ;;
esac
