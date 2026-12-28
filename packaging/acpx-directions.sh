#!/usr/bin/env bash
# Runs inside a project's container, beside acpx-model.py. The real tools give each other work through acpx,
# with a made-up model instead of logins. It writes made-up accounts, so never run it where real ones are.
#   acpx-directions.sh nine        every tool gives work to every tool, each with its own key and address, and
#                                  what a worker may do with and without --approve-all
#   acpx-directions.sh sandbox     Antigravity gives work while its terminal sandbox is on
#   acpx-directions.sh models      new models for a Qwen worker
#   acpx-directions.sh busy        leaves workers behind: idle ones, and one with a running and a waiting job
#   acpx-directions.sh again WORD  goes on with those conversations, for after a restart
#   acpx-directions.sh serve       only makes the accounts and is their model, until it is stopped
# Antigravity is not pinned, so a problem with it is a warning.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)" port=18765 log="${TMPDIR:-/tmp}/acpx-model-$1${2:-}.log" bad=0
out="$(mktemp -d)"; trap 'rm -rf "$out"' EXIT
# With its usual settings from the internet, Claude's auto mode asks its model whether a command is safe. The
# made-up one cannot answer that, so Claude gets none and asks the editor.
for a in default work; do
  mkdir -p "$HOME"/.accounts/{claude,qwen,agy}/$a
  for f in "$HOME"/.accounts/{claude,qwen}/$a/settings.json; do
    [ ! -e "$f" ] || grep -q "127.0.0.1:$port" "$f" || { echo "$f is a real account" >&2; exit 1; }
  done
  cat > "$HOME/.accounts/claude/$a/settings.json" <<EOF
{"env": {"ANTHROPIC_BASE_URL": "http://127.0.0.1:$port/claude-$a", "ANTHROPIC_AUTH_TOKEN": "key-claude-$a",
  "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1", "DISABLE_TELEMETRY": "1"}}
EOF
  cat > "$HOME/.accounts/qwen/$a/settings.json" <<EOF
// Qwen Code accepts comments here.
{"env": {"OPENAI_API_KEY": "key-qwen-$a", "OPENAI_BASE_URL": "http://127.0.0.1:$port/qwen-$a/v1"}, "model": {"name": "made-up"},
 "security": {"auth": {"selectedType": "openai"}}, "privacy": {"usageStatisticsEnabled": false}, "\$version": 4}
EOF
done
# This one has a list of models, so each time it starts, also as a worker, it asks its server for new ones.
qwen_work() {
  cat > "$HOME/.accounts/qwen/work/settings.json" <<EOF
{"env": {"OPENAI_API_KEY": "key-qwen-work"}, "model": {"name": "made-up"}, "modelProviders": {"openai": [
  {"id": "made-up", "name": "made-up", "baseUrl": "http://127.0.0.1:$port/qwen-work/v1", "envKey": "OPENAI_API_KEY"}]},
 "security": {"auth": {"selectedType": "openai"}}, "privacy": {"usageStatisticsEnabled": false}, "\$version": 4}
EOF
}
qwen_work
# Antigravity takes its key and address only from the environment. So the coordinator gets them there, and the
# worker from an entry in acpx's settings, as a user can write it.
export GOOGLE_GEMINI_BASE_URL="http://127.0.0.1:$port/agy-default" GEMINI_API_KEY=key-agy-default
acpx config show >/dev/null
python3 - "$HOME/.acpx/config.json" "http://127.0.0.1:$port/agy-work" <<'EOF'
import json, sys
config = json.load(open(sys.argv[1]))
config["auth"] = {"gemini-api-key": "key-agy-work"}
config["agents"]["agy-work"]["env"] = {"GOOGLE_GEMINI_BASE_URL": sys.argv[2], "GEMINI_API_KEY": "key-agy-work"}
json.dump(config, open(sys.argv[1], "w"))
EOF
# The project's own app has keys too. Qwen Code reads this file and passes it on to what it starts.
printf '%s\n' ANTHROPIC_API_KEY=key-of-the-app "ANTHROPIC_BASE_URL=http://127.0.0.1:$port/app" > .env
[ -e .git ] || { git init -q . && git -c user.name=t -c user.email=t@example.com commit -q --allow-empty -m 'made-up commit'; }
export CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1 DISABLE_TELEMETRY=1
"$here/acpx-model.py" model "$port" "$log" >/dev/null 2>&1 & model=$!
trap 'kill $model; rm -rf "$out"' EXIT
for _ in {1..50}; do [ ! -e "$log" ] || break; sleep 0.1; done; sleep 0.5

