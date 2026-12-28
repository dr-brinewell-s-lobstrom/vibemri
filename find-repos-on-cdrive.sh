#!/usr/bin/env bash
cmd //c 'dir /s /b /a C:\.git' 2>/dev/null | tr -d '\r' |
while IFS= read -r g; do
  r=${g%\\.git}
  n=$(git -C "$r" rev-list --count --first-parent HEAD 2>/dev/null </dev/null) && printf '%6d  %s\n' "$n" "$r"
done
