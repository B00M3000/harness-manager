#!/usr/bin/env bash
# Turns the files in the current folder into those of a later hm that nobody will release, for tests:
#   packaging/made-up.sh VERSION KIND [WORD]   KIND is what hmlib/changes.py knows: LIVE, RESTART or MOVE, or "RESTART, security=True"
# Works in a checkout and in the folder of a package. WORD makes other files with the same number.
set -euo pipefail
[ -f hmlib/changes.py ] && [ -d guest ]
echo "$1" > VERSION
echo "CHANGES = {\"$1\": Change($2)}   # a test" >> hmlib/changes.py
echo "$1${3:+ $3}" > guest/made-up; chmod 644 guest/made-up   # so that a test sees which scripts a project has
if [ -f ID ]; then "$(dirname "$0")/hm-keep" --id . > "${TMPDIR:-/tmp}/id.$$"; mv "${TMPDIR:-/tmp}/id.$$" ID; chmod 644 ID; fi
