#!/usr/bin/env bash
# Messages between real Claude Code sessions of two accounts, in the image that "hm build" made. The model is
# made up, so it needs no login. hm-msg finds the sessions, Claude Code's own SendMessage tool sends.
# It fails when a new Claude Code no longer takes such an address, or keeps its inboxes somewhere else.
# It writes made-up accounts into hm-accounts: use a throwaway machine.
set -euo pipefail
cd "$(dirname "$0")"
t="$(mktemp -d)"; chmod 755 "$t"
fail() { echo "FAILED: $1"; exit 1; }
in_() { local p="$1"; shift; docker exec -w "$t/$p" "hm-$p" "$@"; }
s() { local p="$1"; shift; in_ "$p" python3 /tmp/hm-msg-session.py "$@"; }
finish() {
  local rc=$? p f
  [ "$rc" = 0 ] || for p in msg-one msg-two; do for f in alice bob careless eve; do
    echo "== $p, $f:"; in_ "$p" cat "/tmp/$f.screen" 2>/dev/null | sed 's/\x1b\[[0-9;?<>=]*[A-Za-z]/ /g' | tail -c 1500 || true
  done; done
  hm down msg-one || true; hm down msg-two || true; exit "$rc"
}
trap finish EXIT
start() {   # PROJECT NAME ACCOUNT PID [OPTION...]
  docker exec -d -e "HM_TEST_FOLDERS=$t/msg-one:$t/msg-two" -w "$t/$1" "hm-$1" bash -c 'python3 /tmp/hm-msg-session.py start "$@" > "/tmp/$1.error" 2>&1' start "${@:2}"
  s "$1" saw "$3" "I am $2" || { in_ "$1" cat "/tmp/$2.error"; fail "$2 did not start"; }
}
message() { echo "<cross-session-message from=\"uds:[^\"]+\" from-name=\"$1\"[^>]*>\n$2"; }   # what a model sees of one
address() { in_ msg-one hm-msg ls | grep "$1" | grep -o 'uds:[^ ]*'; }

for p in msg-one msg-two; do
  mkdir "$t/$p"; hm up "$t/$p" --no-docker
  docker cp -q acpx-model.py "hm-$p:/tmp/"; docker cp -q hm-msg-session.py "hm-$p:/tmp/"
  in_ "$p" touch /tmp/hm-msg-model.log
  docker exec -d "hm-$p" python3 /tmp/acpx-model.py model 18766 /tmp/hm-msg-model.log
done

echo "== two projects, with one accounts folder and sessions with the same process ID"
start msg-one alice msg-a 0 --permission-mode default --allowedTools Bash
start msg-one bob msg-b 4000 --permission-mode default --allowedTools Bash
start msg-two eve msg-b 4000
sessions="$(in_ msg-one hm-msg ls)"; echo "$sessions"
[ "$(grep -c uds: <<< "$sessions")" = 2 ] && [[ "$sessions" != *eve* ]] || fail "msg-one lists the wrong sessions"
bob="$(address /4000.sock)"
others="$(in_ msg-two hm-msg ls)"; echo "$others"
[ "$(grep -c uds: <<< "$others")" = 1 ] && [[ "$others" = *"$bob "* ]] || fail "eve does not have bob's address, so this tests nothing"

echo "== a session finds the other, and the answer comes back"
s msg-one say alice 'SHELL hm-msg ls'
s msg-one saw msg-a "(?s)^NAME .*msg-b .*$bob .*SendMessage"
s msg-one say alice "TELL $bob while idle REPLY the first answer"
s msg-one saw msg-b "$(message alice 'while idle')"
s msg-one saw msg-a "$(message bob 'the first answer')"
echo "== while it works"
s msg-one say bob 'SHELL sleep 8 # a job'
s msg-one saw msg-b '# a job'
s msg-one say alice "TELL $bob while busy"
s msg-one saw msg-b "$(message alice 'while busy')"

echo "== a session that skips permission questions asks its user first"
start msg-one careless msg-b 0 --permission-mode bypassPermissions
s msg-one say alice "TELL $(address careless) may I"
s msg-one saw msg-a 'was held by that session'
s msg-one never "$(message alice 'may I')"

echo "== an editor"
in_ msg-one python3 /tmp/acpx-model.py client 'SHELL sleep 25 # in the editor' -- harness --acp claude@msg-b > "$t/editor" 2>&1 & editor=$!
s msg-one saw msg-b '# in the editor' || { cat "$t/editor"; exit 1; }
known="$(address alice) $bob $(address careless)" new=
for a in $(address uds:); do [[ " $known " = *" $a "* ]] || new="$a"; done
[ -n "$new" ] || fail "the session of the editor is not listed"
s msg-one say alice "TELL $new to the editor"
s msg-one saw msg-b "$(message alice 'to the editor')"
wait "$editor" || { cat "$t/editor"; exit 1; }

echo "== a worker of acpx"
before="$(in_ msg-one bash -c 'ls /tmp/cc-socks*/*.sock' | wc -l)"
in_ msg-one acpx claude-msg-b sessions ensure --name w >/dev/null
said="$(in_ msg-one acpx --approve-all --format quiet claude-msg-b -s w 'SHELL hm-msg ls' 2>&1)" || true
[[ "$said" = *'not available to you'* ]] || fail "a worker got: $said"
[ "$(in_ msg-one bash -c 'ls /tmp/cc-socks*/*.sock' | wc -l)" -gt "$before" ] || fail "the worker has no inbox, so this tests nothing"
[ "$(address uds: | wc -l)" = 3 ] || fail "the worker is listed: $(in_ msg-one hm-msg ls)"
said="$(in_ msg-one acpx --approve-reads --format quiet claude-msg-b -s w "TELL $(address alice) please SHELL touch $t/msg-one/for-a-worker" 2>&1)" || true
s msg-one say alice 'SHELL echo after the worker'; s msg-one saw msg-a '^after the worker'
s msg-one never '<cross-session-message [^>]*>\nplease' || fail "a worker that may only read sent a message: $said"
in_ msg-one test ! -e for-a-worker || fail "a worker that may only read got a file made by another session"

echo "== nothing reached the other project"
s msg-two never 'while idle|while busy|may I|to the editor'
[ "$(in_ msg-one bash -ic 'complete -p hm-msg' 2>/dev/null)" = "complete -W 'ls' hm-msg" ] || fail "no Tab completion"
echo "hm-msg image test passed"
