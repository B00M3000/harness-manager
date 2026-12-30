#!/usr/bin/env bash
# hm on Fedora, with SELinux enforcing and firewalld on. The first rule: a project of hm 0.2 goes on while hm 0.3 is
# installed over it, set up, used and removed. New projects work beside it, whatever firewalld goes through.
# Runs inside the machine that fedora-vm.sh starts, one part at a time, each in a new login. Changes that machine.
set -euo pipefail
cd "$(dirname "$0")/.."
repo="$PWD"; . packaging/side-by-side.sh   # for rules(). What has the same name in here replaces it
p="$HOME/ws/smoke" state="$HOME/.fedora-test"; mkdir -p "$state"
fail() { echo "FAILED: $*"; docker logs hm-smoke-docker 2>&1 | tail -30 || true; exit 1; }
in_c() { docker exec hm-smoke "$@"; }
enforcing() { [ "$(getenforce)" = Enforcing ] || fail "SELinux is $(getenforce)"; }
# hm 0.2 shortens the folder and shows no version, 0.3 the other way round.
ready() { hm ls | tee "$state/ls" || true; grep -qE '^smoke +running \(.*\) +ready( +[0-9.]+)? +(~|'"$HOME"')/ws/smoke$' "$state/ls" || fail "wrong state or folder"
  [ "$(in_c cat /sys/fs/cgroup/pids.max)" = 16384 ] || fail "the process limit"; }
answers() { [ "$(curl -fsS --retry 10 --retry-all-errors --retry-delay 1 http://127.0.0.1:3456/hello)" = "from the project" ] || fail "port 3456"; }
serve() { docker exec -d hm-smoke sh -c 'for p in 3456 3457; do python3 -m http.server $p -d www & done; wait'; }

