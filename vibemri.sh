#!/usr/bin/env bash
# VibeMRI launcher.
#   vibemri.sh [project] [--port N] [--no-open]    start the viewer
#   vibemri.sh wire|unwire <project>|--user        add or remove the Claude Code recorder
#   vibemri.sh sample                              rebuild the fictional sample project
# The viewer always has a visible window: the terminal it was started from or, on Windows
# when there is none (started by a program), a new Windows Terminal window.
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export TOS_HOME="${TOS_HOME:-$(dirname "$SCRIPT_DIR")}"
for PY in python3 python; do "$PY" -c "" 2>/dev/null && break; done      # Windows has a python3 that only opens the Store

seen() { [ -t 0 ] || [ -t 1 ] || [ -t 2 ] || [ -n "$VIBEMRI_WINDOW$SSH_CONNECTION" ]; }

new_window() {
    local a args=()
    for a in "$@"; do
        [ -d "$a" ] && a="$(cygpath -ma "$a")"      # the new window starts in another folder
        args+=("${a//;/\\;}")                       # wt splits its command line at a bare ;
    done
    exec wt.exe -w -1 --title VibeMRI --suppressApplicationTitle -- \
        "$(cygpath -w /usr/bin/env.exe)" VIBEMRI_WINDOW=1 /usr/bin/bash -l "$SCRIPT_DIR/vibemri.sh" "${args[@]}"
}

case "$1" in
    wire|unwire) exec "$PY" "$SCRIPT_DIR/record.py" "$@" ;;
    sample)      exec "$PY" "$SCRIPT_DIR/make_sample.py" ;;
    *)           if ! seen && command -v wt.exe >/dev/null && command -v cygpath >/dev/null; then new_window "$@"; fi
                 exec "$PY" "$SCRIPT_DIR/serve.py" "$@" ;;
esac
