#!/usr/bin/env bash
# Keeps the documentation in step with the code. Needs no Docker.
set -euo pipefail
cd "$(dirname "$0")/.."
bad=0; fail() { echo "FAILED: $1" >&2; bad=1; }
# Every command in the help text is on the cheat sheet, and the other way around.
in_help="$(sed -n '2,/^set -/s/^# hm \([a-z]*\).*/\1/p' hm | sort -u)"
in_sheet="$(grep -o '`hm [a-z]*' docs/cheatsheet.md | cut -d' ' -f2 | sort -u)"
[ "$in_help" = "$in_sheet" ] || fail "hm's help and docs/cheatsheet.md differ: $(diff <(echo "$in_help") <(echo "$in_sheet") | grep '^[<>]' | tr '\n' ' ')"
# The help text is printed in full and nothing after it.
last="$(($(grep -n -m1 '^set -' hm | cut -d: -f1) - 1))"
grep -q "sed -n '2,${last}s/" hm || fail "usage in hm should print lines 2-$last"
# Links to files in this repository work.
for f in *.md docs/*.md; do
  while IFS= read -r link; do
    [ -e "$(dirname "$f")/${link%%#*}" ] || fail "$f links to $link, which does not exist"
  done < <(grep -oE '\]\([^)]+\)' "$f" | sed 's/^](//; s/)$//' | grep -vE '^(https?:|#)' || true)
done
# Every program and skill is in the file map of AGENTS.md.
for f in hm harness git-login claude-worker acpx qwen-models hm-msg skills/*/SKILL.md ./*.sh ./*.bash packaging/*.{sh,bash,py}; do f="${f#./}"; grep -qF "\`$f\`" AGENTS.md || fail "$f is not in the file map of AGENTS.md"; done
[ "$bad" = 0 ] && echo "docs test passed"
