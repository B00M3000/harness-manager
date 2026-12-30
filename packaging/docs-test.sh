#!/usr/bin/env bash
# Keeps the documentation in step with the code. Needs no Docker.
set -euo pipefail
cd "$(dirname "$0")/.."
bad=0; fail() { echo "FAILED: $1" >&2; bad=1; }
# The commands that the maintainer agreed to. The help and the cheat sheet show these and no others.
agreed="$(printf '%s\n' init window run enter ls set stop rm git account setup update | sort)"
old='up|down|build|auth|accounts|config|version|shell'   # from 0.2: they work, but only the README and the changelog name them
never='start|restart|port|memory|tools|doctor|versions'  # were never in a release
differ() { diff <(echo "$1") <(echo "$2") | grep '^[<>]' | tr '\n' ' '; }
help="$(python3 -I -B hm --help)"
in_help="$(sed -n 's/^  \([a-z][a-z]*\)  .*/\1/p' <<<"$help" | sort -u)"
in_sheet="$(grep -oE '`hm [a-z]+' docs/cheatsheet.md | cut -d' ' -f2 | grep -vx help | sort -u)"
[ "$in_help" = "$agreed" ] || fail "hm --help differs from the agreed commands: $(differ "$agreed" "$in_help")"
[ "$in_sheet" = "$agreed" ] || fail "docs/cheatsheet.md differs from the agreed commands: $(differ "$agreed" "$in_sheet")"
# Commands in the other documents exist. The guide for moving has steps to do with 0.2, so it may use its commands.
used() { grep -ohE '(^ *|`|\| |ssh [^ ]+ )hm [a-z]+' "$1" | sed 's/.*hm //' | sort -u; }
for f in README.md AGENTS.md docs/*.md; do
  case "$f" in README.md|docs/migrating.md|docs/design.md) also="$old" ;; *) also='-' ;; esac
  while read -r word; do
    grep -qx "$word" <<<"$agreed" || [[ "$word" =~ ^(acp|help|$also)$ ]] || fail "$f mentions 'hm $word', which is not a command to show"
  done < <(used "$f")
done
# In no text of hm and in no document: commands that never came out.
text="$(git ls-files -co --exclude-standard hmlib guest docs completion README.md AGENTS.md install.sh packaging zed-settings.json | grep -v '^packaging/docs-test.sh$' | while read -r f; do [ ! -f "$f" ] || echo "$f"; done)"
if found="$(grep -nE "\bhm ($never)( |\$|\`|\"|')" $text CHANGELOG.md | grep -v 'hm tools volume')"; then fail "commands that do not exist: $found"; fi
# Options after a command in the documents are options of that command. Those after a tool are for the tool.
while read -r command option; do
  case "$command" in acp|help) continue ;; account) shown="$(for c in ls set unset rm export import; do python3 -I -B hm account $c --help; done)" ;; *) shown="$(python3 -I -B hm "$command" --help)" ;; esac
  grep -qE -- "(^|[ ,])$option\b" <<<"$shown" || fail "the documents use 'hm $command $option', which hm does not have"
done < <(grep -ohE '`hm [a-z]+[^`]*`|^hm [a-z]+.*' README.md docs/cheatsheet.md docs/quickstart.md docs/editors.md | tr -d '`' | sed -E 's/ -- .*//; s/  *#.*//; s/^(hm run .*(claude|qwen|agy)(@[^ ]+)?) .*/\1/' \
  | grep -vE "^hm ($old) " | awk '{for (i = 3; i <= NF; i++) if ($i ~ /^--[a-z]/) {sub(/[^a-z-]+$/, "", $i); print $2, $i}}' | sort -u)
# Links to files in this repository work, and to headings in them.
anchors() { awk '/^ *```/ {code = !code} !code && /^#+ /' "$1" | sed -E 's/^#+ +//' | tr '[:upper:]' '[:lower:]' | sed 's/[^a-z0-9 _-]//g; s/ /-/g'; }   # as GitHub makes them
for f in *.md docs/*.md; do
  while IFS= read -r link; do
    to="$(dirname "$f")/${link%%#*}"; case "$link" in \#*) to="$f" ;; esac
    if [ ! -e "$to" ]; then fail "$f links to $link, which does not exist"
    elif [[ "$link" == *.md#* || "$link" == \#* ]] && ! grep -qxF -- "${link#*#}" <<<"$(anchors "$to")"; then fail "$f links to $link, but there is no such heading"; fi
  done < <(grep -oE '\]\([^)]+\)' "$f" | sed 's/^](//; s/)$//' | grep -vE '^https?:' || true)
done
# Every document names the same systems for the trial.
while IFS= read -r line; do
  [[ "$line" == *"Ubuntu 24.04 and 26.04, and Fedora 44 and 45"* ]] || fail "not the systems of the trial: $line"
done < <(grep -n 'trial version first, for' README.md docs/*.md)
for f in README.md docs/migrating.md; do
  grep -q 'trial version first, for' "$f" && grep -q 'trial is called `v0.3.0`, and the normal version after it gets a new number' "$f" || fail "$f does not say what the trial is"
done
# Every program and skill is in the file map of AGENTS.md.
for f in hm install.sh packaging/* hmlib/*.py guest/* guest/skills/*/SKILL.md completion/*; do
  [ -f "$f" ] && [ "$f" != hmlib/__init__.py ] || continue
  grep -qE "^\|.*\`(${f%/*}/)?${f##*/}\`.*\|.*\|" AGENTS.md || fail "$f is not in the file map of AGENTS.md"
done
[ "$bad" = 0 ] && echo "docs test passed"