prepare() {
  enforcing; grep PRETTY_NAME /etc/os-release; uname -r; rpm -q selinux-policy
  # A desktop or server has a firewall and an audit log; the cloud image has less.
  sudo dnf -y -q install audit firewalld git jq python3 procps-ng /usr/bin/script >/dev/null
  sudo systemctl enable --now auditd firewalld
  sudo firewall-cmd --get-default-zone
  if [ "$DOCKER_KIND" = moby ]; then sudo dnf -y -q install moby-engine docker-compose docker-buildx >/dev/null; fi
  command -v docker || echo "no Docker yet"
  if [ "${1:-}" = docker-group ]; then sudo groupadd -f docker; sudo usermod -aG docker "$(id -un)"   # it.sh uses docker itself
    if [ "$DOCKER_KIND" = moby ]; then sudo systemctl enable -q --now docker; fi; fi   # Fedora leaves it off
}
old() {   # the .rpm of hm 0.2, with the installer, and its hm setup
  HM_DOWNLOAD_URL="file://$PWD/dist/test/v02" bash install.sh
  hm setup
  rpm -V harness-manager; [ "$(command -v hm)" = /usr/bin/hm ] || fail "not the packaged hm"
  ls -Z /usr/share/harness-manager/hm
  # The way a shell finds it. bash-completion comes along with the package.
  bash -c '. /usr/share/bash-completion/bash_completion; _comp_load hm; complete -p hm' || fail "Tab completion"
  rpm -qa 'docker*' 'moby*' containerd* container-selinux | sort
  if [ "$DOCKER_KIND" = ce-selinux ]; then
    echo '{"selinux-enabled": true}' | sudo tee /etc/docker/daemon.json
    sudo systemctl restart docker
  fi
  sudo docker info -f '{{.ServerVersion}} {{.Driver}} {{.CgroupDriver}} {{.SecurityOptions}}'
  if [ "$DOCKER_KIND" = ce ]; then ! sudo docker info -f '{{.SecurityOptions}}' | grep selinux >/dev/null || echo "NOTE: SELinux support is on by default"
  else sudo docker info -f '{{.SecurityOptions}}' | grep selinux >/dev/null || fail "Docker's SELinux support is off"; fi
  # This login is from before the docker group.
  ! id -nG | grep -w docker >/dev/null || fail "this login already has the docker group, so it tests nothing"
  own="$(id -gn)"; command -v sg || echo "no sg here"
  if sg docker -c "sg $own -c 'id -nG'" | grep -w docker >/dev/null; then echo "docker group route: sg"; else echo "docker group route: sudo"; fi
  hm ls
}
build() { hm build; docker image ls harness-manager; }
# What hm 0.3 may not change: the machine's Docker with all that is in it, and everything in the firewall that is not
# hm's. After "hm down" or a restart of the machine it is noted again.
machine() {
  docker ps -aq | xargs docker inspect -f '{{.Name}} {{.Id}} {{.State.StartedAt}} {{.State.Running}} {{.RestartCount}}' | sort
  docker volume ls -q | sort; docker network ls --format '{{.ID}} {{.Name}}' | sort
  systemctl show docker firewalld -p MainPID; sudo sh -c 'cat /etc/docker/daemon.json' 2>&1 || true   # often missing
  grep -v '^hm-remap:' /etc/subuid; grep -v '^hm-remap:' /etc/subgid
  rules other; sha256sum "$HOME"/.config/harness-manager/*.env
}
untouched() { diff "$state/machine" <(machine) || fail "$1 changed something"; echo "$1 changed nothing"; ready; }
says_no() {   # TEXT COMMAND...
  local out; if out="$("${@:2}" 2>&1 </dev/null)"; then fail "'${*:2}' should have refused: $out"; fi
  grep -- "$1" <<<"$out" || fail "'${*:2}' did not say '$1': $out"
}
mine() {   # what an owner may have in firewalld: a zone, rules that are saved, and one that is only in memory
  sudo firewall-cmd -q --permanent --new-zone=mine
  sudo firewall-cmd -q --permanent --zone=mine --add-source=198.51.100.0/24
  sudo firewall-cmd -q --permanent --zone=mine --add-port=7001/tcp
  sudo firewall-cmd -q --permanent --add-rich-rule='rule family=ipv4 source address=203.0.113.9 drop'
  sudo firewall-cmd -q --reload; sleep 5; sudo firewall-cmd -q --add-port=7002/tcp
  machine > "$state/machine"; ready; grep -cE '7001|7002|203.0.113.9' "$state/machine"
}
new() {   # hm update of 0.2 brings 0.3
  HM_DOWNLOAD_URL="file://$PWD/dist/test/new" HM_LATEST=99.0.0 hm update --yes
  [ "$(hm version)" = 99.0.0 ] || fail "not updated"
  rpm -V harness-manager || fail "rpm -V"   # also the files that only came with 0.3
  untouched "the update"
  says_no "hm setup" hm init "$HOME/ws/new" --yes
  ! systemctl is-active hm-docker && [ ! -e /etc/hm ] || fail "it is on without hm setup"
}
hm_fw() { sudo /usr/share/harness-manager/hm-fw "$@"; }
come_back() { for _ in $(seq 45); do hm_fw check >/dev/null 2>&1 && return; sleep 1; done; hm_fw check || fail "$1: hm's rules did not come back"; }
hm_docker() { docker -H unix:///run/hm-docker.sock "$@"; }
zones() { sudo firewall-cmd --get-active-zones | sed -n '/^[^ ]/{N;s/\n */ /;p}'; }
setup() {
  says_no "zone for firewalld, hm-projects.*" hm setup
  hm setup --yes; untouched "hm setup"
  sudo firewall-cmd --query-port=7002/tcp || fail "firewalld was reloaded: the rule that was not saved is gone"
  hm setup --check
  systemctl show hm-docker -p Environment -p After | grep -E 'dbus|firewalld'; zones
  sudo ls -Z /etc/firewalld/zones /etc/hm; ls -Zd /etc/subuid /var/lib/hm-docker /run/hm-docker.sock
  hm_docker info -f '{{.ServerVersion}} {{.Driver}} {{.SecurityOptions}}'
}
beside() {   # new projects next to the old one
  local n="$HOME/ws/new"; mkdir -p "$n"; echo "from the new project" > "$n/hello"; ls -Zd "$n" "$n/hello" > "$state/labels"
  hm update tools >/dev/null 2>&1 || echo "::warning::not every shared tool could be installed"
  hm init "$n" --yes --name new --ports "8300 0.0.0.0:8301:8301" --git-name T --git-email t@example.com
  hm init --isolated --docker --yes --name iso
  hm ls; untouched "hm init"
  ls -Zd "$n" "$n/hello" | diff "$state/labels" - || fail "hm changed the SELinux label of your files"
  hm run new -- sh -c 'mkdir -p made && echo inside > made/file; echo keep > ~/marker'; ls -Z "$n/made/file"
  [ "$(ls -Z "$n/made/file" | cut -d: -f3)" = "$(ls -Zd "$n" | cut -d: -f3)" ] || fail "a file from inside has another label than the folder"
  echo moved > "$HOME/moved3"; mv "$HOME/moved3" "$n/"; [ "$(hm run new -- cat moved3)" = moved ] || fail "a moved file"
  ps -eZ | grep -E 'dockerd|containerd|docker-proxy|portd|sleep' | sort -u -k1,1 -k5,5 || true
  works "beside the old one"
  # That is stricter than the Docker of the machine, with the projects of 0.2 in it. The documents say so.
  reaches "$(docker inspect -f '{{range .NetworkSettings.Networks}}{{.Gateway}} {{end}}' hm-smoke | cut -d' ' -f1)" 7009 docker exec hm-smoke || fail "an old project does not reach a service of this machine. The documents say that it does"
}
address() { "${@:2}" inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}} {{end}}' "hm-$1" | cut -d' ' -f1; }
gateway() { hm_docker inspect -f '{{range .NetworkSettings.Networks}}{{.Gateway}}{{end}}' "hm-$1"; }
reaches() { "${@:3}" timeout 5 bash -c "exec 3<>/dev/tcp/$1/$2" 2>/dev/null; }   # ADDRESS PORT PREFIX...
works() {   # new projects, and what keeps them apart
  local n i s; hm run new -- true; hm run iso -- true
  hm run new -- pgrep -f 'http.server 8300' >/dev/null || hm_docker exec -d -u dev -w "$HOME/ws/new" hm-new sh -c 'python3 -m http.server 8300 --bind 127.0.0.1 & python3 -m http.server 8301 & wait'
  for n in new iso; do
    hm run $n -- curl -fsS -m 10 --retry 5 --retry-all-errors -o /dev/null https://deb.debian.org/ || fail "$1: $n has no internet"
    for i in $(seq 60); do hm run $n -- docker version >/dev/null 2>&1 && break; sleep 1; done
    hm run $n -- docker run --rm busybox wget -q -T 10 -O /dev/null http://deb.debian.org/ || fail "$1: a container in $n has no internet"
  done
  [ "$(curl -fsS -m 5 --retry 10 --retry-all-errors --retry-delay 1 http://127.0.0.1:8300/hello)" = "from the new project" ] || fail "$1: the port of new"
  n="$(address new hm_docker)" i="$(address iso hm_docker)" s="$(address smoke docker)"
  # Each has something that listens, or a closed door would prove nothing.
  reaches "$n" 19999 && reaches "$i" 19999 || fail "$1: nothing listens in the new projects"
  docker exec -d hm-smoke python3 -m http.server 8399; sleep 2; reaches 127.0.0.1 8399 docker exec hm-smoke || fail "$1: nothing listens in the old one"
  ! reaches "$n" 19999 hm run iso -- || fail "$1: iso reaches new"
  ! reaches "$i" 19999 hm run new -- || fail "$1: new reaches iso"
  ! reaches "$n" 19999 docker exec hm-smoke || fail "$1: an old project reaches a new one"
  ! reaches "$s" 8399 hm run new -- || fail "$1: a new project reaches an old one"
  # A service of this machine that firewalld hides from the network.
  if ! reaches 127.0.0.1 7009; then setsid -f python3 -m http.server 7009 -d "$HOME/ws/new" >/dev/null 2>&1 </dev/null; sleep 2; reaches 127.0.0.1 7009 || fail "$1: nothing listens on this machine"; fi
  for n in new iso; do ! reaches "$(gateway $n)" 7009 hm run $n -- || fail "$1: $n reaches a service of this machine that firewalld hides"; done
  docker exec hm-smoke curl -fsS -m 10 --retry 5 --retry-all-errors -o /dev/null https://deb.debian.org/ || fail "$1: the old project has no internet"
  hm_fw check || fail "$1: hm's firewall rules"
  ! sudo firewall-cmd --info-zone=docker | grep hmbr || fail "$1: hm's Docker changed the zone of the machine's Docker"
  echo "$1: new projects work, and are kept apart"
}
ids() { hm_docker inspect -f '{{.State.StartedAt}}' hm-new hm-iso; docker inspect -f '{{.State.StartedAt}}' hm-smoke hm-smoke-docker; }
reload() {   # what happens to firewalld in its life. Nobody runs hm in between
  local how before; before="$(ids)"
  # Whoever saves what is in memory gets hm's line too. That must not break the next start of firewalld.
  sudo firewall-cmd --runtime-to-permanent; sudo firewall-cmd --check-config; machine > "$state/machine"
  for how in "firewall-cmd --reload" "systemctl reload firewalld" "firewall-cmd --complete-reload" "systemctl restart firewalld" "systemctl restart hm-docker" "firewall-cmd --reload"; do
    echo "== $how"; sudo $how; sleep 8; [ "$(sudo firewall-cmd --state)" = running ] || fail "firewalld after $how"
    zones; works "$how"; serve; answers
    [ "$(sudo firewall-cmd --get-zone-of-interface=hmbr+)" = hm-projects ] || fail "hm's own zone is not used after $how"
    diff <(grep -v MainPID "$state/machine") <(machine | grep -v MainPID) || fail "$how: something else in the firewall or the old Docker is different"
    [ "$(ids)" = "$before" ] || fail "$how restarted a project"
  done
  machine > "$state/machine"; ready; opened
}
opened() {   # with the line in the README, projects reach one service of this machine. Your network still does not
  local line; line="$(grep -m 1 'zone=hm-projects --add-port' README.md | sed 's/5432/7009/')"
  echo "$line"; bash -ec "$line"; sleep 5; hm_fw check || fail "hm's rules after that"
  for n in new iso; do
    reaches "$(gateway $n)" 7009 hm run $n -- || fail "$n does not reach the port that was opened for projects"
    ! reaches "$(gateway $n)" 22 hm run $n -- || fail "$n reaches another port too"
  done
  ! sudo firewall-cmd --query-port=7009/tcp || fail "port 7009 is open to the network"
  line="${line//--add-port/--remove-port}"; bash -ec "$line"; sleep 5; works "after the port was closed again"
  diff "$state/machine" <(machine) || fail "a port for projects changed something else"
}
direct() {   # the owner adds a direct rule after hm setup. firewalld then removes hm's rules, and they come back by themselves
  local before rule="ipv4 filter INPUT 0 -p tcp --dport 7003 -j DROP"; before="$(ids)"
  sudo systemctl stop hm-fw   # first without what puts them back
  sudo firewall-cmd -q --permanent --direct --add-rule $rule; sudo firewall-cmd -q --reload; sleep 8
  ! hm_fw check || fail "hm's rules are still there, so this tests nothing"
  sudo systemctl start hm-fw; come_back "a direct rule"; works "with a direct rule"; [ "$(ids)" = "$before" ] || fail "a project restarted"
  sudo firewall-cmd -q --reload; sleep 2; ! hm_fw check || echo "NOTE: that was quick"
  come_back "a second reload"; sleep 2; hm ls 2>&1 | grep 'removed firewall rules of hm' || fail "hm ls does not say what happened"
  systemctl status hm-fw --no-pager | tail -n 8; sudo systemctl stop hm-fw; sudo firewall-cmd -q --reload; sleep 8
  says_no "firewalld has direct rules.*projects may reach each other" hm setup --check
  says_no "firewalld has direct rules.*Nothing was changed" hm setup --yes
  sudo firewall-cmd -q --direct --remove-rule $rule; sudo firewall-cmd -q --permanent --direct --remove-rule $rule
  sudo rm -f /etc/firewalld/direct.xml /etc/firewalld/direct.xml.old
  says_no "nothing leads to the chain HM-FORWARD.*run: hm setup" hm setup --check
  if reaches "$(address new hm_docker)" 19999 hm run iso --; then echo "without the rules, iso reaches new"; else echo "without the rules, iso does not reach new"; fi
  machine > "$state/machine"; hm setup --yes; untouched "hm setup after a direct rule"
  works "hm setup after a direct rule"; serve; answers; hm setup --check
  [ "$(ids)" = "$before" ] || fail "a project restarted"
}
olddocker() {   # the machine's Docker restarts. That ends what is in it, and nothing new
  local before; before="$(hm_docker inspect -f '{{.State.StartedAt}}' hm-new hm-iso)"
  sudo systemctl restart docker; sleep 5; hm down smoke; hm up smoke
  works "a restart of the machine's Docker"; [ "$(hm_docker inspect -f '{{.State.StartedAt}}' hm-new hm-iso)" = "$before" ] || fail "a new project restarted"
  ready; serve; answers; machine > "$state/machine"
}
newport() { works "before the port"; echo "firewalld's default zone: $(sudo firewall-cmd --get-default-zone)"; }
undo() {
  # Refused with a reason, as nobody could keep the projects apart then. The old setup goes on.
  local dir=/etc/firewalld
  hm setup --undo --yes; untouched "hm setup --undo"
  hm run new -- true && fail "a new project runs" || true
  ! systemctl is-active hm-fw || fail "what puts the rules back still runs"
  sudo grep -rlE --exclude='*.old' 'hmb|10[.]213[.]' $dir && fail "something is left in $dir" || true
  sudo nft list ruleset | grep -E 'hmb|HM-FORWARD' && fail "a rule is left" || true
  sudo firewall-cmd --reload; sleep 5; ! sudo firewall-cmd --get-zones | grep -w hm-projects || fail "the zone is still there"
  machine > "$state/machine"; ready; serve; answers
  sudo firewall-cmd -q --permanent --direct --add-rule ipv4 filter INPUT 0 -p tcp --dport 7003 -j DROP
  says_no "firewalld has direct rules.*Nothing was changed" hm setup --yes
  sudo firewall-cmd -q --permanent --direct --remove-rule ipv4 filter INPUT 0 -p tcp --dport 7003 -j DROP; sudo rm -f $dir/direct.xml $dir/direct.xml.old
  machine > "$state/machine"
  hm setup --yes; untouched "hm setup once more"; works "after hm setup once more"
  [ "$(hm run new -- sh -c 'cat ~/marker')" = keep ] || fail "the new project lost its home"
  says_no "hm setup --undo" sudo dnf install -y "$PWD/dist/test/v02/harness-manager.rpm"; [ "$(hm version)" = 99.0.0 ] || fail "dnf went back to 0.2"
  hm setup --undo --yes; untouched "the second undo"
}
project() {
  mkdir -p "$p/www"; echo "from the project" > "$p/www/hello"; ls -dZ "$p"
  hm init "$p" --yes --ports "3456 0.0.0.0:3457:3457" --git-name T --git-email t@example.com
  ready; ls -dZ "$p" "$p/www/hello"; machine > "$state/machine"; grep -c . "$state/machine"; tail -n 1 "$state/machine"
  docker inspect -f '{{.Name}} {{.ProcessLabel}} {{.MountLabel}}' hm-smoke hm-smoke-docker
  ps -eZ | grep -E 'dockerd|containerd|rootlesskit|sleep' | sort -u -k1,1 -k5,5 || true
}
enter() {
  mkdir -p "$p/a/b"
  [ "$(cd "$p/a/b" && hm enter -- pwd)" = "$p/a/b" ] || fail "not in the same folder"
  (cd "$p" && hm enter -- sh -c 'cat www/hello; echo inside > made-inside; mkdir -p d; mv made-inside d/')
  [ "$(cat "$p/d/made-inside")" = inside ] && echo outside >> "$p/d/made-inside" || fail "a file from inside, outside"
  [ "$(stat -c %U "$p/d/made-inside")" = "$(id -un)" ] || fail "owner"
  echo new > "$p/made-outside"; in_c cat made-outside || fail "a file made outside later, inside"
  # A moved file keeps its SELinux label, a copied one gets the label of the project.
  # The second one is for the part "moved", after a restart.
  echo moved | tee "$HOME/moved1" > "$HOME/moved"; mv "$HOME/moved" "$HOME/moved1" "$p/"; ls -Z "$p/moved1"
  if in_c cat moved1; then [ "$DOCKER_KIND" = ce ] || fail "SELinux does not separate the project from your other files"
  else
    [ "$DOCKER_KIND" != ce ] || fail "a moved file"
    chcon -R --reference="$p" "$p"   # what the README says to do
    in_c cat moved1 || fail "a moved file, after chcon"
    chcon -t user_home_t "$p/moved"
  fi
}
moved() { ls -Z "$p/moved"; in_c cat moved || fail "the moved file cannot be read after a restart either"; }
tools() {
  for h in claude claude@two qwen agy; do printf '%s: ' "$h"; in_c harness "$h" --version | head -1; done
  in_c gh --version | sed -n 1p; in_c gt --version; in_c fj version || echo "built without fj"
  hm accounts smoke | grep -x 'claude@two' >/dev/null || fail "accounts"
}
acp() {
  local init='{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":1,"clientCapabilities":{}}}' h
  for h in claude qwen agy; do   # all at once, because each waits 20 seconds
    (echo "$init"; sleep 20) | timeout 50 hm acp smoke "$h" >"$state/$h" 2>"$state/$h.err" &
  done
  wait
  for h in claude qwen agy; do
    grep -q '"protocolVersion":1' "$state/$h" || fail "$h: no ACP reply: $(tail -5 "$state/$h" "$state/$h.err")"
    echo "$h answers"
  done
}
inner() {
  mkdir -p "$p/img"; printf 'FROM busybox\nRUN echo built > /ok\nCMD ["cat","/ok"]\n' > "$p/img/Dockerfile"
  in_c docker info -f '{{.ServerVersion}} {{.Driver}} {{.SecurityOptions}}'
  in_c docker build -q -t t img
  [ "$(in_c docker run --rm t)" = built ] || fail "run"
  [ "$(in_c docker run --rm -v "$p:$p" busybox head -1 "$p/img/Dockerfile")" = "FROM busybox" ] || fail "bind mount"
  in_c docker run --rm -v "$p:$p" busybox sh -c "echo x > $p/from-inner" && rm "$p/from-inner" || fail "write through a bind mount"
  in_c docker rm -f web >/dev/null 2>&1 || true
  in_c docker run -d --name web --restart unless-stopped -p 8080:80 busybox sh -c 'echo web > /index.html; httpd -f -h /' >/dev/null
  in_c curl -fsS --retry 10 --retry-all-errors --retry-delay 1 http://docker:8080/ || fail "a port of a container in the private Docker"
}
port() { serve; answers; echo "on this machine: port 3456 answers"; sudo firewall-cmd --get-active-zones; }
downup() { hm down smoke; hm ls; hm up smoke; ready; machine > "$state/machine"; }
kept() {   # after "hm down" and "hm up", or a reboot
  enforcing
  for _ in $(seq 40); do hm ls | grep '^smoke .* ready ' >/dev/null && break; sleep 3; done; ready
  [ "$(in_c docker run --rm t)" = built ] || fail "the image in the private Docker is gone"
  in_c curl -fsS --retry 20 --retry-all-errors --retry-delay 1 http://docker:8080/ || fail "the container in the private Docker did not come back"
  in_c harness claude --version; hm accounts smoke | grep -x 'claude@two' >/dev/null || fail "accounts"
  serve; answers; machine > "$state/machine"
}
keptnew() {   # after a reboot, before anybody runs hm
  for _ in $(seq 40); do [ "$(hm_docker inspect -f '{{.State.Running}}' hm-new hm-iso | sort -u)" = true ] && break; sleep 3; done
  hm_docker ps --format '{{.Names}} {{.Status}}'; zones; works "after a reboot"; hm setup --check
  [ "$(hm run new -- sh -c 'cat ~/marker')" = keep ] || fail "the home folder"
}
back() {   # to 0.2, and 0.3 again, and removed. The project runs all the time
  HM_DOWNLOAD_URL="file://$PWD/dist/test/v02" bash install.sh; ! hm version | grep 99 || fail "not back"; untouched "going back"
  HM_DOWNLOAD_URL="file://$PWD/dist/test/new" bash install.sh; [ "$(hm version)" = 99.0.0 ] || fail "not 0.3 again"; untouched "0.3 again"
  sudo dnf remove -y -q harness-manager; [ ! -e /usr/share/harness-manager ] || fail "files are left"
  diff "$state/machine" <(machine) || fail "the removal changed something"
  HM_DOWNLOAD_URL="file://$PWD/dist/test/v02" bash install.sh; untouched "removing 0.3 and installing 0.2"
}
denials() {   # what is new in the audit log since the last time, each kind once
  local all="$state/denials" n
  enforcing; touch "$all"; n="$(wc -l < "$all")"
  sudo sh -c 'ls -tr /var/log/audit/audit.log* 2>/dev/null | xargs -r cat' | grep -E '^type=(AVC|USER_AVC|SELINUX_ERR)' > "$all.new" || true
  tail -n "+$((n + 1))" "$all.new" | sed -E 's/audit\([^)]*\)/audit()/; s/ (pid|ino)=[0-9]+//g' | sort | uniq -c
  echo "$(($(wc -l < "$all.new") - n)) new"; mv "$all.new" "$all"
}
case "${1:-}" in
  prepare|old|build|project|mine|new|setup|beside|reload|direct|olddocker|newport|undo|enter|moved|tools|acp|inner|port|downup|kept|keptnew|back|denials) "$@" ;;
  it) shift; HM_THROWAWAY=1 packaging/it.sh "$@" ;;
  break-out) HM_THROWAWAY=1 packaging/break-out.sh ;;
  *) echo "no part called ${1:-}" >&2; exit 1 ;;
esac
