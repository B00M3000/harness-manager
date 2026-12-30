#!/usr/bin/env bash
# Sourced by it.sh for "it.sh side [current] [newest|0.2.X] [ufw|boot]", so it uses its functions. THE FIRST RULE of hm 0.3:
# the projects of hm 0.2 on a machine do not notice it. Here a real one works, with an open
# connection and an open editor session, while hm 0.3 is installed, used and removed beside it.
old_tag=0.2.2 old_commit= asked=100
docker_version=29.10.2   # what "current" installs before anything else
OLD="$HOME/ws/old" NEW="$HOME/ws/new"
hd() { docker -H unix:///run/hm-docker.sock "$@"; }
py() { python3 "$repo/packaging/side-by-side.py" "$@"; }
in_lan() { sudo ip netns exec lan "$@"; }      # another machine in the network
phase() { echo "$(date +%s.%N) $1" >> "$t/w/phases"; echo "=== $1"; }
fails() { local text="$1"; shift; refuses "$text" "." "$@"; }
limit() { docker exec "hm-$1" cat /sys/fs/cgroup/pids.max; }   # processes and threads of an old project
threads() {   # 3000 at once, which the limit from before 0.2.6 does not allow. Not in "old": its probes would fail too
  docker exec "hm-$1" python3 -c 'import threading as t; t.stack_size(65536); e = t.Event(); a = [t.Thread(target=e.wait, daemon=True) for _ in range(3000)]; [x.start() for x in a]; e.set(); print("fit")'
}

scripts_of="$(sed -n 's/^v02=v\([^=]*\).*/\1/p' "$repo/packaging/build-deb.sh")"   # the 0.2 that the package has
files_in() {   # PROJECT...: all that 0.2 has in an old one, with times and links
  local p; for p in "$@"; do docker exec -w / "hm-$p" sh -c 'find opt/hm etc/gitconfig etc/claude-code home/dev/.bashrc home/dev/.agents -printf "$0 %p %y %m %s %T@ %l\n" 2>/dev/null | sort' "$p"; done
}
has_new() {   # PROJECT: what the scripts of the package bring into a running project. One that they made has it from its image
  local c="hm-$1" d
  if [ "$(docker inspect -f '{{index .Config.Labels "harness-manager.version"}}' "$c")" != "$scripts_of" ]; then
    d="$(docker exec "$c" cat /opt/hm/additions/record)"; echo "$d"
    [[ "$d" = "$scripts_of complete "* ]] || { cat "$HOME/.cache/harness-manager/$1.log"; return 1; }
  fi
  docker exec "$c" bash -ec 'for d in /etc/claude-code/.claude ~/.agents; do grep "^name: hm-agents$" $d/skills/hm-agents/SKILL.md; done; hm-msg ls; acpx --version'
}
choose() {   # the words after "side" or "move". Leaves ufw or boot in $variant
  local word; variant=
  for word in "$@"; do
    case "$word" in
      current) curl -fsSL https://get.docker.com | sudo VERSION=$docker_version sh > "$t/log" 2>&1 || tail -n 5 "$t/log"
        retry 60 docker version; same "Docker $docker_version" $docker_version docker version -f '{{.Server.Version}}' ;;
      newest)   # the 0.2 whose scripts the package has. Before its release that line names a commit too
        old_tag="$(sed -n 's/^v02=v//p' "$repo/packaging/build-deb.sh")"
        case "$old_tag" in *=*) old_commit="${old_tag#*=}" old_tag="${old_tag%%=*}" ;; esac ;;
      0.2.*) old_tag="$word" ;;
      *) variant="$word" ;;
    esac
  done
  note docker "$(docker version -f '{{.Server.Version}}'), kernel $(uname -r), and hm $old_tag is what it starts with"
}
old_package() {   # the released .deb, or one built from the commit when it is not released yet
  local base="https://github.com/B00M3000/harness-manager/releases/download/v$old_tag" d="$t/old"
  if [ $pkg = rpm ]; then cp "$repo/dist/test/v02/"* "$d/" || return   # "newest", made by install-test.sh
  elif [ -z "$old_commit" ]; then curl -fsSL --retry 5 -o "$d/harness-manager.deb" "$base/harness-manager.deb" -o "$d/SHA256SUMS" "$base/SHA256SUMS" || return
  else command -v rpmbuild >/dev/null || sudo apt-get install -y -qq rpm >/dev/null   # it makes an .rpm too
    mkdir "$d/src"; git archive "$old_commit" | tar -x -C "$d/src" && echo "$old_tag" > "$d/src/VERSION" && "$d/src/packaging/build-deb.sh" && cp "$d/src/dist/latest/"* "$d/" || return; fi
  (cd "$d" && sed 's/^# //' SHA256SUMS | grep "  harness-manager.$pkg$" | sha256sum --check)
}
guide() {   # WORDS SED: runs the commands in docs/migrating.md that have these words in them, with other names
  local lines; lines="$(awk -v w="$1" '/^    /{b=b substr($0,5) "\n"; next} {if (b && index(b,w)) exit; b=""} END{if (index(b,w)) printf "%s", b}' "$repo/docs/migrating.md" | sed "${2:-}")"
  [ -n "$lines" ] || { echo "The guide has no commands with $1"; return 1; }
  echo "$lines"; bash -ec "$lines"
}

