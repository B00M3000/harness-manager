#!/usr/bin/env bash
# Upgrades from a released version to the local build, with real containers:
#   packaging/upgrade-test.sh 0.1.0
# Nothing may be lost, and a running project must not be touched.
set -euo pipefail
cd "$(dirname "$0")/.."
from="$1" P="$HOME/ws/old" conf="$HOME/.config/harness-manager/old.env"
fail() { echo "FAILED: $1" >&2; exit 1; }
inside() { docker exec -w "$P" hm-old bash -c "$1"; }
limit() { docker exec "hm-$1" cat /sys/fs/cgroup/pids.max; }
agent() {   # PROJECT: a session that is open during the upgrade, like an agent in an editor
  docker exec -i "hm-$1" sh -c 'echo $$ > /tmp/agent; exec sleep infinity' </dev/null >/dev/null 2>&1 &
  for _ in {1..50}; do ! docker exec "hm-$1" test -s /tmp/agent || return 0; sleep 0.2; done; fail "no session in $1"
}
state() {   # PROJECT: other containers, another start, another process or other memory limits change this
  docker inspect -f '{{.Name}} {{.Id}} {{.State.StartedAt}}' "hm-$1" "hm-$1-docker"
  docker exec "hm-$1" sh -c 'p="$(cat /tmp/agent)"; echo "process $p, started at $(cut -d" " -f22 "/proc/$p/stat")"; cat /sys/fs/cgroup/memory.max /sys/fs/cgroup/memory.swap.max' 2>&1 || true
}
answer() { script -qec "$2" /dev/null <<<"$1"; }   # y|n COMMAND, in a terminal
set_to() { sed -i "s/^$1=.*/$1=$2/" "$conf"; }   # NAME VALUE, in the settings of old
threads() {   # 3000 at once in the project, which the old limit does not allow
  inside "python3 -c 'import threading as t; t.stack_size(65536); e = t.Event(); a = [t.Thread(target=e.wait, daemon=True) for _ in range(3000)]; [x.start() for x in a]; e.set()'" 2>/dev/null
}

