#!/usr/bin/env bash
# Tests the acpx wrapper with the real acpx and a made-up agent. Needs no Docker and no login,
# but node 22.13 or newer, npm and python3. Every case has folders of its own, so all run at once.
#   ACPX=FILE uses an acpx that is already there (its dist/cli.js) instead of downloading it.
set -euo pipefail
cd "$(dirname "$0")/.."
repo="$PWD" t="$(mktemp -d)"; trap 'rm -rf "$t"' EXIT
if [ -z "${ACPX:-}" ]; then
  npm install --silent --prefix "$t/npm" --ignore-scripts "acpx@$(sed -n 's/^ARG ACPX_VERSION=//p' Dockerfile)"
  ACPX="$t/npm/node_modules/acpx/dist/cli.js"
fi
# What the calling agent or user has set must not decide the result.
unset HM_WORKER $(env | grep -oE '^(CLAUDE|ANTHROPIC|QWEN|GEMINI|GOOGLE|OPENAI|ACPX_)[A-Za-z0-9_]*')

setup() {   # [INIT]: a home, a project and the wrapper with its paths changed
  mkdir -p "$H"/{bin,dev,proj,other} "$H"/dev/.accounts/{claude,qwen,agy}/{default,work}
  sed -e "s#^HOME = .*#HOME = '$H/dev'#" -e "s#^LAUNCH = .*#LAUNCH = '$H/bin/launch'#" \
    -e "s#^INIT = .*#INIT = '${1:-$(cat /proc/1/comm)}'#" -e "s#^REAL = .*#REAL = ['$(command -v node)', '$ACPX']#" "$repo/acpx" > "$H/bin/acpx"
  printf '#!/bin/sh\nexec python3 -I "%s" agent "%s" "$@"\n' "$repo/packaging/acpx-model.py" "$H/store" > "$H/bin/launch"
  chmod +x "$H"/bin/*
  export PATH="$H/bin:$PATH" HOME="$H/other" config="$H/dev/.acpx/config.json"; cd "$H/proj"
}
fail() { echo "FAILED: $1"; exit 1; }
try() {   # EXIT-CODE TEXT COMMAND...: the output must contain TEXT
  local want="$1" text="$2" out rc=0; shift 2
  out="$("$@" 2>&1)" || rc=$?
  [ "$rc" = "$want" ] && [[ "$out" = *"$text"* ]] || fail "$* gave $rc, not $want with '$text': $out"
}
q() { acpx --format quiet "$@"; }
edit() { python3 -c "import json,sys; p='$config'; c=json.load(open(p)); a=c['agents']; $1; json.dump(c,open(p,'w'))"; }
# Something like a container: its own process numbers, and it ends with its first process.
if unshare -Ur --pid --fork --mount-proc true 2>/dev/null; then
  inside() { unshare -Ur --pid --fork --mount-proc --kill-child bash -c "$1; :"; }
else   # Ubuntu does not let ordinary users do that
  inside() { sudo unshare --pid --fork --mount-proc --kill-child setpriv --reuid="$(id -u)" --regid="$(id -g)" --clear-groups \
    env HOME="$HOME" PATH="$PATH" bash -c "$1; :"; }
fi

case_names() {
  setup; export CLAUDECODE=1 CLAUDE_CODE_SESSION_ID=x CLAUDE_CODE_MAX_OUTPUT_TOKENS=5
  try 0 "CLAUDECODE=None CLAUDE_CODE_SESSION_ID=None CLAUDE_CODE_MAX_OUTPUT_TOKENS=5 HOME=$H/dev [claude@default]" \
    q claude exec 'env CLAUDECODE CLAUDE_CODE_SESSION_ID CLAUDE_CODE_MAX_OUTPUT_TOKENS HOME'
  try 0 '[claude@default]' q exec 'no agent named'
  try 0 '[agy@default]' q antigravity exec hi
  try 0 '[agy@work]' q agy-work exec hi
  try 0 '[qwen@work]' q qwen@work exec hi
  try 2 "qwen has no account 'wrok' (it has: default, work)" acpx qwen@wrok hi
  try 2 "qwen has no account 'wrok'" acpx --model claude qwen-wrok exec hi
  try 2 'write qwen-work as one word' acpx qwen @work hi
  # Names in a prompt are only text.
  try 0 'ask claude@bob about it' q qwen-work exec ask claude@bob about it
  try 0 'tell qwen @work' q --cwd . qwen-work exec tell qwen @work
  # Accounts come and go without a rebuild.
  mkdir "$H/dev/.accounts/qwen/new"; try 0 '[qwen@new]' q qwen-new exec hi
  rmdir "$H/dev/.accounts/qwen/new"; try 2 "no account 'new'" acpx qwen-new exec hi
  mkdir "$H/dev/.accounts/qwen/Work"; try 2 "two accounts called 'work'" acpx qwen-work exec hi
}
case_config() {
  setup
  local i; for i in {1..15}; do (mkdir "$H/dev/.accounts/qwen/p$i"; acpx config show 2>&1 >/dev/null) & done > "$H/errors"; wait
  [ ! -s "$H/errors" ] || fail "15 calls at once: $(cat "$H/errors")"
  edit "missing=[i for i in range(1,16) if f'qwen-p{i}' not in a]; assert not missing, missing"
  # Your own entries and settings stay.
  edit "a['qwen']={'argv':['$H/bin/launch','--acp','mine']}; a['qwen-mine']=a['qwen']; c['ttl']=77"
  try 0 '[mine]' q qwen exec hi
  try 0 '[mine]' q qwen-mine exec hi
  edit "assert c['ttl']==77"
  echo '{"agents":{"agy":{"argv":["false"]}},"defaultPermissions":"approve-all"}' > .acpxrc.json
  try 1 "this project's .acpxrc.json replaces agy." acpx agy exec hi; rm .acpxrc.json
  echo '{broken' > "$config"; acpx qwen exec hi >/dev/null 2>&1 && fail "broken settings were accepted"
  [ "$(cat "$config")" = '{broken' ] || fail "broken settings were overwritten"
}
case_callers_keys() {
  setup; local d="$H/dev/.accounts"
  echo '{"env":{"ANTHROPIC_API_KEY":"CALLER","PATH":"/nope"}}' > "$d/claude/default/settings.json"
  printf 'export OWN_KEY=CALLER\n # x\nB = 2\n' > "$d/qwen/default/.env"
  export CLAUDE_CONFIG_DIR="$d/claude/default" QWEN_HOME="$d/qwen/default" ANTHROPIC_API_KEY=CALLER OWN_KEY=CALLER B=2 KEEP=yes
  try 0 'ANTHROPIC_API_KEY=None OWN_KEY=None B=None KEEP=yes' q qwen-work exec 'env ANTHROPIC_API_KEY OWN_KEY B KEEP'
  echo '{' > "$d/claude/default/settings.json"; try 0 '[claude@work]' q claude-work exec hi
}
case_worker() {
  setup
  HM_WORKER=1 try 2 'not available to you' acpx qwen-work sessions history j
  try 0 'not available to you' q qwen exec 'run acpx claude exec hi'
  try 0 'not available to you' q qwen exec 'run env -u HM_WORKER acpx claude exec hi'
}
case_sessions() {   # one conversation, also from a subfolder and with Antigravity's HOME
  setup; git init -q .; mkdir -p sub/deep; q qwen-work sessions ensure --name j >/dev/null
  try 0 '[qwen@work] turn 1' q qwen-work -s j one
  cd sub/deep; HOME="$H/dev/.accounts/agy/work" try 0 '[qwen@work] turn 2' q qwen-work -s j two; cd ../..
  try 0 'two' acpx qwen-work sessions history j
  # A follow-up waits for the job before it.
  q qwen-work -s j --no-wait 'sleep 5 JOB' >/dev/null; SECONDS=0
  try 0 'turn 4' q qwen-work -s j 'what was the result'
  [ "$SECONDS" -ge 3 ] || fail "the follow-up did not wait"
  echo 'text from a file' > job.md; try 0 'turn 5 in '"$H/proj"': text from a file' q qwen-work -s j -f job.md
  q qwen-work sessions close j >/dev/null
}
case_sandbox() {   # refused, and the locks of a live worker stay
  setup; q qwen-work sessions ensure --name live >/dev/null
  q qwen-work -s live --no-wait 'sleep 6' >/dev/null; sleep 1
  locks() { (cd "$H/dev/.acpx" && find queues sessions -name '*.lock' | sort); }
  local before; before="$(locks)"; [ -n "$before" ] || fail "a busy worker has no locks, so this tests nothing"
  try 0 'cannot work inside a sandbox' inside 'acpx claude exec hi'
  [ "$(locks)" = "$before" ] || fail "the locks changed"
  try 0 'turn 2' q qwen-work -s live second
  q qwen-work sessions close live >/dev/null
}
case_restart() {   # idle|busy same|other: the next container has the same namespace number, or another
  setup bash; local a='acpx --format quiet qwen-work' first number='4026530001' turn=2
  first="$a sessions ensure --name j; $a -s j one"
  if [ "$1" = busy ]; then first="$first; $a -s j --no-wait 'sleep 30'; $a -s j --no-wait queued; sleep 1.5"; turn=3; fi
  inside "$first" >/dev/null
  compgen -G "$H/dev/.acpx/queues/*.lock" >/dev/null || fail "no lock was left behind, so this tests nothing"
  [ "$2" = other ] || number="\$(readlink /proc/self/ns/pid | tr -dc 0-9)"
  sleep 1
  try 0 "[qwen@work] turn $turn" inside "find $H/dev/.acpx/ -name '*.lock*' -exec sed -i -E \"s/pid:\[[0-9]+\]/pid:[$number]/\" {} +; timeout 40 $a -s j again"
}

n=0
for c in names config callers_keys worker sessions sandbox 'restart idle same' 'restart idle other' 'restart busy same' 'restart busy other'; do
  n=$((n + 1)); H="$t/$n"; mkdir "$H"
  ("case_${c%% *}" $([[ "$c" != *' '* ]] || echo "${c#* }"); echo passed) > "$t/$n.out" 2>&1 &
done
wait
bad=0
for i in $(seq "$n"); do [ "$(tail -n 1 "$t/$i.out")" = passed ] || { bad=1; cat "$t/$i.out"; }; done
[ "$bad" = 0 ] && echo "acpx test passed: $n cases"
