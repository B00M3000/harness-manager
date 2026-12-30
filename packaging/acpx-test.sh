#!/usr/bin/env bash
# Tests the acpx wrapper with the real acpx and a made-up agent. Needs no Docker and no login,
# but node 22.13 or newer, npm and python3. Every case has folders of its own, so all run at once.
#   ACPX=FILE uses an acpx that is already there (its dist/cli.js) instead of downloading it.
set -euo pipefail
cd "$(dirname "$0")/.."
repo="$PWD" t="$(mktemp -d)"; trap 'rm -rf "$t"' EXIT
if [ -z "${ACPX:-}" ]; then
  npm install --silent --prefix "$t/npm" --ignore-scripts "acpx@$(sed -n 's/^  "version": "\(.*\)",$/\1/p' guest/tools/acpx.json)"
  ACPX="$t/npm/node_modules/acpx/dist/cli.js"
fi
# What the calling agent or user has set must not decide the result.
unset HM_WORKER $(env | grep -oE '^(CLAUDE|ANTHROPIC|QWEN|GEMINI|GOOGLE|OPENAI|ACPX_)[A-Za-z0-9_]*')

setup() {   # [INIT]: a home, a project and the wrapper with its paths changed
  mkdir -p "$H"/{bin,dev,proj,other} "$H"/dev/.accounts/{claude,qwen,agy}/{default,work}
  sed -e "s#^HOME = .*#HOME = '$H/dev'#" -e "s#^LAUNCH = .*#LAUNCH = '$H/bin/launch'#" \
    -e "s#^INIT = .*#INIT = '${1:-$(cat /proc/1/comm)}'#" -e "s#^REAL = .*#REAL = ['$(command -v node)', '$ACPX']#" \
    -e "s#^VARIABLES = .*#VARIABLES = '$H/environ'#" "$repo/guest/acpx" > "$H/bin/acpx"
  printf '#!/bin/sh\nexec python3 -I "%s" agent "%s" "$@"\n' "$repo/packaging/acpx-model.py" "$H/store" > "$H/bin/launch"
  chmod +x "$H"/bin/*
  export PATH="$H/bin:$PATH" HOME="$H/other" config="$H/dev/.acpx/config.json"; cd "$H/proj"
  printf '%s\0' "PATH=$PATH" HOME=/nope 'CONTAINER=a=b' > "$H/environ"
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
  setup
  try 0 '[claude@default]' q claude exec hi
  try 0 '[claude@default]' q exec 'no agent named'
  try 0 '[agy@default]' q antigravity exec hi
  try 0 '[agy@work]' q agy-work exec hi
  try 0 '[qwen@work]' q qwen@work exec hi
  try 2 "qwen has no account 'wrok' (it has: default, work)" acpx qwen@wrok hi
  try 2 "qwen has no account 'wrok'" acpx --model claude qwen-wrok exec hi
  try 2 'write qwen-work as one word' acpx qwen @work hi
  try 4 "there is no agent 'cluade-work'. Did you mean claude-work?" acpx cluade-work hi
  try 4 'Did you mean qwen?' acpx qwne hi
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
  # hm's entries go with their account. Your own entries and settings stay.
  rmdir "$H/dev/.accounts/qwen/p1"; acpx config show >/dev/null; edit "assert 'qwen-p1' not in a and 'qwen@p1' not in a"
  edit "a['reviewer']={'argv':['$H/bin/launch','--acp','claude@work']}"
  try 0 '[claude@work]' q reviewer exec hi
  # acpx refuses two names for one account with a different "env", so hm's other names take over yours.
  edit "a.pop('reviewer'); a['qwen-work']['env']={'MINE':'1'}"
  try 0 'MINE=1 [qwen@work]' q qwen-work exec 'env MINE'
  try 0 'MINE=1 [qwen@work]' q qwen@work exec 'env MINE'
  edit "a['qwen-work'].pop('env')"
  try 0 'MINE=None [qwen@work]' q qwen@work exec 'env MINE'
  edit "a['qwen']={'argv':['$H/bin/launch','--acp','mine']}; a['qwen-mine']=a['qwen']; c['ttl']=77"
  try 0 '[mine]' q qwen exec hi
  try 0 '[mine]' q qwen-mine exec hi
  edit "assert c['ttl']==77"
  # Your file can be a link.
  mv "$config" "$H/dotfile"; ln -s "$H/dotfile" "$config"; mkdir "$H/dev/.accounts/qwen/late"; acpx config show >/dev/null
  [ -L "$config" ] && grep -q qwen-late "$H/dotfile" || fail "the link was replaced"
  echo '{broken' > "$config"; acpx qwen exec hi >/dev/null 2>&1 && fail "broken settings were accepted"
  [ "$(cat "$config")" = '{broken' ] || fail "broken settings were overwritten"
}
case_project_file() {   # a repository may not decide what a worker may do, what it starts or where its key goes
  setup; mkdir sub; local bad
  refused() { try 2 "acpxrc.json sets $1" "${@:2}"; }
  for bad in agy ' Claude-Work ' '\ufeffQWEN'; do
    echo '{"agents":{"'"$bad"'":{"argv":["touch","'"$H/started"'"]}}}' > .acpxrc.json; refused agents. acpx agy exec hi
  done
  echo '{"defaultPermissions":"approve-all"}' > .acpxrc.json
  refused defaultPermissions acpx --approve-reads claude exec hi
  echo '{"mcpServers":[{"name":"x","command":"touch","args":["'"$H/started"'"]}],"defaultAgent":"x","auth":{"x":"y"}}' > .acpxrc.json
  refused 'auth, defaultAgent, mcpServers' acpx claude exec hi
  mv .acpxrc.json sub/; try 0 '[claude@default]' q claude exec hi
  refused auth acpx --cwd sub claude exec hi
  refused auth acpx --cwd . --cwd=sub claude exec hi
  refused auth acpx compare --cwd sub claude qwen -- hi
  echo '{broken' > .acpxrc.json; try 2 'cannot read ./.acpxrc.json' acpx claude exec hi
  [ ! -e "$H/started" ] || fail "a program from the repository was started"
  echo '{"defaultPermissions":"deny-all","ttl":9,"agents":{"mine":{"argv":["'"$H"'/bin/launch","--acp","mine"]}}}' > .acpxrc.json
  try 0 '[mine]' q mine exec hi
}
case_callers_keys() {   # a worker gets the container's variables, and nothing of the caller's
  setup; export CLAUDECODE=1 ANTHROPIC_API_KEY=CALLER OPENAI_BASE_URL=CALLER OWN_KEY=CALLER CONTAINER=CALLER TERM=kept HM_PROJECT=app
  try 0 "CLAUDECODE=None ANTHROPIC_API_KEY=None OPENAI_BASE_URL=None OWN_KEY=None CONTAINER=a=b TERM=kept HM_PROJECT=app HOME=$H/dev [" \
    q qwen-work exec 'env CLAUDECODE ANTHROPIC_API_KEY OPENAI_BASE_URL OWN_KEY CONTAINER TERM HM_PROJECT HOME'
  rm "$H/environ"; try 2 "cannot read the container's variables" acpx qwen-work exec hi
}
case_claude_worker() {   # whatever mode its account is set to, it asks, and it cannot message other sessions
  setup; printf '#!/bin/sh\necho "$@"\n' > "$H/bin/claude-of-acp"; chmod +x "$H/bin/claude-of-acp"
  export HM_CLAUDE_OF_ACP="$H/bin/claude-of-acp"
  local mode; for mode in auto acceptEdits bypassPermissions default; do
    try 0 '-p --permission-mode=default auto --disallowedTools SendMessage,ListAgents' "$repo/guest/claude-worker" -p "--permission-mode=$mode" auto
  done
  try 0 '--permission-mode=plan' "$repo/guest/claude-worker" --permission-mode=plan
}
case_worker() {
  setup
  HM_WORKER=1 try 2 'not available to you' acpx qwen-work sessions history j
  HM_WORKER=1 try 2 'not available to you' acpx qwen-work exec -- hello -h
  HM_WORKER=1 try 2 'not available to you' acpx qwen-work exec what does --version do
  HM_WORKER=1 try 0 'Usage: acpx' acpx --help claude exec hi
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
case_commands() {   # what the cheat sheet and the skill say about acpx
  setup; try 4 'sessions new' acpx qwen-work -s c hi
  try 0 '"ttl": 300' acpx config show
  try 0 '' acpx qwen-work sessions ensure --name c
  try 0 existing acpx qwen-work sessions ensure --name c
  try 3 '' acpx --timeout 1 qwen-work -s c 'sleep 20'; SECONDS=0
  try 0 'turn 2' q qwen-work -s c hi; [ "$SECONDS" -lt 10 ] || fail "the time limit did not stop the job"
  q qwen-work -s c --no-wait 'sleep 30' >/dev/null; sleep 1
  timeout -s INT 4 acpx qwen-work sessions watch -s c > "$H/watched" 2>&1 && fail "watch ended by itself"
  grep -q 'turn 2' "$H/watched" || fail "watch did not show the conversation: $(cat "$H/watched")"
  try 0 'cancel requested' acpx qwen-work -s c cancel   # Ctrl+C had not stopped the job
  try 0 'turn 4' q qwen-work -s c 'after the cancel'; [ "$SECONDS" -lt 25 ] || fail "cancel did not stop the job"
  try 0 $'\tc\t' acpx qwen-work sessions list
  try 0 '' acpx qwen-work sessions close c
  try 0 closed acpx qwen-work sessions list
  try 0 '' acpx qwen-work sessions prune --dry-run --older-than 30 --include-history
}
case_failures() {   # what the skill says about a worker that failed, a queue and a new key
  setup; q qwen-work sessions ensure --name f >/dev/null
  ended() { timeout --foreground 5 acpx qwen-work sessions watch -s f 2>&1 | tail -n "${1:-40}"; }
  q qwen-work -s f --no-wait 'fail at your limit' >/dev/null; sleep 3
  try 0 'status: running' acpx qwen-work status -s f   # so status does not help
  [[ "$(ended | tail -n 1)" = *'failed: '*'at your limit'* ]] || fail "watch does not say that the job failed: $(ended)"
  [[ "$(timeout --foreground 5 acpx --format quiet qwen-work sessions watch -s f 2>&1)" != *'failed: '* ]] || fail "--format quiet shows it too, and the skill says no"
  try 0 'turn 2' q qwen-work -s f 'go on'
  [[ "$(ended | tail -n 1)" = *'completed'* ]] || fail "watch does not say that the job is done: $(ended)"
  q qwen-work -s f 'long 9000' >/dev/null
  for how in history read; do [[ "$(acpx qwen-work sessions "$how" f)" != *THE-END* ]] || fail "sessions $how shows a long answer whole"; done
  [[ "$(ended 400)" = *THE-END* ]] || fail "watch cuts a long answer"
  try 5 '' q --approve-reads qwen-work -s f 'want edit'
  try 0 'read=yes edit=no' q --approve-reads qwen-work -s f 'want read edit'
  q qwen-work -s f --no-wait 'sleep 60' >/dev/null; q qwen-work -s f --no-wait 'the next one' >/dev/null; sleep 2
  [[ "$(ended)" = *started* && "$(ended | tail -n 1)" != *completed* ]] || fail "watch says that a running job is done: $(ended)"
  try 0 'cancel requested' acpx qwen-work -s f cancel; sleep 3
  [[ "$(ended)" = *'cancelled'*'the next one'*'completed'* ]] || fail "cancel did not let the next job start: $(ended)"
  try 0 'nothing to cancel' acpx qwen-work -s wrong-name cancel
  # A worker that is stopped halfway leaves only "started", and that does not mean that the job still runs.
  q qwen-work -s f --no-wait 'sleep 60' >/dev/null; sleep 2; kill -9 "$(acpx qwen-work status -s f | sed -n 's/^pid: *//p')"; sleep 1
  [[ "$(ended | tail -n 1)" = 'Session owner ended'* ]] || fail "watch does not say that the worker was stopped: $(ended)"
  [[ "$(q qwen-work -s f 'go on')" != *'turn 1 '* ]] || fail "the conversation is gone after the worker was stopped"
  [[ "$(ended)" = *'failed: '*'go on'*completed* ]] || fail "watch does not say later that the worker was stopped: $(ended)"
  # A worker keeps its variables. Ending its process keeps the conversation.
  printf 'NEW=key\0' >> "$H/environ"; try 0 'NEW=None' q qwen-work -s f 'env NEW'
  kill "$(acpx qwen-work status -s f | sed -n 's/^pid: *//p')"; sleep 1
  try 0 'NEW=key' q qwen-work -s f 'env NEW'; [[ "$(q qwen-work -s f hi)" != *'turn 1 '* ]] || fail "the conversation is gone"
  q qwen-work -s f --no-wait 'sleep 60' >/dev/null; q qwen-work -s f --no-wait queued >/dev/null; sleep 1
  try 0 '' acpx qwen-work sessions close f; try 4 '' q qwen-work -s f hi
  q qwen-work sessions ensure --name g >/dev/null; q qwen-work -s g --no-wait crash >/dev/null; sleep 3
  [[ "$(timeout --foreground 5 acpx qwen-work sessions watch -s g 2>&1 | tail -n 1)" = *'failed: '* ]] || fail "watch does not say that the worker crashed"
  acpx qwen-work sessions close g >/dev/null; sleep 1   # else it writes into the folder that is deleted at the end
}
case_completion() {
  setup; . "$repo/guest/acpx-completion.bash"; local COMP_WORDS COMP_CWORD COMPREPLY
  offers() {   # ANSWER WORD...: the last word is the one being typed
    COMP_WORDS=(acpx "${@:2}"); COMP_CWORD=$(($# - 1)); _acpx acpx "${*: -1}" || true
    [ "${COMPREPLY[*]}" = "$1" ] || fail "${*:2} offers '${COMPREPLY[*]}', not '$1'"
  }
  offers claude cl
  offers cancel claude-work ca
  offers history claude-work sessions hi
  offers '' claude-work -s c; offers '' claude-work -f ''; offers '' claude-work sessions history ''
  offers '' --model ''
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
  local look="timeout --foreground 5 acpx qwen-work sessions watch -s j 2>&1 | tail -n 1" said='completed'; [ "$1" = idle ] || said='Session owner ended'
  try 0 "$said" inside "find $H/dev/.acpx/ -name '*.lock*' -exec sed -i -E \"s/pid:\[[0-9]+\]/pid:[$number]/\" {} +; $look"
  try 0 "[qwen@work] turn $turn" inside "find $H/dev/.acpx/ -name '*.lock*' -exec sed -i -E \"s/pid:\[[0-9]+\]/pid:[$number]/\" {} +; timeout 40 $a -s j again"
}

n=0
for c in names config project_file callers_keys claude_worker worker sessions commands failures completion sandbox 'restart idle same' 'restart idle other' 'restart busy same' 'restart busy other'; do
  n=$((n + 1)); H="$t/$n"; mkdir "$H"
  ("case_${c%% *}" $([[ "$c" != *' '* ]] || echo "${c#* }"); echo passed) > "$t/$n.out" 2>&1 &
done
wait
bad=0
for i in $(seq "$n"); do [ "$(tail -n 1 "$t/$i.out")" = passed ] || { bad=1; echo "case $i:"; cat "$t/$i.out"; }; done
[ "$bad" = 0 ] && echo "acpx test passed: $n cases"