# Built from its tag, because v0.1.0 was published without files. Needs the tags in the clone.
old="$(mktemp -d)"; git archive "v$from" | tar -x -C "$old"; (cd "$old" && packaging/build-deb.sh)
HM_DOWNLOAD_URL="file://$old/dist/latest" HM_SKIP_SETUP=1 bash install.sh
[ "$(hm version)" = "$from" ] || fail "$from is not installed"
mkdir -p "$P" "$(dirname "$conf")"; echo code > "$P/file"
printf '%s\n' "PROJECT_DIR=$P" HM_BASE_IMAGE=node:24-trixie HM_PACKAGES= HM_MEM=3g DOCKER_MEM=3g HM_DOCKER=1 HM_PORTS=3000 > "$conf"
cp "$conf" /tmp/before.env
hm build old; hm up old
inside 'mkdir -p ~/.accounts/claude/work && echo login > ~/.accounts/claude/work/stand-in && echo token > ~/.config/stand-in && docker volume create keep'
# A second project, with the default settings.
hm init "$HOME/ws/plain" --yes --git-name T --git-email t@example.com
# And one without saved settings, made without Docker.
mkdir -p "$HOME/ws/bare"; hm up "$HOME/ws/bare" --no-docker
bare() { docker inspect -f '{{.Id}} {{.State.StartedAt}}' hm-bare; }; bare_state="$(bare)"
# In that one, a real Claude Code session with a made-up model. It is at work during the whole upgrade: its command
# waits for a file. Afterwards a new session of another account sends it a message.
in_bare() { docker exec -w "$HOME/ws/bare" hm-bare "$@"; }
claude() { in_bare python3 /tmp/hm-msg-session.py "$@" || { in_bare sh -c 'tail -c 3000 /tmp/*.screen /tmp/*.error' >&2; fail "Claude Code: $*"; }; }
begin() {   # NAME ACCOUNT
  docker exec -d -w "$HOME/ws/bare" hm-bare sh -c "python3 /tmp/hm-msg-session.py start $1 $2 0 --permission-mode default --allowedTools Bash > /tmp/$1.error 2>&1"
  claude saw "$2" "I am $1"
}
sessions() { in_bare sh -c 'for s in /tmp/cc-socks*/*.sock; do cut -d" " -f1,2,22 "/proc/$(basename "$s" .sock)/stat"; done'; }
for f in acpx-model.py hm-msg-session.py; do docker cp -q "packaging/$f" hm-bare:/tmp/; done
in_bare touch /tmp/hm-msg-model.log; docker exec -d hm-bare python3 /tmp/acpx-model.py model 18766 /tmp/hm-msg-model.log
begin before msg-b
claude say before 'SHELL while ! test -e /tmp/upgraded; do sleep 1; done; cat /tmp/upgraded'
claude saw msg-b 'SHELL while'
claude_state="$(sessions)"; echo "$claude_state"; [ "$(grep -c . <<<"$claude_state")" = 1 ] || fail "not one Claude Code session"
agent old; agent plain; old_state="$(state old)" plain_state="$(state plain)"; echo "$old_state"; echo "$plain_state"
[[ "$old_state" = *"process "[0-9]*", started at "[0-9]* ]] || fail "the test does not see the session"
if grep -q raise_process_limit "$old/hm"; then docker update --pids-limit 2048 hm-old hm-plain hm-bare >/dev/null; fi   # as from an older one
[ "$(limit old) $(limit plain) $(limit bare)" = "2048 2048 2048" ] || fail "$from has another process limit"
if threads; then fail "3000 threads fit in the old limit, so this would not test the new one"; fi
# Before 0.2.6, "hm up" also took the home folder.
home="$(basename "$HOME")"; grep -q check_folder "$old/hm" && home=''
[ -z "$home" ] || { hm up "$HOME" --no-docker; docker exec "hm-$home" sh -c 'echo token > ~/.config/stand-in'; }
running="$(docker inspect -f '{{.Id}} {{.State.StartedAt}}' hm-old hm-old-docker)"
# A stopped project, and a terminal that is open during the upgrade.
mkdir -p "$HOME/ws/idle"; hm up "$HOME/ws/idle" --no-docker; docker stop hm-idle >/dev/null
idle="$(docker inspect -f '{{.Id}} {{.State.FinishedAt}}' hm-idle)"
mkfifo /tmp/keys; script -qfc "docker exec -it -w $HOME/ws/plain hm-plain bash" /tmp/screen < /tmp/keys >/dev/null & exec 7>/tmp/keys
screen() { for _ in {1..100}; do ! grep -q "$1" /tmp/screen || return 0; sleep 0.2; done; fail "the open terminal does not show $1: $(tail -c 500 /tmp/screen)"; }
echo 'mine=$$; echo "terminal-$((1 + 1))"' >&7; screen terminal-2

check() {   # WHEN
  cmp /tmp/before.env "$conf" || fail "settings changed $1"
  [ "$(cat "$P/file")" = code ] || fail "code is gone $1"
  [ "$(inside 'cat ~/.accounts/claude/work/stand-in')" = login ] || fail "the tool login is gone $1"
  [ "$(inside 'cat ~/.config/stand-in')" = token ] || fail "the Git login is gone $1"
  inside 'docker volume inspect keep >/dev/null' || fail "the project's Docker data is gone $1"
  [[ "$(hm accounts old)" = *claude@work* ]] || fail "the account is not listed $1"
  inside 'harness claude@work --version' || fail "Claude does not start $1"
}
new="$(cat VERSION)" latest="$PWD/dist/latest"
if [ "$new" = "$from" ]; then   # between releases, the local build still has the last number, so give it a newer one
  new=99.0.0 latest="$(mktemp -d)"; dpkg-deb -R dist/latest/harness-manager.deb "$latest/pkg"
  sed -i "s/^Version: .*/Version: $new/" "$latest/pkg/DEBIAN/control"; echo "$new" > "$latest/pkg/usr/share/harness-manager/VERSION"
  dpkg-deb --root-owner-group -b "$latest/pkg" "$latest/harness-manager.deb" >/dev/null
  (cd "$latest" && sha256sum harness-manager.deb > SHA256SUMS)