problem() {   # TOOLS TEXT
  if [[ "$1" = *agy* ]]; then echo "::warning::$1: $2"; else echo "FAILED: $1: $2"; bad=1; fi
}
asked() { grep -qE "^\{\"path\": \"$1.*$2" "$log"; }   # PATH TEXT: the model got TEXT at that address
address() { echo "/$1-$2/"; }

direction() {   # COORDINATOR WORKER
  local c="$1" w="$2" auth=() text="hello from $1 to $2" history
  [ "$c" != agy ] || auth=(--auth gemini-api-key)
  timeout 120 "$here/acpx-model.py" client "${auth[@]}" \
    "SHELL acpx $w-work sessions ensure --name from-$c && acpx --approve-all --format quiet $w-work -s from-$c '$text'" \
    -- /opt/hm/launch --acp "$c" > "$out/$c-$w.said" 2>&1 || true
  history="$(acpx "$w-work" sessions history "from-$c" 2>&1 || true)"
  if [[ "$history" != *user*"$text"*assistant*"MODEL-SAYS ok"* ]]; then
    echo "NO $c -> $w: $history"; tail -c 1500 "$out/$c-$w.said"
  elif ! asked "$(address "$w" work)" "$text"; then echo "NO $c -> $w: the worker did not use its own address"
  elif ! asked "$(address "$c" default)" hm-agents; then echo "NO $c -> $w: $c does not tell its model about the hm-agents skill"
  else echo "ok $c -> $w ($SECONDS s)"; fi
}

worker() { timeout 100 acpx --format quiet "$@" 2>&1; }
may_not() {   # TOOL PROMPT [OPTION]: refused with exit code 5, and no file
  local rc=0 said; said="$(worker ${3:-} "$1-work" exec "$2 $PWD/made-$1")" || rc=$?
  if [ "$rc" = 5 ] && [ ! -e "made-$1" ]; then echo "ok $1 ${3:-without an option}: '$2' is refused"
  else echo "NO $1 ${3:-without an option}: '$2' gave $rc: $said"; rm -f "made-$1"; fi
}
permissions() {   # TOOL
  local w="$1" said todo=('SHELL touch')
  [ "$w" = agy ] || todo+=(WRITE)
  for t in "${todo[@]}"; do
    may_not "$w" "$t" --approve-reads
    said="$(worker --approve-all "$w-work" exec "$t $PWD/made-$w")" || true
    if [ -e "made-$w" ]; then echo "ok $w --approve-all: '$t' works"; else echo "NO $w --approve-all: '$t': $said"; fi
    rm -f "made-$w"
  done
  may_not "$w" 'SHELL touch'
  # A review. Antigravity may not even run git show, so it gets the text.
  if [ "$w" = agy ]; then said="$(git show --stat HEAD | worker --approve-reads agy-work exec -f -)" || true
  else said="$(worker --approve-reads "$w-work" exec 'SHELL git show --stat HEAD')" || true; fi
  if [[ "$said" = *MODEL-SAYS* ]] && [[ "$w" = agy || "$said" = *'made-up commit'* ]]; then echo "ok $w --approve-reads: a review"
  else echo "NO $w --approve-reads: a review: $said"; fi
}
new_models() {   # the worker's own key and address, also when the caller has others, and no extra output.
                 # What the tool itself prints is hidden here; tests/test_qwen_models.py looks at that.
  local said
  qwen_work
  said="$(OPENAI_API_KEY=key-of-caller OPENAI_BASE_URL="http://127.0.0.1:$port/app/v1" \
    timeout 100 acpx --format quiet qwen-work exec 'any new models' 2> "$out/errors")" || true
  if [ "$said" = 'MODEL-SAYS ok' ] && [ ! -s "$out/errors" ]; then echo "ok qwen: only the answer is printed"
  else problem qwen "it printed more than the answer: $said $(cat "$out/errors")"; fi
  for _ in {1..50}; do ! grep -q addedByHm "$HOME/.accounts/qwen/work/settings.json" || break; sleep 0.2; done
  if ! grep -q addedByHm "$HOME/.accounts/qwen/work/settings.json"; then problem qwen "the worker got no new models"
  elif grep -q '^{"path": "/qwen-work/v1/models", "key": "key-qwen-work"' "$log"; then echo "ok qwen: the worker got the new model of its own server"
  else problem qwen "nobody asked the worker's own server"; fi
  ! grep -q key-of-caller "$log" || problem qwen "the caller's key reached the worker"
}

