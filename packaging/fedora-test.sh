#!/usr/bin/env bash
# The first rule on Fedora, with SELinux enforcing and firewalld on: a project of hm 0.2 goes on while hm 0.3 is
# installed over it, used and removed. New projects do not work on Fedora yet, and hm setup has to say so.
# Runs inside the machine that fedora-vm.sh starts, one part at a time, each in a new login. Changes that machine.
set -euo pipefail
cd "$(dirname "$0")/.."
p="$HOME/ws/smoke" state="$HOME/.fedora-test"; mkdir -p "$state"
fail() { echo "FAILED: $*"; docker logs hm-smoke-docker 2>&1 | tail -30 || true; exit 1; }
in_c() { docker exec hm-smoke "$@"; }
enforcing() { [ "$(getenforce)" = Enforcing ] || fail "SELinux is $(getenforce)"; }
# hm 0.2 shortens the folder, 0.3 does not.
ready() { hm ls | tee "$state/ls"; grep -qE '^smoke +running \(.*\) +ready +(~|'"$HOME"')/ws/smoke$' "$state/ls" || fail "wrong state or folder"; }
answers() { [ "$(curl -fsS --retry 10 --retry-all-errors --retry-delay 1 http://127.0.0.1:3456/hello)" = "from the project" ] || fail "port 3456"; }
serve() { docker exec -d hm-smoke sh -c 'for p in 3456 3457; do python3 -m http.server $p -d www & done; wait'; }

prepare() {
  enforcing; grep PRETTY_NAME /etc/os-release; uname -r; rpm -q selinux-policy
  # A desktop or server has a firewall and an audit log; the cloud image has less.
  sudo dnf -y -q install audit firewalld git jq python3 >/dev/null
  sudo systemctl enable --now auditd firewalld
  sudo firewall-cmd --get-default-zone
  if [ "$DOCKER_KIND" = moby ]; then sudo dnf -y -q install moby-engine docker-compose docker-buildx >/dev/null; fi
  command -v docker || echo "no Docker yet"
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
# What hm 0.3 may not change. After "hm down" or a restart of the machine it is noted again.
machine() {
  docker ps -aq | xargs docker inspect -f '{{.Name}} {{.Id}} {{.State.StartedAt}} {{.State.Running}} {{.RestartCount}}' | sort
  docker volume ls -q | sort; docker network ls --format '{{.ID}} {{.Name}}' | sort
  systemctl show docker firewalld -p MainPID; sudo sh -c 'cat /etc/docker/daemon.json /etc/subuid /etc/subgid' 2>&1 || true   # the first is often missing
  sudo nft list ruleset | sed -E 's/packets [0-9]+ bytes [0-9]+//'; sha256sum "$HOME"/.config/harness-manager/*.env
}
untouched() { diff "$state/machine" <(machine) || fail "$1 changed something"; echo "$1 changed nothing"; ready; }
says_no() {   # TEXT COMMAND...
  local out; if out="$("${@:2}" 2>&1 </dev/null)"; then fail "'${*:2}' should have refused: $out"; fi
  grep -- "$1" <<<"$out" || fail "'${*:2}' did not say '$1': $out"
}
new() {   # hm update of 0.2 brings 0.3
  HM_DOWNLOAD_URL="file://$PWD/dist/test/new" HM_LATEST=99.0.0 hm update --yes
  [ "$(hm version)" = 99.0.0 ] || fail "not updated"
  rpm -V harness-manager || fail "rpm -V"   # also the files that only came with 0.3
  untouched "the update"
  says_no "firewalld is active here.*Nothing was changed" hm setup --yes
  says_no "hm setup" hm init "$HOME/ws/new" --yes
  says_no "PROBLEM  firewalld" hm setup --check
  [ ! -e /etc/hm ] && ! systemctl is-active hm-docker && ! getent passwd hm-remap || fail "hm setup left something behind"
  untouched "hm setup"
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
  prepare|old|build|project|new|enter|moved|tools|acp|inner|port|downup|kept|back|denials) "$1" ;;
  *) echo "no part called ${1:-}" >&2; exit 1 ;;
esac