fi
if [ -e "$old/update.sh" ]; then HM_DOWNLOAD_URL="file://$latest" HM_LATEST="$new" hm update --yes 2>&1 | tee /tmp/update
else HM_DOWNLOAD_URL="file://$latest" bash install.sh; fi
[ "$(hm version)" = "$new" ] || fail "the local build is not installed"
[ "$(docker inspect -f '{{.Id}} {{.State.StartedAt}}' hm-old hm-old-docker)" = "$running" ] || fail "the upgrade touched a running project"
check "after the upgrade"
[ "$(state old) $(state plain)" = "$old_state $plain_state" ] || fail "the upgrade touched a session"
[ "$(docker inspect -f '{{.Id}} {{.State.FinishedAt}}' hm-idle)" = "$idle" ] || fail "the upgrade started a stopped project"

# What is new is in the running projects now, without a restart. With 0.1.0, which has no hm update, hm enter brings it.
brought() {   # PROJECT
  local c="hm-$1" d
  [[ "$(docker exec "$c" cat /opt/hm/additions/record)" = "$new complete "* ]] || fail "$1 did not get what is new: $(docker exec "$c" cat /opt/hm/additions/record; cat "$HOME/.cache/harness-manager/$1.log")"
  [ "$(docker exec "$c" acpx --version)" = "$(sed -n 's/^ARG ACPX_VERSION=//p' Dockerfile)" ] || fail "no acpx in $1"
  docker exec "$c" harness agy --version >/dev/null || fail "Antigravity does not start in $1"
  for d in /etc/claude-code/.claude /home/dev/.agents /home/dev/.accounts/agy/default/.agents; do
    docker exec "$c" grep -q '^name: hm-agents$' "$d/skills/hm-agents/SKILL.md" || fail "no skill in $d of $1"
  done
  [ "$(docker exec "$c" bash -ic 'complete -p acpx' 2>/dev/null)" = 'complete -o default -F _acpx acpx' ] || fail "no Tab completion for acpx in $1"
  [ "$(docker exec "$c" bash -ic 'complete -p hm-msg' 2>/dev/null)" = "complete -W 'ls' hm-msg" ] || fail "no Tab completion for hm-msg in $1"
  docker exec "$c" hm-msg ls || fail "no hm-msg in $1"
  docker exec "$c" cat /opt/hm/skills/hm-agents/SKILL.md | cmp - skills/hm-agents/SKILL.md || fail "old instructions for the agents in $1"
  # A login that was made long ago and is not accepted any more: Git deletes it, and then git-login says what to do.
  [[ "$(docker exec "$c" sh -c 'export HM_GIT_CONF=/tmp/conf GIT_TERMINAL_PROMPT=0; mkdir -p /tmp/conf/git
    git config --file /tmp/conf/git/config credential.https://git.invalid.helper "store --file=/tmp/conf/git/credentials"; echo url=https://git.invalid | git credential fill' 2>&1)" \
    = *"The login for https://git.invalid does not work any more"*"hm auth "* ]] || fail "$1 does not say that a Git login is gone"
  [ "$(limit "$1")" = 16384 ] || fail "the process limit of $1 is $(limit "$1")"
}
if [ "$from" = 0.1.0 ]; then for p in old plain bare; do hm enter "$p" -- true </dev/null; done
else
  for p in old plain bare; do
    [ "$(grep -c "^$p has what is new in hm $new now, without a restart\.$" /tmp/update)" = 1 ] || fail "hm update does not say that $p has what is new"
  done
  ! grep -qE 'idle|hm-(old|plain|bare)' /tmp/update || fail "hm update names a stopped project or a container"