# --- the machine as it is today
old_side() {
  local n
  mkdir -p "$t/w" "$t/old" "$OLD"; chmod 777 "$OLD"   # the private Docker of 0.2 is always user 1000
  check "get hm $old_tag" old_package
  check "install it" add_package "$t/old/harness-manager.$pkg"; same "it is $old_tag" "$old_tag" hm version
  hm setup
  # What hm says to do for a port that is open to the network. Only in memory, so a reload that nobody asked for shows.
  if [ $pkg = rpm ]; then sudo firewall-cmd --add-port=8125/tcp; fi
  hm build > "$t/log" 2>&1 || tail -n 20 "$t/log"
  check "an old project" hm init "$OLD" --yes --name old --ports 0.0.0.0:8123:8123 --git-name T --git-email t@example.com
  check "one with a name that is a word in 0.3" hm init "$HOME/ws/tools" --yes --name tools --no-docker
  mkdir -p "$HOME/ws/bare"; check "one without a settings file" hm up "$HOME/ws/bare" --no-docker
  check "one that nobody gives a command until much later" hm init "$HOME/ws/late" --yes --name late --no-docker
  docker run -d --name other --restart unless-stopped -p 8124:80 nginx:alpine >/dev/null   # nothing to do with hm
  cp "$repo/packaging/side-by-side.py" "$OLD/w.py"
  for n in 1 2 3; do docker exec hm-old docker run -d --name nested --restart unless-stopped -v "$OLD:$OLD" busybox sh -c "while :; do t=\$(date +%s)
    r=fail; for i in 1 2; do wget -q -T 4 -O /dev/null http://deb.debian.org/ && r=ok && break; done; echo \$t old-nested-internet \$r >> $OLD/nested.probe; sleep 3; done" && break; done >/dev/null
  sudo ip netns add lan; sudo ip link add lan0 type veth peer name eth0 netns lan
  sudo ip addr add 10.98.7.1/24 dev lan0; sudo ip link set lan0 up
  in_lan ip addr add 10.98.7.2/24 dev eth0; in_lan ip link set eth0 up; in_lan ip route add default via 10.98.7.1
}
watch_old() {   # every way in which something reaches an old project, or it reaches something
  docker exec -d hm-old python3 "$OLD/w.py" serve 8123
  in_lan python3 "$repo/packaging/side-by-side.py" serve 9000 >/dev/null 2>&1 &
  retry 20 curl -fsS -m 2 127.0.0.1:8123; retry 20 docker exec hm-old curl -fsS -m 2 10.98.7.2:9000
  phase before
  docker exec -d hm-old python3 "$OLD/w.py" inside "$OLD/inside.probe"
  docker exec -d hm-old python3 "$OLD/w.py" hold "$OLD/hold.probe" open-from-old 10.98.7.2 9000
  py hold "$t/w/host-hold.probe" open-to-old 127.0.0.1 8123 >/dev/null 2>&1 &
  in_lan python3 "$repo/packaging/side-by-side.py" hold "$t/w/lan-hold.probe" open-from-lan 10.98.7.1 8123 >/dev/null 2>&1 &
  py probe "$t/w/host.probe" old-port=http://127.0.0.1:8123/ other-port=http://127.0.0.1:8124/ >/dev/null 2>&1 &
  in_lan python3 "$repo/packaging/side-by-side.py" probe "$t/w/lan.probe" old-from-lan=http://10.98.7.1:8123/ >/dev/null 2>&1 &
}
editor() {   # the open session of an editor with an agent in the old project
  mkfifo "$t/in"; hm acp old claude < "$t/in" > "$t/acp-open" 2> "$t/acp-open.err" & session=$!
  exec 9> "$t/in"; echo "$init_msg" >&9
  check "an editor is connected to the old project" retry 60 grep protocolVersion "$t/acp-open"
}
still_connected() {   # an unknown question gets an answer too, from the same process
  echo "{\"jsonrpc\":\"2.0\",\"id\":$asked,\"method\":\"hm/ping\"}" >&9
  retry 20 grep -E "\"id\": ?$asked\b" "$t/acp-open" && kill -0 "$session"
}
first_answer() { (echo "$init_msg"; sleep 12) | timeout 60 hm acp old claude; }
machine() {   # everything about the machine's own Docker that hm 0.3 may not change
  docker ps -aq | xargs docker inspect -f '{{.Name}} {{.Id}} {{.State.StartedAt}} {{.State.Running}} {{.RestartCount}}' | sort
  docker volume ls -q | sort; docker network ls --format '{{.ID}} {{.Name}}' | sort; docker image ls -q | sort -u
  systemctl show docker -p MainPID -p ActiveEnterTimestamp; ip -br addr show docker0 | xargs
  sudo sh -c 'ls -l --time-style=full-iso /etc/docker; cat /etc/docker/*.json' 2>&1
  (cd "$HOME/.config/harness-manager" && sha256sum ./*.env)
}
rules() {   # the firewall without counters. With "other": without hm's lines
  { sudo iptables-save; sudo ip6tables-save; } | grep -v '^#' | sed -E 's/\[[0-9]+:[0-9]+\]//' | if [ "${1:-}" = other ]; then grep -vE 'HM-FORWARD|hmbr'; else cat; fi
  if command -v firewall-cmd >/dev/null; then firewalld_rules | if [ "${1:-}" = other ]; then awk '/^[^ \t]/ { hms = /^hm-projects/ } !hms' | grep -vE '^\s*rule .*address="10\.[0-9]+\.0\.0/16"' | sed 's/ (.*)$//' | tr ' ' '\n' | grep -vxE 'hmbr[+]|hmb[+]|'; else cat; fi; fi
}
firewalld_rules() {   # every zone, policy and direct rule in memory, the same as saved, and its files. trusted.xml only appears
  # when somebody saves what is in memory, and is in the lists anyway
  local when what
  for when in "" --permanent; do
    sudo firewall-cmd $when --list-all-zones; sudo firewall-cmd $when --list-all-policies
    for what in chains rules passthroughs; do sudo firewall-cmd $when --direct --get-all-$what; done
  done
  sudo find /etc/firewalld -type f ! -name "hm-projects.xml*" ! -name "trusted.xml*" -exec sha256sum {} + | sort -k 2
}
untouched() {   # after every step
  check "$1: the machine's Docker is exactly as before" diff "$t/machine" <(machine)
  check "$1: so are all firewall rules but hm's" diff "$t/rules" <(rules other)
  asked=$((asked + 1)); check "$1: the editor is still connected" still_connected
}
old_works() {   # through the new hm
  check "$1: hm run old with a command" hm run old -- docker version
  same "$1: by its folder" "$OLD" bash -c "cd '$OLD' && hm run -- pwd"
  check "$1: hm enter with a command, as in 0.2" hm enter old -- true
  same "$1: hm enter with a folder, as in 0.2" "$OLD" bash -c "cd '$OLD' && hm enter . -- pwd && hm enter '$OLD' -- true"
  check "$1: hm run old" bash -c "script -qec 'hm run old claude --version' /dev/null </dev/null | grep '[0-9]'"   # 0.2 needs a terminal
  check "$1: hm config, hm accounts" bash -c "hm config old | grep PROJECT_DIR && hm accounts old | grep claude"
  check "$1: hm up leaves a running project alone" hm up old
  check "$1: the project got what is new in $scripts_of, in the same container" has_new old
  check "$1: hm up without a settings file" hm up bare   # it was made with --no-docker, and hm finds that out
  check "$1: that one got it too" has_new bare
  same "$1: after hm up, 16384 processes in the same container" "16384 16384" bash -c "$(declare -f limit); echo \"\$(limit old) \$(limit bare)\""
  same "$1: a project called tools" up hm run tools -- echo up
  hm ls > "$t/ls" 2>&1; cat "$t/ls"
  check "$1: hm ls has them all" bash -c "sed -n '/^Old setup (0.2)/,\$p' '$t/ls' | grep -c -E '^(old|tools|bare) +running' | grep -x 3"
  check "$1: and since when, and how its Docker is" grep -E '^old +running \([^)]+\) +ready' "$t/ls"
}

# --- hm 0.3
new_package() {   # with a high number, so this also works before the number is raised
  if [ $pkg = rpm ]; then cp -r "$repo/dist/test/new" "$t/new"; return; fi
  mkdir -p "$t/new"; dpkg-deb -R "$repo"/dist/harness-manager_*.deb "$t/unpacked"
  sed -i 's/^Version: .*/Version: 99.0.0/' "$t/unpacked/DEBIAN/control"; (cd "$t/unpacked/usr/share/harness-manager" && "$repo/packaging/made-up.sh" 99.0.0 RESTART) || return
  dpkg-deb --root-owner-group -b "$t/unpacked" "$t/new/harness-manager.deb" >/dev/null
  (cd "$t/new" && sha256sum harness-manager.deb > SHA256SUMS); printf '## 99.0.0 - 2030-01-01\n\nnew\n' > "$t/new/CHANGELOG.md"
}
new_update() { HM_DOWNLOAD_URL="file://$t/new" HM_LATEST=99.0.0 hm update --yes; }
address() { hd inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' "hm-$1"; }
new_works() {
  check "$1: internet and names" hm run new -- curl -fsS -m 10 --retry 2 -o /dev/null https://deb.debian.org/
  same "$1: port of the new project" new web 127.0.0.1:8200/new.txt
  check "$1: Docker in the new project" retry 90 hm run new -- docker version
  check "$1: internet in a container in it" hm run new -- docker run --rm busybox wget -q -T 10 -O /dev/null http://deb.debian.org/
}
apart() {
  local ip; ip="$(address new)"
  docker exec -d hm-old python3 "$OLD/w.py" serve 8399   # not a published port. A second one just ends
  sleep 1
  check "$1: the second new project has internet" hm run two -- curl -fsS -m 10 --retry 2 -o /dev/null https://deb.debian.org/
  fails "$1: new projects cannot reach each other" hm run two -- curl -fsS -m 3 "http://$ip:8300/"
  fails "$1: an old project cannot reach a new one" docker exec hm-old curl -fsS -m 3 "http://$ip:8300/"
  same "$1: something listens in the old project" old docker exec hm-old curl -fsS -m 3 127.0.0.1:8399
  fails "$1: a new project cannot reach it" hm run two -- curl -fsS -m 3 "http://$(docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}} {{end}}' hm-old | cut -d' ' -f1):8399/"
  fails "$1: another machine cannot reach a new one directly" sudo ip netns exec lan curl -fsS -m 3 "http://$ip:8300/"
  same "$1: although something listens there" new curl -fsS -m 3 "http://$ip:8300/new.txt"
}
agent() {   # something that has to go on
  hd exec -d -u dev hm-new sh -c 'while :; do date +%s > /tmp/tick; sleep 1; done'
  hd exec -d -u dev -w "$NEW" hm-new python3 -m http.server 8200 --bind 127.0.0.1
  hd exec -d -u dev -w "$NEW" hm-new python3 -m http.server 8300
}
agent_lives() {   # the file is empty for a moment each time that it is written
  check "$1: the new agent went on" bash -c 'for i in 1 2 3; do n="$(docker -H unix:///run/hm-docker.sock exec hm-new cat /tmp/tick)"; [ -z "$n" ] || break; sleep 0.5; done
    echo "last sign of it: ${n:-none}"; [ -n "$n" ] && [ $(($(date +%s) - n)) -lt 5 ]'
}
new_side() {
  local n=0 m=0 a b
  hm update tools > "$t/log" 2>&1 || { tail -n 30 "$t/log"; echo "::warning::not every shared tool could be installed, see above"; }
  mkdir -p "$NEW"; echo new > "$NEW/new.txt"
  # Two at the same time must not get the same network.
  hm init "$NEW" --yes --name new --ports 8200 --memory 3g > "$t/a" 2>&1 & a=$!
  hm init "$HOME/ws/two" --yes --name two --no-docker > "$t/b" 2>&1 & b=$!
  wait "$a" || n=$?; wait "$b" || m=$?
  check "two new projects at once" bash -c "tail -n 25 '$t/a' '$t/b'; [ $n$m = 00 ]"
  same "each has a bridge of its own" "hmbr0 hmbr1" bash -c "docker -H unix:///run/hm-docker.sock network inspect -f '{{index .Options \"com.docker.network.bridge.name\"}}' hm-new hm-two | sort | xargs"
  agent
}

leave_home() {   # until 0.2.6, hm up took the home folder. What hm says now has to keep the logins of that project, also with hm 0.3
  local n; n="$(basename "$HOME")"
  check "a project in the home folder, as $old_tag allowed" hm up "$HOME" --no-docker
  docker exec "hm-$n" sh -c 'echo token > ~/.config/stand-in'
  check "the new hm" add_package "$t/new/harness-manager.$pkg"; check "hm setup" hm setup --yes
  same "its project goes on" token hm run "$n" -- sh -c 'cat ~/.config/stand-in'
  refuses "hm up says how to move it" "hm init '$HOME/ws/$n' --name $n" hm up "$HOME"
  same "and leaves it running" true docker inspect -f '{{.State.Running}}' "hm-$n"
  check "first step" hm down "$n"
  refuses "hm init makes no empty project in its place" "v02/hm init FOLDER --name $n" hm init "$HOME/ws/$n" --name "$n" --yes
  check "but the scripts of 0.2 go on with it" /usr/share/harness-manager/v02/hm init "$HOME/ws/$n" --name "$n" --yes --no-docker
  same "with its logins, in the new folder" "$HOME/ws/$n token" hm run "$n" -- sh -c 'echo "$PWD $(cat ~/.config/stand-in)"'
}

side() {
  local variant n ip policy was=16384
  unset DOCKER_HOST
  choose "$@"
  if [ "$variant" = ufw ]; then sudo ufw allow 22/tcp; sudo ufw --force enable; fi
  old_side; new_package
  if older "$old_tag" 0.2.6; then was=2048; fi
  same "$old_tag gives a project $was processes" "$was $was $was $was" bash -c "$(declare -f limit); echo \"\$(limit old) \$(limit tools) \$(limit bare) \$(limit late)\""
  if [ $was = 2048 ]; then fails "3000 threads do not fit" threads tools; else same "3000 threads fit" fit threads tools; fi
  note machine "$(iptables -V), $(df -h --output=avail / | tail -n 1 | xargs) free, ufw $(sudo ufw status 2>/dev/null | head -n 1)"
  if [ "$variant" = boot ]; then side_boot; return; fi
  watch_old; editor
  first_answer > "$t/first" 2>/dev/null
  sleep 10; machine > "$t/machine"; rules other > "$t/rules"; rules > "$t/rules-all"
  files_in old tools bare late > "$t/files"; files_in late > "$t/files-late"
  untouched "at first"

  phase install
  check "hm update of $old_tag installs it" new_update
  same "the new hm" 99.0.0 hm version
  untouched "after the install"
  check "after the install: so is every file of hm in the old projects" diff "$t/files" <(files_in old tools bare late)
  same "after the install: also the process limit" "$was $was" bash -c "$(declare -f limit); echo \"\$(limit old) \$(limit bare)\""
  phase without-setup
  old_works "before hm setup"
  check "hm up of a third one" hm up tools; check "that brings it what is new" has_new tools; same "then 3000 threads fit" fit threads tools
  same "hm acp says the same as with $old_tag, and nothing else" "$(cat "$t/first")" first_answer
  refuses "a new project needs hm setup" "hm setup" hm init "$NEW" --yes
  refuses "hm setup asks" "nothing was changed" hm setup
  refuses "hm setup --check says what is missing" "not set up" hm setup --check
  untouched "before hm setup"

  phase setup
  check "the service files are good" systemd-analyze verify /usr/lib/systemd/system/hm-docker.service /usr/lib/systemd/system/hm-fw.service
  # A service that cannot start: everything is taken back.
  added() { cat /etc/subuid /etc/subgid; getent passwd hm-remap; sudo ls -d /etc/hm/* /var/lib/hm-docker /etc/systemd/system/multi-user.target.wants/hm-docker.service 2>/dev/null; ip -br link | grep hmbr; rules; }
  added > "$t/added"; sudo mkdir -p /run/systemd/system/hm-docker.service.d
  printf '[Service]\nExecStartPre=/bin/false\n' | sudo tee /run/systemd/system/hm-docker.service.d/broken.conf >/dev/null
  refuses "hm setup says that its service does not start" "is taken back" hm setup --yes
  sudo rm -r /run/systemd/system/hm-docker.service.d
  check "and it took everything back" diff "$t/added" <(added)
  untouched "after a failed hm setup"
  check "hm setup" hm setup --yes
  untouched "after hm setup"
  # Every other old project has got something new by now, because it was given a command.
  check "after hm setup: one without a command still has all of its files as before" diff "$t/files-late" <(files_in late)
  same "and its limit" $was limit late
  tried_again() { env HM_LATEST=99.0.0 hm update > "$t/again" 2>&1; cat "$t/again"; [ "$scripts_of" = "$old_tag" ] || grep "^late has what is new in hm $scripts_of now, without a restart" "$t/again"; }
  check "hm update without a newer hm brings it, as the scripts of 0.2 say" tried_again
  check "it is there" has_new late
  same "also the limit" 16384 limit late
  untouched "after hm update without a newer hm"
  check "hm setup --check" hm setup --check
  n="$(systemctl show hm-docker -p MainPID)"; rules > "$t/rules-new"
  check "hm setup again changes nothing" hm setup --yes
  same "and restarts nothing" "$n" systemctl show hm-docker -p MainPID
  check "hm-fw twice gives the same rules" bash -c "sudo /usr/share/harness-manager/hm-fw up; sudo /usr/share/harness-manager/hm-fw check"
  check "really" diff "$t/rules-new" <(rules)
  check "something puts them back" systemctl is-active hm-fw
  sudo systemctl stop hm-fw   # so that nothing does, for this
  sudo iptables -D DOCKER-USER -j HM-FORWARD
  refuses "hm setup --check says that nothing does" "nothing puts hm's firewall rules back.*run: hm setup" hm setup --check
  refuses "hm setup --check sees a missing rule" "nothing leads to the chain HM-FORWARD.*may reach each other.*run: hm setup" hm setup --check
  check "hm setup puts it back" bash -c "hm setup --yes 2>&1 | tee /dev/stderr | grep 'hm is ready'"
  check "all of them are as before" diff "$t/rules-new" <(rules)
  check "and something puts them back again" systemctl is-active hm-fw
  same "that restarts nothing either" "$n" systemctl show hm-docker -p MainPID

  phase init
  refuses "one folder is not on both sides" "old setup.*" hm init "$OLD" --yes --name again
  refuses "also not a folder in it" "old setup" hm init "$OLD/sub" --yes --name again
  refuses "or its name" "old setup" hm init "$HOME/ws/again" --yes --name old
  refuses "or its port" "belongs to old" hm init "$HOME/ws/again" --yes --name again --ports 8123
  refuses "hm stop on an old project says what to do" "hm down old" hm stop old --yes
  refuses "hm set says what a change of its settings ends" "what runs in it ends" hm set old memory=8g
  refuses "hm rm deletes nothing old" "deletes nothing" hm rm old --yes
  new_side
  untouched "after hm init"

  phase use
  new_works "in use"; apart "in use"; old_works "in use"
  # What the README says about services of this machine, and about what confines a project without Docker inside.
  python3 -m http.server 7009 -d "$NEW" >/dev/null 2>&1 & n=$!
  ip="$(hd inspect -f '{{range .NetworkSettings.Networks}}{{.Gateway}}{{end}}' hm-new)"
  same "a service of this machine" new curl -fsS --retry 5 --retry-all-errors -m 3 "http://$ip:7009/new.txt"
  if [ "$variant" = ufw ] || [ $pkg = rpm ]; then fails "the firewall hides it from the network" in_lan curl -fsS -m 3 http://10.98.7.1:7009/new.txt
  else same "without a firewall, the network reaches it" new in_lan curl -fsS -m 3 http://10.98.7.1:7009/new.txt; fi
  if [ "$variant" = ufw ] || [ $pkg = rpm ]; then fails "and from new projects" hm run new -- curl -fsS -m 3 "http://$ip:7009/new.txt"
  else same "new projects reach it" new hm run new -- curl -fsS -m 3 "http://$ip:7009/new.txt"; fi
  kill $n
  if [ $pkg = rpm ]; then n=; else n=docker-default; fi
  same "a project without Docker inside is confined by: ${n:-nothing more}" "$n" hd inspect -f '{{.AppArmorProfile}}{{.ProcessLabel}}' hm-two
  check "hm run new claude" bash -c "hm run --new new claude --version | grep '[0-9]'"
  check "ACP in the new project" acp new claude
  check "a DOCKER_HOST of yours does not matter" env DOCKER_HOST=tcp://127.0.0.1:1 hm run new -- true
  check "and with hm's own in it, old projects are still found" env DOCKER_HOST=unix:///run/hm-docker.sock hm run old -- docker version
  echo keep | hm run new -- sh -c 'cat > ~/marker'
  # hm up asks before it restarts an old project. The question has to reach the terminal of whoever runs the new hm.
  make_term; n="$HOME/.config/harness-manager/old.env"; cp "$n" "$t/old.env"; sed -i 's/^HM_MEM=.*/HM_MEM=5g/' "$n"
  check "hm up asks before it restarts an old project" term 150x40 "hm up old" 'wait=Restart old now' 'send=n\r' 'wait=old goes on as it is'
  cp "$t/old.env" "$n"
  untouched "in use"

  phase rules-come-back   # another program removes hm's firewall rules, and nobody runs hm
  n="$(systemctl show hm-docker -p MainPID)" ip="$(address new)"
  sudo iptables -D DOCKER-USER -j HM-FORWARD; sudo iptables -F HM-FORWARD; sudo iptables -t nat -S POSTROUTING | sed -n 's/^-A \(.*hmbr.*\)/-D \1/p' | xargs sudo iptables -t nat
  fails "they are gone" sudo /usr/share/harness-manager/hm-fw check
  check "they come back by themselves" retry 45 sudo /usr/share/harness-manager/hm-fw check
  check "exactly" diff "$t/rules-new" <(rules)
  same "hm's Docker did not restart" "$n" systemctl show hm-docker -p MainPID
  agent_lives "with the rules back"; new_works "with the rules back"; apart "with the rules back"
  same "a script reads nothing about it" "" bash -c "{ hm run new -- true; hm ls --json >/dev/null; } 2>&1"
  check "hm ls says it" bash -c "hm ls 2>&1 >/dev/null | tee /dev/stderr | grep -E 'removed firewall rules of hm on [0-9-]+ at [0-9:]+\. hm has put them back, and nothing restarted'"
  same "once" "" bash -c "hm ls 2>&1 >/dev/null"
  untouched "after the rules came back"

  phase no-rules   # the same while nothing puts them back
  sudo systemctl stop hm-fw
  n="$(systemctl show hm-docker -p MainPID)" ip="$(address new)" policy="$(sudo iptables -S FORWARD | head -n 1)"
  sudo iptables -D DOCKER-USER -j HM-FORWARD; sudo iptables -F HM-FORWARD; sudo iptables -P FORWARD ACCEPT
  same "then new projects reach each other" new hm run two -- curl -fsS -m 3 "http://$ip:8300/new.txt"
  check "hm stop" hm stop two --yes
  check "the next start of one says so" bash -c "hm run two -- true 2>&1 | tee /dev/stderr | grep 'two is not kept apart.*(.*new.*hm setup'"
  refuses "hm setup --check says so" "firewall: .*may reach each other.*run: hm setup" hm setup --check
  refuses "hm setup asks" "rules are missing" hm setup
  check "hm setup puts them back" hm setup --yes
  same "it does not restart hm's Docker" "$n" systemctl show hm-docker -p MainPID
  agent_lives "with the rules back"; new_works "with the rules back"; apart "with the rules back"
  sudo iptables $policy
  check "hm stop" hm stop two --yes
  same "the next start warns no more" "" bash -c "hm run two -- true 2>&1 | grep 'not kept apart' || true"
  untouched "with the rules back"

  phase restart
  sudo systemctl restart hm-docker; retry 60 hd version
  agent_lives "after a restart"; new_works "after a restart"; apart "after a restart"
  check "hm stop, and it starts again" again new; agent
  untouched "after a restart"

  phase service-down
  sudo systemctl stop hm-docker
  old_works "while hm's Docker is down"
  check "hm ls still has the new ones" grep -E '^new +unknown' "$t/ls"
  refuses "a new project says what to do" "systemctl restart hm-docker" hm run new -- true
  untouched "while hm's Docker is down"
  sudo systemctl start hm-docker; retry 60 hd version; agent_lives "after that"

  phase undo
  refuses "going back to $old_tag needs hm setup --undo first" "hm setup --undo" env HM_DOWNLOAD_URL="file://$t/old" bash "$repo/install.sh"
  refuses "also without the installer" "hm setup --undo" add_package "$t/old/harness-manager.$pkg"
  same "and nothing was installed" 99.0.0 hm version
  agent_lives "after that"
  refuses "hm setup --undo asks" "nothing was changed" hm setup --undo
  check "hm setup --undo" hm setup --undo --yes
  check "every firewall rule is as before" diff "$t/rules-all" <(rules)
  same "nothing of it runs" "" bash -c "{ ip -br link | grep hmbr; systemctl is-active hm-fw | grep -x active; pgrep -a 'dockerd|containerd-shim|docker-proxy' | grep -E 'hm-docker|namespace hm'; } || true"
  untouched "after hm setup --undo"
  check "hm setup again" hm setup --yes
  same "the new project is still there" keep hm run new -- sh -c 'cat ~/marker'
  agent; new_works "after hm setup again"

  phase remove
  local copies; copies() { (cd /var/lib/harness-manager/versions && find . -type f ! -name '*.pyc' -printf '%p %i %T@\n' | sort); }; copies="$(copies)"
  check "remove the package" remove_package
  same "the version of the new projects stays" "$copies" copies
  same "nothing of it runs without the package" "" bash -c "{ ip -br link | grep hmbr; systemctl is-active hm-docker hm-fw | grep -x active; } || true"
  untouched "after the removal"
  check "install again" add_package "$t/new/harness-manager.$pkg"
  check "hm setup" hm setup --yes
  same "the new project survived that" keep hm run new -- sh -c 'cat ~/marker'
  sudo systemctl stop hm-docker; check "with its service stopped, the new project goes on" pgrep -f 'containerd-shim.*-namespace hm'
  check "remove the package then" remove_package
  same "that stops the project too" "" bash -c "pgrep -a 'dockerd|containerd-shim|docker-proxy' | grep -E 'hm-docker|namespace hm' || true"
  untouched "after that removal"
  check "install again" add_package "$t/new/harness-manager.$pkg"
  check "hm setup" hm setup --yes
  same "the new project survived that too" keep hm run new -- sh -c 'cat ~/marker'
  check "hm rm" hm rm new --yes; check "hm rm" hm rm two --yes
  check "hm setup --undo" hm setup --undo --yes
  check "back to $old_tag" env HM_DOWNLOAD_URL="file://$t/old" bash "$repo/install.sh"
  same "it is $old_tag" "$old_tag" hm version
  check "it works with the old project" hm enter old -- docker version
  check "what it got meanwhile is still there" has_new old
  check "and leaves it running" hm up old
  same "with the higher process limit" 16384 limit old
  untouched "with $old_tag again"
  check "every firewall rule is as in the beginning" diff "$t/rules-all" <(rules)
  check "the guide removes the rest of the trial" guide userdel
  check "also the copies of hm" test ! -e /var/lib/harness-manager
  check "nothing of it is left" diff "$t/added" <(added)
  same "also not in the home folder" "" bash -c "ls -d ~/.local/share/harness-manager ~/.config/harness-manager/projects 2>/dev/null || true"
  untouched "after that"

  phase end; sleep 5
  cp "$OLD"/*.probe "$t/w/"
  py summary "$t/w" > "$t/summary"; n=$?; cat "$t/summary"
  check "nothing of the old side failed at any moment" bash -c "tail -n 1 '$t/summary'; exit $n"
  check "all of it was watched" bash -c "head -n 1 '$t/summary'; [ \$(head -n 1 '$t/summary' | wc -w) = 10 ]"
  exec 9>&-; sudo pkill -f side-by-side.py

  # What hm says before you change the settings of an old project is true.
  docker exec -u root hm-old touch /opt/by-hand; docker exec hm-old docker volume create kept
  sed -i 's/^HM_MEM=.*/HM_MEM=3g/' "$HOME/.config/harness-manager/old.env"   # 0.2 takes the first such line
  check "hm up after a change of the settings" hm up old
  same "the new setting counts" 3221225472 docker inspect -f '{{.HostConfig.Memory}}' hm-old
  refuses "it makes the container again" "No such file" docker exec hm-old ls /opt/by-hand
  check "the data of its Docker stays" retry 90 docker exec hm-old docker volume inspect kept
  if older "$old_tag" 0.2.6; then leave_home; fi
}

side_boot() {   # what also interrupts the old side: Docker's own restarts and updates, and a start of the machine
  local n i
  old_back() {   # with its restart policy, or as 0.2 needs it
    for i in $(seq 40); do docker exec hm-old docker version >/dev/null 2>&1 && return; sleep 1; done
    echo "it needs hm down and hm up"; hm down old && hm up old && retry 60 docker exec hm-old docker version
  }
  check "install" add_package "$t/new/harness-manager.$pkg"
  check "hm setup" hm setup --yes
  new_side; new_works "at first"

  echo "== the machine's Docker restarts"
  sudo systemctl restart docker
  agent_lives "machine's Docker restarted"; new_works "machine's Docker restarted"
  check "the old project is back" old_back; apart "machine's Docker restarted"

  # Everything has ended, no rules, no bridges, nothing in /run, and nobody has turned forwarding on.
  as_after_a_boot() {
    sudo systemctl stop docker.socket docker hm-docker hm-fw
    sudo pkill -KILL -f containerd-shim; sudo systemctl kill -s KILL 'docker-*.scope'; sudo pkill -KILL docker-proxy; sleep 2; sudo systemctl stop containerd 'docker-*.scope'
    sudo sh -c 'mount | grep -E "^(overlay|nsfs|shm) .*(docker|containerd)" | cut -d" " -f3 | xargs -r umount -l; rm -rf /run/hm-docker /run/hm-docker.* /run/docker /run/docker.* /run/containerd/*'
    ip -br link | grep -oE '^(hmbr[0-9]+|docker0|br-[0-9a-f]+)' | while read -r n; do sudo ip link del "$n"; done
    for n in filter nat raw mangle; do sudo iptables -t $n -F; sudo iptables -t $n -X; done; sudo iptables -P FORWARD ACCEPT; sudo sysctl -qw net.ipv4.ip_forward=0
    sudo systemctl reset-failed
  }
  for order in "hm-docker docker" "docker hm-docker"; do
    echo "== a start of the machine: $order"
    as_after_a_boot
    for n in $order; do sudo systemctl start "$n"; done
    check "$order: the new project is back by itself" retry 60 hd exec hm-new true
    agent; new_works "$order"
    check "$order: the old project is back" old_back
    check "$order: the old project has internet" docker exec hm-old curl -fsS -m 10 --retry 2 -o /dev/null https://deb.debian.org/
    apart "$order"; check "$order: hm setup --check" hm setup --check
  done

  echo "== Docker's packages are updated"
  curl -fsSL https://get.docker.com | sudo sh > "$t/log" 2>&1 || tail -n 5 "$t/log"
  note "after the update" "the machine's Docker $(docker version -f '{{.Server.Version}}'), hm's $(hd version -f '{{.Server.Version}}')"
  agent_lives "update"; new_works "update"
  check "the old project is back" old_back
  sudo systemctl restart hm-docker; retry 60 hd version
  agent_lives "hm's Docker restarted"; new_works "hm's Docker restarted"; apart "hm's Docker restarted"
  check "hm setup --check" hm setup --check
}