case "$1" in
  nine)
    for c in claude qwen agy; do
      (for w in claude qwen agy; do direction "$c" "$w" > "$out/$c-$w"; done) &
      pids+=($!)
    done
    wait "${pids[@]}"
    for c in claude qwen agy; do for w in claude qwen agy; do
      cat "$out/$c-$w"; grep -q '^ok ' "$out/$c-$w" || problem "$c -> $w" "see above"
    done; done
    echo "== permissions"
    pids=()
    for w in claude qwen agy; do permissions "$w" > "$out/may-$w" 2>&1 & pids+=($!); done
    wait "${pids[@]}"
    for w in claude qwen agy; do cat "$out/may-$w"; ! grep -q '^NO ' "$out/may-$w" || problem "$w" "see above"; done ;;
  sandbox)
    folder="$HOME/.accounts/agy/default/.gemini/antigravity-cli"; mkdir -p "$folder"
    echo '{"enableTerminalSandbox": true}' > "$folder/settings.json"
    call() { timeout 120 "$here/acpx-model.py" client --auth gemini-api-key "$1 acpx --format quiet qwen-work exec hello" -- /opt/hm/launch --acp agy 2>&1 || true; }
    said="$(call SHELL)"
    case "$said" in
      *'inside a sandbox'*) echo "ok agy: acpx refuses in its terminal sandbox" ;;
      *'MODEL-SAYS ok'*) echo "ok agy: its terminal sandbox does not hold acpx back here" ;;
      *) problem agy "with its terminal sandbox: $said" ;;
    esac
    said="$(call OUTSIDE)"
    if [[ "$said" = *'MODEL-SAYS ok'* ]]; then echo "ok agy: acpx works outside the sandbox"; else problem agy "outside its terminal sandbox: $said"; fi
    rm "$folder/settings.json" ;;
  models) new_models ;;
  serve) wait "$model" ;;
  busy)
    for w in claude qwen agy; do
      acpx "$w-work" sessions ensure --name from-claude >/dev/null
      acpx --format quiet "$w-work" -s from-claude "hello from claude to $w" >/dev/null || problem "$w" "no first answer"
    done
    acpx qwen-work sessions ensure --name busy >/dev/null
    acpx --approve-all qwen-work -s busy --no-wait 'SHELL sleep 20' >/dev/null
    acpx --approve-all qwen-work -s busy --no-wait 'waiting' >/dev/null
    sleep 5; asked /qwen-work/ 'SHELL sleep 20' || problem qwen "the job did not start"
    for w in claude qwen agy; do acpx --format quiet "$w-work" -s from-claude "still there" >/dev/null || problem "$w" "no answer"; done
    n="$(ls "$HOME"/.acpx/queues/*.lock | wc -l)"; echo "$n workers are alive"
    [ "$n" -ge 3 ] || problem workers "too few to test a restart" ;;
  again)
    for w in claude qwen agy; do
      said="$(timeout 100 acpx --format quiet "$w-work" -s from-claude "$2 $w" 2>&1)" || true
      if [[ "$said" != *"MODEL-SAYS ok"* ]]; then problem "$w" "after the restart: $said"
      elif ! asked "$(address "$w" work)" "hello from claude to $w.*$2 $w"; then problem "$w" "it forgot the conversation"
      else echo "ok $w goes on"; fi
    done
    # Claude continues in the mode of its last prompt, and that must not be auto mode.
    said="$(worker --approve-reads claude-work -s from-claude "SHELL touch $PWD/made-claude")" && problem claude "it was not refused after the restart: $said"
    [ ! -e made-claude ] || problem claude "it made a file without --approve-all after the restart"
    said="$(timeout 100 acpx --approve-all --format quiet qwen-work -s busy "$2 busy" 2>&1)" || true
    if [[ "$said" = *MODEL-SAYS* ]]; then echo "ok the interrupted worker goes on"; else problem qwen "the interrupted session: $said"; fi ;;
esac
# Every request to an account's address carried that account's key.
grep -oE '^\{"path": "/(claude|qwen|agy)-[^"]*", "key": "?[^",]*' "$log" > "$out/keys" || true
if grep -vE '^\{"path": "/([a-z]+-[a-z]+)/.*"key": "key-\1$' "$out/keys"; then problem keys "a request carried the wrong key"; fi
if asked /app/ ''; then problem keys "a worker used the address of the project's app"; fi
[ "$bad" = 0 ] && echo "$1: passed"