fi
for p in old plain bare; do brought "$p"; done
diff <(echo "$old_state"; echo "$plain_state"; echo "$bare_state") <(state old; state plain; bare) || fail "what is new was not brought without touching a session"
echo 'echo "same-$([ "$mine" = "$$" ] && acpx --version)"' >&7; screen "same-$(sed -n 's/^ARG ACPX_VERSION=//p' Dockerfile)"
threads || fail "3000 threads do not fit in the new limit"
echo "== the Claude Code session from before the upgrade goes on, and answers a new one of another account"
[ "$(sessions)" = "$claude_state" ] || fail "the Claude Code session was $claude_state, now $(sessions)"
in_bare sh -c 'echo went-on-after-it > /tmp/upgraded'; claude saw msg-b went-on-after-it
begin after msg-a
claude saw msg-a 'hm-agents[^\n]*running Claude Code session'   # the new one knows of it
claude say after 'SHELL hm-msg ls'; claude saw msg-a '(?s)^NAME .*before .*msg-b .*uds:/.*SendMessage'
to="$(in_bare hm-msg ls | grep msg-b | grep -o 'uds:[^ ]*')"
claude say after "TELL $to are you there REPLY yes, still here"
claude saw msg-b '<cross-session-message from="uds:[^"]+" from-name="after"[^>]*>\nare you there'
claude saw msg-a '<cross-session-message from="uds:[^"]+" from-name="before"[^>]*>\nyes, still here'
grep -qxF "$claude_state" <<<"$(sessions)" || fail "the session from before the upgrade is not the same any more: $(sessions)"
echo "== the tools give each other work in the running project of $from, and Qwen gets new models"
for f in acpx-model.py acpx-directions.sh qwen-models-test.py; do docker cp -q "packaging/$f" hm-plain:/tmp/; done
docker exec -w "$HOME/ws/plain" hm-plain /tmp/acpx-directions.sh nine
docker exec hm-plain env QWEN=harness QWEN_MODELS=/opt/hm/libexec/qwen-models python3 -W ignore /tmp/qwen-models-test.py
diff <(echo "$plain_state") <(state plain) || fail "the tools touched the session"
echo "== a stopped project, and a new container from the old image"
said="$(hm up "$HOME/ws/idle" 2>&1)" || fail "hm up of the stopped project: $said"
[[ "$said" = *"idle has what is new in hm $new now"* ]] || fail "hm up of the stopped project said: $said"
brought idle; hm down idle; hm up "$HOME/ws/idle" --no-docker; brought idle
[ "$(docker inspect -f '{{index .Config.Labels "harness-manager.version"}}' hm-idle)" = "$from" ] || fail "that was not the old image"
hm down idle
echo exit >&7; exec 7>&-
if [ "$from" != 0.1.0 ]; then docker update --pids-limit 2048 hm-old hm-plain hm-bare >/dev/null; fi   # for the tests of hm up

