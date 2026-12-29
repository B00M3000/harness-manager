#!/usr/bin/env bash
# Tests hm on Fedora with SELinux enforcing. Runs inside the machine that fedora-vm.sh
# starts, one part at a time, each in a new login. Changes the system it runs on.
set -euo pipefail
cd "$(dirname "$0")/.."
p="$HOME/ws/smoke" state="$HOME/.fedora-test"; mkdir -p "$state"
fail() { echo "FAILED: $*"; docker logs hm-smoke-docker 2>&1 | tail -30 || true; exit 1; }
in_c() { docker exec hm-smoke "$@"; }
enforcing() { [ "$(getenforce)" = Enforcing ] || fail "SELinux is $(getenforce)"; }
ready() { hm ls | tee "$state/ls"; grep -qE '^smoke +running \(.*\) +ready +~/ws/smoke$' "$state/ls" || fail "wrong state or folder"
  [ "$(in_c cat /sys/fs/cgroup/pids.max)" = 16384 ] || fail "the process limit"; }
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
install() {   # the .rpm, with the installer, which also runs hm setup
  HM_DOWNLOAD_URL="file://$PWD/dist/test/ok" bash install.sh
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
project() {
  mkdir -p "$p/www"; echo "from the project" > "$p/www/hello"; ls -dZ "$p"
  hm init "$p" --yes --ports "3456 0.0.0.0:3457:3457" --git-name T --git-email t@example.com
  ready; ls -dZ "$p" "$p/www/hello"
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
agents() {   # the tools give each other work, and Qwen gets new models. The models are made up
  packaging/acpx-image-test.sh
  docker cp packaging/qwen-models-test.py hm-smoke:/tmp/
  in_c env QWEN=harness QWEN_MODELS=/opt/hm/libexec/qwen-models python3 -W ignore /tmp/qwen-models-test.py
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
git_login() {
  packaging/git-login-test.sh
  local ip url tok
  ip="$(docker network inspect bridge -f '{{(index .IPAM.Config 0).Gateway}}')"; url="http://$ip:3101"
  docker run -d --name srv-gitea --restart unless-stopped -p 3101:3000 -e GITEA__security__INSTALL_LOCK=true \
    -e GITEA__server__ROOT_URL="$url/" gitea/gitea:latest >/dev/null
  for _ in $(seq 60); do curl -fs "$url/api/v1/version" && break; sleep 2; done; echo
  docker exec -u git srv-gitea gitea admin user create --admin --username tester --random-password --email t@example.com --must-change-password=false >/dev/null
  tok="$(docker exec -u git srv-gitea gitea admin user generate-access-token --username tester --token-name t --scopes write:repository,write:user --raw | tail -1)"
  curl -fsS -H @<(echo "Authorization: token $tok") -H 'Content-Type: application/json' -d '{"name":"demo","private":true,"auto_init":true}' "$url/api/v1/user/repos" >/dev/null
  HM_GIT_TOKEN="$tok" hm auth smoke gitea "$url"
  echo "$url" > "$state/gitea"
  in_c bash -ec 'rm -rf demo; git clone -q "$1" demo; cd demo; date > new; git add .; git commit -qm x; git push -q; git fetch -q' _ "git@$ip:tester/demo.git"
  echo "clone, push and fetch work"
}
downup() { hm down smoke; hm ls; hm up smoke; ready; }
kept() {   # after "hm down" and "hm up", or a reboot
  enforcing
  for _ in $(seq 40); do hm ls | grep '^smoke .* ready ' >/dev/null && break; sleep 3; done; ready
  [ "$(in_c docker run --rm t)" = built ] || fail "the image in the private Docker is gone"
  in_c curl -fsS --retry 20 --retry-all-errors --retry-delay 1 http://docker:8080/ || fail "the container in the private Docker did not come back"
  in_c harness claude --version; hm accounts smoke | grep -x 'claude@two' >/dev/null || fail "accounts"
  serve; answers
  [ ! -f "$state/gitea" ] || in_c git -C demo ls-remote -q || fail "the Git login is gone"
}
update() {   # hm update to a made-up release and back, next to running projects
  local have ids f; have="$(hm version)"; ids() { docker inspect -f '{{.Id}} {{.State.StartedAt}}' hm-smoke hm-smoke-docker; }; ids="$(ids)"
  # And a running project that the real 0.2.2 made. That had no .rpm, so it runs from its folder.
  local old="$HOME/hm-0.2.2" q="$HOME/ws/older" was; mkdir -p "$old" "$q"
  curl -fsSL --retry 5 --retry-all-errors https://github.com/B00M3000/harness-manager/archive/refs/tags/v0.2.2.tar.gz | tar -xz --strip-components=1 -C "$old"
  docker tag harness-manager:latest hm-kept; "$old/hm" build; "$old/hm" up "$q" --no-docker
  docker exec -d hm-older sh -c 'echo $$ > /tmp/agent; exec sleep infinity'
  older() { docker inspect -f '{{.Id}} {{.State.StartedAt}}' hm-older; docker exec hm-older sh -c 'cut -d" " -f1,22 "/proc/$(cat /tmp/agent)/stat"'; }; was="$(older)"
  HM_DOWNLOAD_URL="file://$PWD/dist/test/new" HM_LATEST=99.0.0 hm update --yes 2>&1 | tee "$state/update"
  [ "$(hm version)" = 99.0.0 ] || fail "not updated"
  grep -x 'older has what is new in hm 99.0.0 now, without a restart[.]' "$state/update" || fail "the project of 0.2.2 did not get what is new"
  [ "$(older)" = "$was" ] || fail "the project of 0.2.2 was touched: $was, now $(older)"
  [ "$(docker exec hm-older cat /sys/fs/cgroup/pids.max)" = 16384 ] || fail "the process limit of the project of 0.2.2"
  for f in acpx-model.py acpx-directions.sh qwen-models-test.py; do docker cp -q "packaging/$f" hm-older:/tmp/; done
  docker exec -w "$q" hm-older /tmp/acpx-directions.sh nine
  docker exec hm-older env QWEN=harness QWEN_MODELS=/opt/hm/libexec/qwen-models python3 -W ignore /tmp/qwen-models-test.py
  [ "$(older)" = "$was" ] || fail "the tools touched the project of 0.2.2"
  hm down older; docker tag hm-kept harness-manager:latest
  HM_DOWNLOAD_URL="file://$PWD/dist/test/ok" bash install.sh
  [ "$(hm version)" = "$have" ] || fail "not back at $have"
  [ "$(ids)" = "$ids" ] || fail "the update touched a running project"; ready
}
smoke() { packaging/smoke-test.sh; }
init() { sudo dnf -y -q install util-linux-script >/dev/null; packaging/init-test.sh; }
denials() {   # what is new in the audit log since the last time, each kind once
  local all="$state/denials" n
  enforcing; touch "$all"; n="$(wc -l < "$all")"
  sudo sh -c 'ls -tr /var/log/audit/audit.log* 2>/dev/null | xargs -r cat' | grep -E '^type=(AVC|USER_AVC|SELINUX_ERR)' > "$all.new" || true
  tail -n "+$((n + 1))" "$all.new" | sed -E 's/audit\([^)]*\)/audit()/; s/ (pid|ino)=[0-9]+//g' | sort | uniq -c
  echo "$(($(wc -l < "$all.new") - n)) new"; mv "$all.new" "$all"
}
case "${1:-}" in
  prepare|install|update|build|project|enter|moved|tools|acp|agents|inner|port|git_login|downup|kept|smoke|init|denials) "$1" ;;
  *) echo "no part called ${1:-}" >&2; exit 1 ;;
esac
