#!/usr/bin/env bash
# Sourced by it.sh for its section "agents": messages between real Claude Code sessions of two accounts. The model
# is made up, so it needs no login. hm-msg finds the sessions, and Claude Code's own SendMessage tool sends.
# It fails when a new Claude Code no longer takes such an address, or keeps its inboxes somewhere else.
in_msg() { docker exec -u dev -w "$(facts "$1" '{{.Config.WorkingDir}}')" "hm-$1" "${@:2}"; }   # PROJECT COMMAND...
session() { in_msg "$1" python3 /tmp/hm-msg-session.py "${@:2}"; }
inbox() { in_msg msg-one hm-msg ls | grep "$1" | grep -o 'uds:[^ ]*'; }   # the addresses in the rows with this
inboxes() { in_msg msg-one bash -c 'ls /tmp/cc-socks*/*.sock' | wc -l; }
message() { echo "<cross-session-message from=\"uds:[^\"]+\" from-name=\"$1\"[^>]*>\n$2"; }   # what a model sees of one
start_session() {   # PROJECT NAME ACCOUNT PID [OPTION...]
  docker exec -d -u dev -e "HM_TEST_FOLDERS=$folders" -w "$(facts "$1" '{{.Config.WorkingDir}}')" "hm-$1" \
    bash -c 'python3 /tmp/hm-msg-session.py start "$@" > "/tmp/$1.error" 2>&1' start "${@:2}"
  session "$1" saw "$3" "I am $2" || { in_msg "$1" sh -c 'cat "/tmp/$1.error"; tail -c 3000 "/tmp/$1.screen"' _ "$2"; return 1; }
}
lists() {   # PROJECT NUMBER [ADDRESS]: hm-msg ls there has this many sessions, and this one
  local out; out="$(in_msg "$1" hm-msg ls)"; echo "$out"
  [ "$(grep -c uds: <<<"$out")" = "$2" ] && { [ -z "${3:-}" ] || grep -F "$3 " <<<"$out" >/dev/null; }
}

messages() {   # [isolated]
  local p f folders bob new known before editor said options=()
  echo "== messages between Claude Code sessions"
  for p in msg-one msg-two; do
    if [ "${1:-}" = isolated ]; then options=(--isolated); else options=("$t/$p"); fi
    check "hm init $p" hm init "${options[@]}" --yes --no-docker --name "$p"
    for f in acpx-model.py hm-msg-session.py; do docker cp -q "packaging/$f" "hm-$p:/tmp/"; done
    in_msg "$p" touch /tmp/hm-msg-model.log
    docker exec -d -u dev "hm-$p" python3 /tmp/acpx-model.py model 18766 /tmp/hm-msg-model.log
  done
  folders="$(facts msg-one '{{.Config.WorkingDir}}'):$(facts msg-two '{{.Config.WorkingDir}}')"

  # Both projects have a session with this process ID, so also with this address. Normal projects share the accounts too.
  check "a session" start_session msg-one alice msg-a 0 --permission-mode default --allowedTools Bash
  check "one of another account" start_session msg-one bob msg-b 4000 --permission-mode default --allowedTools Bash
  check "one in another project" start_session msg-two eve msg-b 4000 --permission-mode default
  bob="$(inbox /4000.sock)"
  check "hm-msg ls has the two of this project" lists msg-one 2 "$bob"
  # Not by its name: with shared accounts, eve's session wrote over the file that has the name of bob's.
  refuses "and not the third" "msg-b" bash -c "docker exec -u dev hm-msg-one hm-msg ls | tee /dev/stderr | grep eve"
  check "which has the same address over there" lists msg-two 1 "$bob"

  session msg-one say alice 'SHELL hm-msg ls'
  check "a session finds the other" session msg-one saw msg-a "(?s)^NAME .*msg-b .*$bob .*SendMessage"
  session msg-one say alice "TELL $bob while idle REPLY the first answer"
  check "its message arrives" session msg-one saw msg-b "$(message alice 'while idle')"
  check "and the answer comes back" session msg-one saw msg-a "$(message bob 'the first answer')"
  session msg-one say bob 'SHELL sleep 8 # a job'
  check "the other one works" session msg-one saw msg-b '# a job'
  session msg-one say alice "TELL $bob while busy"
  check "a message arrives also then" session msg-one saw msg-b "$(message alice 'while busy')"

  check "a session that skips permission questions" start_session msg-one careless msg-b 0 --permission-mode bypassPermissions
  session msg-one say alice "TELL $(inbox careless) may I"
  check "it asks its user first, and the sender hears that" session msg-one saw msg-a 'was held by that session'
  check "its model does not get the message" session msg-one never "$(message alice 'may I')"

  python3 packaging/acpx-model.py client --cwd "${folders%%:*}" 'SHELL sleep 25 # in the editor' -- hm acp msg-one claude@msg-b > "$t/editor" 2>&1 & editor=$!
  check "a session of an editor" session msg-one saw msg-b '# in the editor'
  known=" $(inbox alice) $bob $(inbox careless) " new=
  for f in $(inbox uds:); do [[ "$known" = *" $f "* ]] || new="$f"; done
  check "it is listed" test -n "$new"
  session msg-one say alice "TELL $new to the editor"
  check "it gets a message" session msg-one saw msg-b "$(message alice 'to the editor')"
  wait "$editor"; said=$?   # here, because a check runs in a process of its own
  check "and goes on" bash -c "cat '$t/editor'; exit $said"

  before="$(inboxes)"
  in_msg msg-one acpx claude-msg-b sessions ensure --name w >/dev/null
  refuses "a worker of acpx gets no list" "not available to you" bash -c "docker exec -u dev -w '${folders%%:*}' hm-msg-one acpx --approve-all --format quiet claude-msg-b -s w 'SHELL hm-msg ls' 2>&1; exit 1"
  check "it has an inbox" test "$(inboxes)" -gt "$before"
  check "but is not listed" lists msg-one 3
  said="$(in_msg msg-one acpx --approve-reads --format quiet claude-msg-b -s w "TELL $(inbox alice) please SHELL touch ${folders%%:*}/for-a-worker" 2>&1)"; echo "$said"
  session msg-one say alice 'SHELL echo after the worker'
  check "the session goes on" session msg-one saw msg-a '^after the worker'
  check "a worker that may only read cannot message it" session msg-one never '<cross-session-message [^>]*>\nplease'
  check "or have it make a file" in_msg msg-one test ! -e for-a-worker
  check "nothing reached the other project" session msg-two never 'while idle|while busy|may I|to the editor'
  same "Tab knows hm-msg" "complete -W 'ls' hm-msg" bash -c "hm run msg-one -- bash -ic 'complete -p hm-msg' 2>/dev/null"
}
