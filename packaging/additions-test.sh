#!/usr/bin/env bash
# What hm brings into running projects of an older hm, when something is in the way: no network, an addition that does
# not work, several hm commands at once, Ctrl-C, a killed hm. upgrade-test.sh runs it, and tests the usual way itself:
#   packaging/additions-test.sh FOLDER [BASE...]   FOLDER has the files of that older version, BASE is as in hm init
# Needs the installed hm, sudo and Docker. It breaks the installed hm for a moment: use a throwaway machine.
set -euo pipefail
cd "$(dirname "$0")/.."
old="$1"; shift
share=/usr/share/harness-manager cache="$HOME/.cache/harness-manager" version="$(hm version)" from="$(cat "$old/VERSION")"
fail() { echo "FAILED: $1" >&2; for f in "$cache"/*.log; do echo "$f:"; tail -n 20 "$f"; done >&2; exit 1; }
make() {   # PROJECT: a running one of the older version, with an agent in it
  mkdir -p "$HOME/ws/$1"; "$old/hm" up "$HOME/ws/$1" --no-docker >/dev/null 2>&1
  docker exec -d "hm-$1" sh -c 'echo $$ > /tmp/agent; exec sleep infinity'
  until docker exec "hm-$1" test -s /tmp/agent; do sleep 0.1; done
}
state() { docker inspect -f '{{.Id}} {{.State.StartedAt}}' "hm-$1"; docker exec "hm-$1" sh -c 'cut -d" " -f1,22 "/proc/$(cat /tmp/agent)/stat"'; }
files() {   # PROJECT: everything that hm can change in it
  docker exec -w / "hm-$1" sh -c 'find opt/hm etc/gitconfig etc/claude-code home/dev/.bashrc home/dev/.agents \
    \( -path opt/hm/additions -o -path opt/hm/node/lib/node_modules -o -path opt/hm/node/lib/acpx/\* \) -prune -o -printf "%p %y %m %l\n" 2>/dev/null | sort
    find opt/hm/bin opt/hm/libexec opt/hm/skills opt/hm/acpx-completion.bash etc/gitconfig home/dev/.bashrc -type f -size -100k 2>/dev/null | sort | xargs sha256sum'
}
record() { docker exec "hm-$1" cut -d' ' -f1,2 /opt/hm/additions/record 2>/dev/null | sed -n 1p; }
complete() {   # PROJECT WHEN: all of it is there, once, and nothing is left over
  local c="hm-$1" d
  [ "$(record "$1")" = "$version complete" ] || fail "$1 $2: the record says: $(record "$1")"
  [ "$(docker exec "$c" acpx --version)" = "$(sed -n 's/^ARG ACPX_VERSION=//p' Dockerfile)" ] || fail "$1 $2: acpx"
  docker exec -w / "$c" acpx config show | grep '"claude"' >/dev/null || fail "$1 $2: acpx knows no agents"
  for d in /etc/claude-code/.claude /home/dev/.agents; do docker exec "$c" grep -q '^name: hm-agents$' "$d/skills/hm-agents/SKILL.md" || fail "$1 $2: no skill in $d"; done
  [ "$(docker exec "$c" git config --system --get-all credential.helper)" = /opt/hm/libexec/git-login ] || fail "$1 $2: Git's helper"
  [ "$(docker exec "$c" grep -cxF '. /opt/hm/acpx-completion.bash' /home/dev/.bashrc)" = 1 ] || fail "$1 $2: the line in .bashrc"
  docker exec "$c" sh -c 'test -x /opt/hm/libexec/qwen-models && test -x /opt/hm/libexec/claude-worker && test -x /opt/hm/launch && hm-msg ls >/dev/null' || fail "$1 $2: a program is missing"
  docker exec "$c" cat /opt/hm/libexec/claude-worker | cmp - "$share/claude-worker" || fail "$1 $2: a worker still starts Claude the old way"
  docker exec "$c" sh -c '! ls -d /opt/hm/additions/new.* /opt/hm/additions/busy 2>/dev/null' || fail "$1 $2: something is left over"
}
same() { [ "$(state "$1")" = "$2" ] || fail "$1 was touched $3: $2, now $(state "$1")"; }

"$old/hm" build >/dev/null 2>&1   # from the cache: the name of the image is that of the older version again
rm -rf "$cache"
make one; was="$(state one)" before="$(files one)"
had_acpx=''; ! docker exec hm-one test -e /opt/hm/bin/acpx || had_acpx=1

echo "== without network, from $from"
offline() { sudo unshare -n -- sudo -u "$USER" env "HOME=$HOME" "$@"; }
only_hm() { grep -v '^sudo: unable to resolve host' || true; }   # sudo's own complaint
! offline curl -s -m 5 -o /dev/null https://registry.npmjs.org || fail "there is network, so this would not test it"
said="$(offline hm up "$HOME/ws/one" 2>&1 | only_hm)" || fail "hm up without network: $said"
if [ -n "$had_acpx" ]; then complete one "without network"
else
  [[ "$said" = *"one has what is new in hm $version now, without a restart. Only acpx and the instructions for the agents are missing, because acpx could not be downloaded. To try again: hm update"* ]] || fail "without network, hm up said: $said"
  [ "$(grep -c . <<<"$said")" -le 6 ] || fail "without network, hm up says too much: $said"
  [ "$(record one)" = "$version offline" ] || fail "the record says: $(record one)"
  docker exec hm-one sh -c '! test -e /opt/hm/bin/acpx && ! test -e /etc/claude-code && harness claude --version && test -x /opt/hm/libexec/qwen-models && hm-msg ls' || fail "the rest is not there"
  said="$(offline hm enter one -- echo in 2>&1 | only_hm)" && [ "$said" = in ] || fail "hm enter tries again at once: $said"
  said="$(HM_LATEST="$version" hm update 2>&1)"; [[ "$said" = *"one has what is new in hm $version now, without a restart."* ]] || fail "with network again: $said"
  complete one "with network again"
fi
same one "$was" "by hm up"
said="$(hm enter one -- echo in 2>&1)" && [ "$said" = in ] || fail "hm enter does it again: $said"

echo "== how long ten commands take: only docker, hm $from, and this hm, which looks if everything is there"
time (for _ in {1..10}; do docker exec -i hm-one true; done)
time (for _ in {1..10}; do "$old/hm" enter one -- true </dev/null; done)
time (for _ in {1..10}; do hm enter one -- true </dev/null; done)

echo "== with a damaged download"
if [ -z "$had_acpx" ]; then
  make damaged; for f in "$cache"/npm/*.tgz; do echo x >> "$f"; done
  bin="$(mktemp -d)"; printf '#!/bin/sh\n%s "$@" || exit; for f in *.tgz; do echo x >> "$f"; done\n' "$(command -v curl)" > "$bin/curl"; chmod +x "$bin/curl"
  said="$(PATH="$bin:$PATH" hm up "$HOME/ws/damaged" 2>&1)"; [[ "$said" = *"Only acpx and the instructions"* ]] || fail "a damaged download: $said"
  [ -z "$(docker exec hm-damaged sh -c 'ls /opt/hm/node/lib/acpx 2>/dev/null')" ] || fail "a damaged download reached the project"
  hm up "$HOME/ws/damaged" >/dev/null 2>&1; complete damaged "after a damaged download"; hm down damaged >/dev/null 2>&1
fi

echo "== an addition that does not work there"
make broken; was="$(state broken)"
sudo cp -a "$share" /tmp/share; restore() { sudo cp -a /tmp/share/. "$share/"; }
printf '#!/bin/sh\nexit 3\n' | sudo tee "$share/acpx" >/dev/null
said="$(hm enter broken -- echo in 2>&1)" || fail "hm enter fails because of an addition: $said"
[[ "$said" = *"did not work there, so hm put back what was there before: acpx, for agents that work together, and the instructions for the agents."*$'\n'in ]] || fail "a broken acpx: $said"
[ "$(record broken)" = "$version failed" ] || fail "the record says: $(record broken)"
docker exec hm-broken sh -c 'test -x /opt/hm/libexec/qwen-models && harness claude --version && hm-msg ls' || fail "the rest is gone too"
if [ -n "$had_acpx" ]; then docker exec hm-broken acpx --version || fail "the acpx that was there before is not back"
else docker exec hm-broken sh -c '! grep acpx-completion ~/.bashrc && ! test -e /opt/hm/bin/acpx && ! test -e /opt/hm/skills' || fail "it was not taken out"; fi
said="$(hm enter broken -- echo in 2>&1)" && [ "$said" = in ] || fail "hm enter tries again each time: $said"
restore; hm up "$HOME/ws/broken" >/dev/null 2>&1; complete broken "after the repair"; same broken "$was" "by an addition that did not work"
make nothing; was="$(state nothing)"
for f in acpx harness git-login qwen-models hm-msg; do printf '#!/bin/sh\nexit 3\n' | sudo tee "$share/$f" >/dev/null; done
hm enter nothing -- true 2>/dev/null || fail "hm enter fails when nothing works"
diff <(echo "$before") <(files nothing) || fail "the old state is not back"
restore; same nothing "$was" "when nothing worked"; hm down nothing >/dev/null 2>&1; hm down broken >/dev/null 2>&1

echo "== a full disk"
make full; was="$(state full)" agent="$(docker exec hm-full cat /tmp/agent)"
mounts() { sudo nsenter -t "$(docker inspect -f '{{.State.Pid}}' hm-full)" -m -p "$@"; }   # a small disk of its own, for one folder
fill() { docker exec -u 0 hm-full sh -c "head -c 1G /dev/zero > $1/fill" 2>/dev/null || true; }
mounts mount -t tmpfs -o size=16k,mode=1777 tmpfs /tmp; docker exec hm-full sh -c "echo $agent > /tmp/agent"; fill /tmp
printf '#!/bin/sh\nexit 3\n' | sudo tee "$share/harness" >/dev/null
said="$(hm enter full -- echo in 2>&1)" || fail "hm enter fails with a full disk: $said"
[[ "$said" = *"did not work there, so hm put back what was there before: "*"the program that starts the tools"* ]] || fail "a broken harness and a full disk: $said"
[ "$(record full)" = "$version failed" ] || fail "with a full disk, the record says: $(record full)"
restore; mounts umount -l /tmp
docker exec hm-full harness claude --version || fail "a program that does not work stayed, because the disk was full"
hm down full >/dev/null 2>&1; make full; was="$(state full)"
docker exec -u 0 hm-full mkdir -p /opt/hm/additions; mounts mount -t tmpfs -o size=500m tmpfs /opt/hm/additions
bin="$(mktemp -d)"   # a docker command that fills this disk right before the record is written
cat > "$bin/docker" <<S
#!/bin/bash
case " \$* " in *" bring keep "*) "$(command -v docker)" exec -u 0 hm-full sh -c 'head -c 1G /dev/zero > /opt/hm/additions/fill' 2>/dev/null ;; esac
exec "$(command -v docker)" "\$@"
S
chmod +x "$bin/docker"
said="$(PATH="$bin:$PATH" hm enter full -- echo in 2>&1)" || fail "hm enter fails when there is no room for the record: $said"
[[ "$said" = *"full stays as it was: "* ]] || fail "without room for the record: $said"
diff <(echo "$before") <(files full) || fail "hm says that it stays as it was, but it does not"
docker exec hm-full sh -c '! test -e /opt/hm/additions/record && ! test -e /opt/hm/additions/busy' || fail "without room for the record, something is left over"
mounts umount -l /opt/hm/additions
echo "== with room again, and a process limit that cannot be raised"
docker update --pids-limit 2048 hm-full >/dev/null
printf '#!/bin/sh\n[ "$1" != update ] || exit 1\nexec "%s" "$@"\n' "$(command -v docker)" > "$bin/docker"
said="$(PATH="$bin:$PATH" HM_LATEST="$version" hm update 2>&1)"
[ "$(grep -c 'process limit of full could not be raised' <<<"$said")" = 1 ] || fail "hm update does not say once that the limit stays: $said"
complete full "with room again"; same full "$was" "by a full disk"; hm down full >/dev/null 2>&1

echo "== a project that has almost no memory left"
export HM_MEM=700m; make tight; unset HM_MEM; docker exec hm-tight sh -c 'kill "$(cat /tmp/agent)"; rm /tmp/agent'
docker exec -d hm-tight python3 -c 'import os, time; x = b"x" * (655 << 20); open("/tmp/agent", "w").write(str(os.getpid())); time.sleep(1e6)'
until docker exec hm-tight test -s /tmp/agent; do sleep 0.1; done; was="$(state tight)"
docker exec hm-tight head /sys/fs/cgroup/memory.max /sys/fs/cgroup/memory.current
time hm enter tight -- true </dev/null || fail "hm enter fails when there is little memory"
killed="$(docker exec hm-tight sed -n 's/^oom_kill //p' /sys/fs/cgroup/memory.events)"; echo "programs that the kernel ended: $killed; the record: $(record tight)"
same tight "$was" "when memory ran out"; [ "$killed" -gt 0 ] || fail "memory did not run out, so this tests nothing"
docker exec hm-tight sh -c 'kill "$(cat /tmp/agent)"'; HM_LATEST="$version" hm update >/dev/null 2>&1   # as hm says
complete tight "with memory again"; hm down tight >/dev/null 2>&1

echo "== several at once"
make many; was="$(state many)"
init='{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":1,"clientCapabilities":{}}}'
(echo "$init"; sleep 25) | timeout 60 hm acp many claude > /tmp/acp 2>/tmp/acp.err & jobs=($!)
for _ in 1 2 3; do hm enter many -- true </dev/null & jobs+=($!); hm up "$HOME/ws/many" & jobs+=($!); done >/dev/null 2>&1
script -qec "hm run many claude --version" /dev/null </dev/null | grep 'Claude Code' >/dev/null & jobs+=($!)
for j in "${jobs[@]:1}"; do wait "$j" || fail "one of several hm commands failed"; done; wait "${jobs[0]}" || true
complete many "after several at once"; same many "$was" "by several at once"
[ "$(sed -n 1p /tmp/acp | jq -r .result.protocolVersion)" = 1 ] && [ "$(jq -c . < /tmp/acp | wc -l)" = "$(wc -l < /tmp/acp)" ] || fail "hm acp printed something else: $(head -c 600 /tmp/acp /tmp/acp.err)"
hm down many >/dev/null 2>&1

echo "== Ctrl-C at any moment"
cat > /tmp/ctrl-c.py <<'PY'
import os, pty, select, sys, time
pid, fd = pty.fork()
if pid == 0:
    os.execvp(sys.argv[2], sys.argv[2:])
begin, sent = time.time(), False
while True:
    if select.select([fd], [], [], 0.02)[0]:
        try:
            if not os.read(fd, 4096):
                break
        except OSError:
            break
    if not sent and time.time() - begin > float(sys.argv[1]):
        os.write(fd, b"\x03")
        sent = True
os.waitpid(pid, 0)
PY
after=''; counts=(0 0)
free() { flock -w 120 "$cache/$1.lock" true 2>/dev/null || true; }   # until the last step is done
for t in 9 0.1 0.2 0.3 0.4 0.5 0.6 0.8 1 1.3 1.6 2 2.5 3; do
  make cut; was="$(state cut)"
  python3 /tmp/ctrl-c.py "$t" hm enter cut -- true; free cut
  now="$(files cut)"; [ -n "$after" ] || { after="$now"; complete cut "without Ctrl-C"; }
  if [ "$now" = "$before" ] && [ -z "$(record cut)" ]; then counts[0]=$((counts[0] + 1))   # a newer image can have all of it already
  elif [ "$now" = "$after" ]; then complete cut "after Ctrl-C at $t s"; counts[1]=$((counts[1] + 1))
  else diff <(echo "$before") <(echo "$now") || true; fail "Ctrl-C after $t s left something half done"; fi
  hm enter cut -- true </dev/null 2>/dev/null; complete cut "after Ctrl-C at $t s and once more"; same cut "$was" "by Ctrl-C"
  hm down cut >/dev/null 2>&1
done
echo "as before: ${counts[0]} times, complete: ${counts[1]} times"
[ "${counts[0]}" -gt 0 ] && [ "${counts[1]}" -gt 1 ] || fail "these moments do not test both"

echo "== hm killed halfway"
steps=(put home check); [ "$after" != "$before" ] || steps=()   # then there is no half
for step in ${steps[@]+"${steps[@]}"}; do
  make killed; was="$(state killed)"
  bin="$(mktemp -d)"   # a docker command that kills what hm is doing right after this step
  cat > "$bin/docker" <<S
#!/bin/bash
case " \$* " in *" bring $step "*) "$(command -v docker)" "\$@"; kill -9 -\$(ps -o pgid= \$\$ | tr -d ' ') ;; esac
exec "$(command -v docker)" "\$@"
S
  chmod +x "$bin/docker"
  PATH="$bin:$PATH" hm enter killed -- true </dev/null >/dev/null 2>&1 || true; free killed
  docker exec hm-killed test -e /opt/hm/additions/busy || fail "this did not stop it after $step"
  docker exec hm-killed harness claude --version >/dev/null || fail "the tools do not start after a stop at $step"
  hm enter killed -- true </dev/null 2>/dev/null; complete killed "after a stop at $step"; same killed "$was" "by a stop at $step"
  hm down killed >/dev/null 2>&1
done

echo "== an SSH key of the project's own"
make key; make nokey
for p in key nokey; do docker exec "hm-$p" sh -c 'mkdir -p ~/.config/gh ~/.ssh; echo "github.com:" > ~/.config/gh/hosts.yml'; done
docker exec hm-key sh -c 'echo "-----BEGIN OPENSSH PRIVATE KEY-----" > ~/.ssh/id_ed25519'
for p in key nokey; do hm up "$HOME/ws/$p" >/dev/null 2>&1; done
docker exec hm-nokey git config --get-all url.https://github.com/.insteadOf >/dev/null || fail "SSH addresses are not sent over HTTPS"
! docker exec hm-key git config --get-all url.https://github.com/.insteadOf || fail "SSH addresses of a project with its own key were changed"
hm down key >/dev/null 2>&1; hm down nokey >/dev/null 2>&1

echo "== not for others"
docker run -d --name hm-foreign -w /tmp harness-manager:latest >/dev/null; f="$(files foreign)"
hm enter foreign -- true </dev/null
[ "$(files foreign)" = "$f" ] && [ -z "$(record foreign)" ] || fail "hm changed a container that is not one of its projects"
docker rm -f hm-foreign >/dev/null
docker tag harness-manager:latest older; printf 'FROM older\nLABEL harness-manager.version=999.0.0\n' | docker build -q -t harness-manager:latest - >/dev/null
make future; f="$(files future)"; hm enter future -- true </dev/null
[ "$(files future)" = "$f" ] && [ -z "$(record future)" ] || fail "hm changed a project that is newer than itself"
hm down future >/dev/null 2>&1; docker tag older harness-manager:latest

for base in "$@"; do
  echo "== the base image $base"
  "$old/hm" init "$HOME/ws/on-$base" --name "on-$base" --yes --no-docker --image "$base" --git-name T --git-email t@example.com >/dev/null 2>&1 || fail "$from cannot make a project with $base"
  id="$(docker inspect -f '{{.Id}} {{.State.StartedAt}}' "hm-on-$base")"
  hm enter "on-$base" -- true </dev/null; complete "on-$base" "with that base image"
  [ "$(docker inspect -f '{{.Id}} {{.State.StartedAt}}' "hm-on-$base")" = "$id" ] || fail "$base: another container"
  hm down "on-$base" >/dev/null 2>&1
done
hm down one >/dev/null 2>&1
echo "additions test passed, from $from"