# hm auth also works in a container that the new version did not build.
said="$(HM_GIT_TOKEN=stand-in hm auth old gitea http://127.0.0.1:9 2>&1)" && fail "hm auth logged in to nothing"
[[ "$said" = *"could not reach http://127.0.0.1:9"* ]] || fail "hm auth in the old container: $said"
# "hm up" without "hm build" leaves the containers and the sessions in them, and raises the limit.
# Not from 0.1.0: since 0.2.1 a port is open to this machine only, which needs a new container.
if [ "$from" != 0.1.0 ]; then
  bin="$(mktemp -d)"; printf '#!/bin/sh\n[ "$1" != update ] || exit 1\nexec "%s" "$@"\n' "$(command -v docker)" > "$bin/docker"; chmod +x "$bin/docker"
  said="$(PATH="$bin:$PATH" hm up old 2>&1)" || fail "hm up stops when the limit cannot be raised: $said"
  [[ "$said" = *"process limit of old could not be raised and stays at 2048"* ]] || fail "hm up without docker update said: $said"
  for p in old plain old; do hm up "$p"; [ "$(limit "$p")" = 16384 ] || fail "the process limit of $p is $(limit "$p")"; done
  threads || fail "3000 threads do not fit in the new limit"
  docker update --pids-limit 20000 hm-plain >/dev/null; hm up plain; [ "$(limit plain)" = 20000 ] || fail "a higher limit became $(limit plain)"
  docker update --pids-limit -1 hm-plain >/dev/null; hm up plain; [ "$(limit plain)" = max ] || fail "no limit became $(limit plain)"
  diff <(echo "$old_state"; echo "$plain_state") <(state old; state plain) || fail "hm up without hm build touched a running project"
  said="$(hm up "$HOME/ws/bare" 2>&1)" || fail "hm up of a project without settings: $said"
  [ "$(bare) $(limit bare)" = "$bare_state 16384" ] || fail "hm up without --no-docker made that project again: $(bare), limit $(limit bare)"
  [[ "$said" = *"Raised the process limit of bare from 2048 to 16384, without a restart."* ]] || fail "hm up did not say that it raised the limit: $said"
  echo "== more memory without a restart, as the cheat sheet says. hm up does not take that for another setting"
  docker update --memory 4g --memory-swap 4g hm-old hm-old-docker >/dev/null
  caps() { for c in hm-old hm-old-docker; do docker exec "$c" cat /sys/fs/cgroup/memory.max; done | tr '\n' ' '; }
  [ "$(caps)" = "4294967296 4294967296 " ] || fail "docker update did not raise the memory: $(caps)"
  now="$(state old)"; diff <(grep -v '^3221225472$' <<<"$old_state") <(grep -v '^4294967296$' <<<"$now") || fail "docker update touched the project"
  same_old() { diff <(echo "$now") <(state old) || fail "$1"; }
  said="$(answer n "hm up old")" || fail "hm up after docker update: $said"
  [[ "$said" != *"Restart"* ]] || fail "hm up asks although nothing would be made again: $said"
  same_old "hm up after docker update touched the project"

  echo "== other settings: hm up asks before it restarts anything that is running, and a no changes nothing"
  settings="its settings are not the ones that it was started with"
  set_to HM_MEM 5g; docker exec -u 0 hm-old rm /opt/hm/additions/record   # as if there was something new for it
  said="$(answer n "hm up old")" || fail "a no: $said"
  [[ "$said" = *"$settings"*"hm restarts old: agents running in it end"*"Restart old now? [y/N]"*"old goes on as it is."* ]] || fail "other memory, and hm up said: $said"
  same_old "a no did not keep the agent"
  [[ "$(docker exec hm-old cat /opt/hm/additions/record)" = "$new complete "* ]] || fail "after a no, the project did not get what is new"
  set_to HM_MEM 3g; set_to HM_PORTS "3000 3001"; said="$(answer '' "hm up old")" && [[ "$said" = *"Restart old now?"*"goes on"* ]] || fail "another port, and only Enter: $said"
  set_to HM_PORTS 3000; set_to HM_DOCKER 0; said="$(answer n "hm up old")" && [[ "$said" = *"agents and containers running in it end"*"goes on"* ]] || fail "without private Docker: $said"
  set_to HM_DOCKER 1; set_to HM_PORTS 3000x; said="$(hm up old 2>&1)" && fail "hm up takes a wrong port"
  [[ "$said" = *"Docker does not accept the settings of old; see above. Nothing was changed." ]] || fail "a wrong port, and hm up said: $said"
  set_to HM_PORTS 3000; set_to DOCKER_MEM 5g; said="$(answer n "hm up old")" || fail "only the private Docker: $said"
  [[ "$said" = *"$settings"*"hm restarts the private Docker of old: "*"agents go on"*"Restart the private Docker of old now? [y/N]"*"old goes on as it is."* ]] || fail "other memory for Docker, and hm up said: $said"
  same_old "a no did not keep the private Docker"
  # Without its network, Compose alone would make the agent again too. hm said that agents go on.
  docker network disconnect hm-old_default hm-old
  inner="$(docker inspect -f '{{.Id}}' hm-old-docker)"; said="$(answer y "hm up old")" || fail "a yes for the private Docker: $said"
  [ "$(docker inspect -f '{{.Id}}' hm-old-docker)" != "$inner" ] || fail "the private Docker did not get its new memory"
  diff <(grep -v hm-old-docker <<<"$now") <(state old | grep -v hm-old-docker) || fail "a yes for the private Docker ended the agent"
  docker network connect --alias agent hm-old_default hm-old
  inside 'for i in $(seq 30); do docker volume inspect keep >/dev/null && exit; sleep 1; done; exit 1' || fail "the project does not reach its new Docker, or its data is gone"
  now="$(state old)"; said="$(answer n "hm up old")" && [[ "$said" != *"Restart"* ]] || fail "it asks once more: $said"; same_old "hm up once more touched the project"
  said="$(answer n "HM_MEM=5g hm up $HOME/ws/bare")" || fail "a project without settings: $said"
  [[ "$said" = *"bare is running, and $settings"*"bare goes on as it is."* ]] && [ "$(bare)" = "$bare_state" ] || fail "a project without settings, $(bare): $said"
  # Compose also stops what is running if a network has another hash, which another Compose can have counted.
  net="$(docker inspect -f '{{range $n, $_ := .NetworkSettings.Networks}}{{$n}}{{end}}' hm-bare)"
  docker network disconnect "$net" hm-bare; docker network rm "$net" >/dev/null
  docker network create --label com.docker.compose.project=hm-bare --label com.docker.compose.network=default --label com.docker.compose.config-hash=another "$net" >/dev/null
  docker network connect "$net" hm-bare; hm up "$HOME/ws/bare"
  [ "$(bare)" = "$bare_state" ] || fail "hm up restarted a project because of its network, and did not ask"
  docker network disconnect hm-plain_default hm-plain; now="$(docker inspect -f '{{.Id}} {{.State.StartedAt}}' hm-plain)"; hm up plain   # Compose has reasons of its own too
  [ "$(docker inspect -f '{{.Id}} {{.State.StartedAt}}' hm-plain)" = "$now" ] || fail "hm up restarted a project and did not ask"
  docker network connect hm-plain_default hm-plain
  docker stop hm-old >/dev/null; set_to DOCKER_MEM 3g; said="$(answer n "hm up old")" && fail "a no started the project: $said"
  [[ "$said" = *"Restart the private Docker of old now?"*"old was not started."* ]] || fail "only the private Docker is running, and hm up said: $said"
  said="$(hm up old 2>&1)" && [[ "$said" = *"hm restarts the private Docker of old: "*"hm cannot ask you here"* ]] || fail "without a terminal: $said"
  agent old; set_to HM_MEM 4g; was="$(docker inspect -f '{{.Id}}' hm-old)"; said="$(hm up old 2>&1)" || fail "other memory without a terminal: $said"
  [[ "$said" = *"$settings"*"hm restarts old: "*"hm cannot ask you here (no terminal, or --yes), so it does it now."* ]] || fail "without a terminal, hm up does not say that it restarts: $said"
  [ "$(docker inspect -f '{{.Id}}' hm-old)" != "$was" ] && [ "$(docker exec hm-old cat /sys/fs/cgroup/memory.max)" = 4294967296 ] || fail "without a terminal, the new memory is not used"
  cp /tmp/before.env "$conf"; hm up old

  # hm init of another project builds the image that the running ones share. In a terminal, hm up then asks first.
  docker update --pids-limit 2048 hm-plain >/dev/null
  hm init "$HOME/ws/other" --yes --no-docker; hm down other
  said="$(answer n "hm up plain")" || fail "hm up after hm init of another project: $said"
  [[ "$said" = *"its image was built again"*"agents running in it end"*"plain goes on as it is."* ]] || fail "hm up did not ask before it makes the container again: $said"
  diff <(echo "$plain_state") <(state plain) || fail "hm up after hm init of another project touched a running one"
  [ "$(limit plain)" = 16384 ] || fail "the limit was not raised: $(limit plain)"
  said="$(answer y "hm up plain")" || fail "hm up with the new image: $said"
  [ "$(docker inspect -f '{{.Id}}' hm-plain)" != "$(awk '$1=="/hm-plain" {print $2}' <<<"$plain_state")" ] || fail "a yes did not take the new image"
  docker update --pids-limit 2048 hm-plain >/dev/null; docker stop hm-plain >/dev/null; hm up plain
  [ "$(limit plain)" = 16384 ] || fail "a stopped project starts with the limit $(limit plain)"
