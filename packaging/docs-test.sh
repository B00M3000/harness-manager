#!/usr/bin/env bash
# Keeps the documentation in step with the code. Needs no Docker.
set -euo pipefail
cd "$(dirname "$0")/.."
bad=0; fail() { echo "FAILED: $1" >&2; bad=1; }
# Every command in the help text is on the cheat sheet, and the other way around.
help="$(COLUMNS=80 python3 -I -B hm --help)"
in_help="$(sed -n 's/^    \([a-z][a-z]*\)  .*/\1/p' <<<"$help" | sort -u)"
in_sheet="$(grep -o '`hm [a-z]*' docs/cheatsheet.md | cut -d' ' -f2 | sort -u)"
[ -n "$in_help" ] || fail "found no commands in the output of hm --help"
[ "$in_help" = "$in_sheet" ] || fail "hm's help and docs/cheatsheet.md differ: $(diff <(echo "$in_help") <(echo "$in_sheet") | grep '^[<>]' | tr '\n' ' ')"
# Commands in the other documents exist, also the ones kept from 0.2.
old='up|down|build|accounts|config|shell|versions'
for f in README.md docs/quickstart.md docs/development.md docs/migrating.md; do
  while read -r word; do
    grep -qx "$word" <<<"$in_help" || [[ "$word" =~ ^($old)$ ]] || fail "$f mentions 'hm $word', which hm does not have"
  done < <(grep -oE '(^ *|`|[|] *)hm [a-z]+' "$f" | sed 's/.*hm //' | sort -u)
done
# Links to files in this repository work.
for f in *.md docs/*.md; do
  while IFS= read -r link; do
    [ -e "$(dirname "$f")/${link%%#*}" ] || fail "$f links to $link, which does not exist"
  done < <(grep -oE '\]\([^)]+\)' "$f" | sed 's/^](//; s/)$//' | grep -vE '^(https?:|#)' || true)
done
# Every program is in the file map of AGENTS.md.
for f in hm install.sh packaging/* hmlib/*.py guest/*; do
  [ -f "$f" ] && [ "$f" != hmlib/__init__.py ] || continue
  grep -qE "^\|.*\`(${f%/*}/)?${f##*/}\`.*\|.*\|" AGENTS.md || fail "$f is not in the file map of AGENTS.md"
done
[ "$bad" = 0 ] && echo "docs test passed"