else   # the new hm starts this one with other settings
  said="$(answer n "hm up old")" || fail "hm up of a project from $from: $said"
  [[ "$said" = *"old is running, and its settings are not the ones"*"old goes on as it is."* ]] || fail "a project from $from, and hm up said: $said"
  diff <(echo "$old_state") <(state old) || fail "hm up of a project from $from touched it"
fi
hm down bare
day="$(date +%F)" was="$(docker inspect -f '{{.Id}}' hm-old)"; hm build old; hm up old
[ "$(docker inspect -f '{{.Id}}' hm-old)" != "$was" ] || fail "hm up did not use the new image"
check "after hm build and hm up"
# Nothing is new then, also not after one more build. With the image store of a new Docker 29, the image has another ID after each build,
# and Compose since 5.4 does not compare that ID. "hm build" gets newer tools on another day, so this does not go past midnight.
now="$(docker inspect -f '{{.Id}} {{.State.StartedAt}}' hm-old hm-old-docker)"
for when in "once more" "after a build that changed nothing"; do
  if [ "$when" != "once more" ]; then hm build old; [ "$(date +%F)" = "$day" ] || break; fi
  said="$(answer n "hm up old")" && [[ "$said" != *"Restart"* ]] || fail "hm up $when asks for a restart: $said"
  [ "$(docker inspect -f '{{.Id}} {{.State.StartedAt}}' hm-old hm-old-docker)" = "$now" ] || fail "hm up $when restarted the project: $said"
done
[ "$(limit old)" = 16384 ] || fail "the process limit of a new container is $(limit old)"
[[ "$(inside 'acpx config show')" = *'"claude-work"'* ]] || fail "acpx does not know the account that was already there"
inside 'test -x /opt/hm/libexec/qwen-models' || fail "Qwen would not get new models"
if [ -n "$home" ]; then
  [ "$(hm enter "$home" -- cat "$P/file" </dev/null)" = code ] || fail "the project in the home folder stopped working"
  said="$(hm up "$HOME" 2>&1)" && fail "hm up still takes the home folder"
  [[ "$said" = "Pick a project folder, not $HOME: "*"hm down $home"*"hm init '$HOME/ws/$home' --name $home"* ]] || fail "no way out of the home folder: $said"
  hm down "$home"; hm init "$HOME/ws/$home" --name "$home" --yes --no-docker
  [ "$(docker exec "hm-$home" sh -c 'pwd; cat ~/.config/stand-in')" = "$HOME/ws/$home"$'\n'token ] || fail "the project from the home folder lost its Git login"
  hm down "$home"
fi
hm down old; hm up old
check "after hm down and hm up"
hm down old; hm down plain
if [ "$from" != 0.1.0 ]; then
  bases=(); [ "$from" != 0.2.2 ] || bases=(python ubuntu)
  packaging/additions-test.sh "$old" ${bases[@]+"${bases[@]}"}
fi
echo "upgrade test passed: $from to $(hm version)"
