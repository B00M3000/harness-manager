#!/usr/bin/env bash
# Throwaway experiment for the 0.3.0 design. Runs on a CI machine and changes its
# Docker settings. Every check is recorded; none stops the others.
#   spike.sh plain-sidecar | remap-sidecar | remap-inner
set -uo pipefail
v="$1" n=hm-p owner="$(id -u)" group="$(id -g)" results=()
P="$HOME/priv/ws/proj"; mkdir -p "$P"; chmod 750 "$HOME/priv"
here="$(cd "$(dirname "$0")" && pwd)"
check() {   # NAME COMMAND...
  local name="$1" out rc=0; shift
  out="$("$@" 2>&1 </dev/null)" || rc=$?
  if [ $rc = 0 ]; then results+=("PASS | $name | $(tail -n 1 <<<"$out" | cut -c1-150)"); echo "PASS $name"
  else results+=("FAIL | $name | $(tail -n 1 <<<"$out" | cut -c1-150)"); echo "FAIL $name ($rc)"; tail -n 25 <<<"$out" | sed 's/^/    /'; fi
}
note() { results+=("INFO | $1 | $2"); echo "INFO $1: $2"; }
finish() {
  echo; printf '%s\n' "${results[@]}"
  { echo "### $v on $(. /etc/os-release; echo "$PRETTY_NAME")"; echo; echo "| Result | Check | Last line |"; echo "|---|---|---|"
    printf '%s\n' "${results[@]}" | sed 's/^/| /; s/$/ |/'; } >> "${GITHUB_STEP_SUMMARY:-/dev/null}"
  sudo dmesg 2>/dev/null | grep -iE 'apparmor="DENIED"' | tail -n 15 || true
  ! printf '%s\n' "${results[@]}" | grep -q '^FAIL'
}
trap finish EXIT

note kernel "$(uname -r)"
note "userns restriction" "$(cat /proc/sys/kernel/apparmor_restrict_unprivileged_userns 2>/dev/null || echo none)"
echo "daemon.json before:"; sudo cat /etc/docker/daemon.json 2>/dev/null || echo none
sudo install -m 644 "$here/../packaging/apparmor-profile" /etc/apparmor.d/harness-manager
sudo apparmor_parser -r -T -W /etc/apparmor.d/harness-manager

# --- the host daemon
dev=$owner devg=$group
if [ "$v" != plain-sidecar ]; then
  # Container root becomes an unused ID on the host; container 1000 is the owner.
  dev=1000 devg=1000
  sudo useradd -r -U -s /usr/sbin/nologin hm-remap
  printf 'hm-remap:1000000:1000\nhm-remap:%s:1\nhm-remap:1001001:64535\n' "$owner" | sudo tee -a /etc/subuid
  printf 'hm-remap:1000000:1000\nhm-remap:%s:1\nhm-remap:1001001:64535\n' "$group" | sudo tee -a /etc/subgid
fi
sudo python3 - "$v" <<'E'
import json, os, sys
p = "/etc/docker/daemon.json"
d = json.load(open(p)) if os.path.exists(p) and os.path.getsize(p) else {}
d["live-restore"] = True
if sys.argv[1] != "plain-sidecar":
    d["userns-remap"] = "hm-remap"
    d.setdefault("features", {})["containerd-snapshotter"] = False
json.dump(d, open(p, "w"), indent=1); print(json.dumps(d))
E
check "daemon settings are valid" sudo dockerd --validate --config-file /etc/docker/daemon.json
sudo systemctl restart docker || { sudo journalctl -u docker --no-pager | tail -30; exit 1; }
note docker "$(docker version -f '{{.Server.Version}}'), $(docker info -f '{{.Driver}} {{.SecurityOptions}}')"

# --- the project container
docker network create $n >/dev/null
docker volume create $n-run >/dev/null; docker volume create $n-docker >/dev/null
opts=()
if [ "$v" = remap-inner ]; then
  opts=(--cap-add ALL --security-opt systempaths=unconfined --security-opt seccomp=unconfined
    --security-opt apparmor=harness-manager --device /dev/net/tun --device /dev/fuse -v $n-docker:/var/lib/docker)
fi
docker create --name $n --hostname proj --init --network $n --oom-score-adj 500 --shm-size 1g \
  -v "$P:$P" -v $n-run:/hm-run -w "$P" -e DOCKER_HOST=unix:///hm-run/docker.sock "${opts[@]}" debian:13 sleep infinity >/dev/null
check "start the project" docker start $n
root() { docker exec -u 0 -w / $n "$@"; }
as_dev() { docker exec -u dev -w "$P" $n "$@"; }
setup='export DEBIAN_FRONTEND=noninteractive; apt-get update -qq && apt-get install -y -qq --no-install-recommends sudo curl ca-certificates python3 iptables procps git >/dev/null &&
  groupadd -o -g '$devg' dev && useradd -o -u '$dev' -g dev -m -s /bin/bash dev &&
  echo "dev ALL=(ALL:ALL) NOPASSWD: ALL" > /etc/sudoers.d/dev'
check "set up the project as root" root bash -c "$setup"

# --- its Docker daemon
docker create --name bin docker:29-dind >/dev/null
mkdir -p /tmp/bin; docker cp -q bin:/usr/local/bin/. /tmp/bin; docker cp -q bin:/usr/local/libexec/docker/cli-plugins /tmp/plugins
root mkdir -p /usr/local/libexec/docker
docker cp -q /tmp/bin/docker $n:/usr/local/bin/docker; docker cp -q /tmp/plugins $n:/usr/local/libexec/docker/cli-plugins
if [ "$v" = remap-inner ]; then
  for b in dockerd containerd containerd-shim-runc-v2 runc ctr docker-init docker-proxy; do docker cp -q /tmp/bin/$b $n:/usr/local/bin/$b; done
  cat > /tmp/boot.sh <<'B'
set -e
mkdir -p /sys/fs/cgroup/init
for i in $(seq 50); do
  xargs -rn1 < /sys/fs/cgroup/cgroup.procs > /sys/fs/cgroup/init/cgroup.procs 2>/dev/null || :
  if sed -e 's/ / +/g' -e 's/^/+/' < /sys/fs/cgroup/cgroup.controllers > /sys/fs/cgroup/cgroup.subtree_control; then break; fi
done
export container=docker
groupadd -f docker; usermod -aG docker dev; chmod 755 /hm-run
exec dockerd --host=unix:///hm-run/docker.sock --group docker >/var/log/dockerd.log 2>&1
B
  docker cp -q /tmp/boot.sh $n:/boot.sh
  start_daemon() { docker exec -d -u 0 -w / $n bash /boot.sh; }
else
  userns=(); [ "$v" = plain-sidecar ] || userns=(--userns=host)
  # The daemon's user gets the owner's ID, so nested containers can write to the project.
  printf 'FROM docker:29-dind-rootless\nUSER root\nRUN sed -i "s/^rootless:x:[0-9]*:[0-9]*:/rootless:x:%s:%s:/" /etc/passwd && sed -i "s/^rootless:x:[0-9]*:/rootless:x:%s:/" /etc/group && chown -R %s:%s /home/rootless && grep rootless /etc/passwd /etc/group /etc/subuid\nUSER rootless\n' \
    "$owner" "$group" "$group" "$owner" "$group" > /tmp/Dockerfile.sidecar
  check "build the sidecar image" docker build -q -t hm-sidecar -f /tmp/Dockerfile.sidecar /tmp/bin/..  2>/dev/null
  docker run --rm "${userns[@]}" --user 0 -v $n-run:/r --entrypoint chown hm-sidecar "$owner:$group" /r
  docker create --name $n-docker "${userns[@]}" --privileged --security-opt apparmor=harness-manager --network container:$n \
    -v "$P:$P" -v $n-run:/hm-run -v $n-docker:/home/rootless/.local/share/docker \
    hm-sidecar dockerd --host=unix:///hm-run/docker.sock >/dev/null
  start_daemon() { docker restart $n-docker >/dev/null; }
fi
start_daemon
ready() { local i; for i in $(seq 60); do as_dev docker version -f '{{.Server.Version}} {{.Server.Os}}' 2>/dev/null && return; sleep 1; done; as_dev docker version; return 1; }
check "Docker inside is ready" ready
docker logs $n-docker 2>&1 | tail -n 12 || true; root tail -n 25 /var/log/dockerd.log 2>/dev/null || true

# --- what the design needs
check "Docker inside: storage driver" as_dev docker info -f '{{.Driver}} cgroup={{.CgroupVersion}} {{.SecurityOptions}}'
check "Docker inside: build with network" as_dev bash -c 'printf "FROM alpine:3\nRUN apk add --no-cache curl && curl --version\n" > Dockerfile; docker build -q -t t .'
cat > "$P/compose.yaml" <<'C'
services:
  web:
    image: busybox
    command: sh -c "mkdir -p /www && echo hello > /www/index.html && httpd -f -p 80 -h /www"
    ports: ["8080:80", "127.0.0.1:8081:80"]
  db:
    image: postgres:17-alpine
    environment: { POSTGRES_PASSWORD: x }
    ports: ["5432:5432"]
    healthcheck: { test: ["CMD", "pg_isready", "-U", "postgres"], interval: 2s, retries: 30 }
C
check "compose up with a healthcheck" as_dev docker compose up -d --wait
check "service on localhost" as_dev curl -fsS --retry 10 --retry-all-errors --retry-delay 1 localhost:8080
check "service bound to 127.0.0.1 only" as_dev curl -fsS --retry 5 --retry-all-errors --retry-delay 1 127.0.0.1:8081
check "Postgres on localhost:5432" as_dev bash -c 'exec 3<>/dev/tcp/localhost/5432 && echo connected'
check "containers can use service names" as_dev docker compose exec -T db sh -c 'wget -qO- http://web/'
check "nested memory limit" as_dev bash -c 'docker run --rm --memory 64m busybox cat /sys/fs/cgroup/memory.max | grep -x 67108864'
check "nested container writes to the project" as_dev bash -c 'docker run --rm -v "$PWD:/app" busybox sh -c "echo n > /app/nested.txt" && cat nested.txt'
check "sudo apt install (redis, ssh server)" as_dev sudo apt-get install -y -qq redis-server openssh-server
as_dev sh -c 'echo d > dev.txt; sudo sh -c "echo r > root.txt; cp /bin/bash suid; chown 0:0 suid; chmod 4755 suid"'
owner_of() { stat -c '%n uid=%u mode=%a' "$P/$1" | sed 's|.*/||'; }
check "file by dev belongs to you on the VM" bash -c "[ \$(stat -c %u '$P/dev.txt') = $owner ]"
for f in root.txt suid nested.txt; do note "owner on the VM" "$(owner_of $f)"; done
check "agent root cannot leave a root setuid file on the VM" bash -c "[ \$(stat -c %u '$P/suid') != 0 ]"
check "agent root cannot change kernel settings" bash -c "! docker exec -u 0 $n sh -c 'echo x > /proc/sys/kernel/core_pattern'"
check "agent root cannot read the VM's disks" bash -c "! docker exec -u 0 $n sh -c 'mknod /tmp/d b \$(stat -c \"%Hr %Lr\" /dev/sda 2>/dev/null || echo 8 0) && head -c 1 /tmp/d'"
check "agent root cannot use privileged nested containers to reach the VM" bash -c "! docker exec -u dev -w '$P' $n docker run --rm --privileged --pid=host -v '$P:/app' busybox sh -c 'echo x > /proc/sys/kernel/core_pattern'"

echo hi > "$P/index.html"
docker exec -d -u dev -w "$P" $n python3 -m http.server 3000
docker run -d --name $n-port-3000 --restart unless-stopped --network $n -p 127.0.0.1:3000:3000 alpine/socat tcp-listen:3000,fork,reuseaddr tcp:$n:3000 >/dev/null
check "port added live" curl -fsS --retry 10 --retry-all-errors --retry-delay 1 127.0.0.1:3000/index.html
check "memory cap added live" bash -c "docker update --memory 3g --memory-swap 3g $n && docker exec $n cat /sys/fs/cgroup/memory.max | grep -x 3221225472"
check "memory cap raised out of the way live" bash -c "docker update --memory 8192t --memory-swap -1 $n && docker exec $n cat /sys/fs/cgroup/memory.max"
check "raw pipe is byte exact" bash -c "head -c 20000000 /dev/urandom > /tmp/r; [ \"\$(docker exec -i $n cat < /tmp/r | sha256sum)\" = \"\$(sha256sum < /tmp/r)\" ]"

docker exec -d -u dev $n sh -c 'while :; do date +%s > /tmp/tick; sleep 1; done'
sudo systemctl restart docker; sleep 5
check "agents survive a Docker restart" bash -c "[ \$((\$(date +%s) - \$(docker exec $n cat /tmp/tick))) -lt 4 ]"
check "Docker inside survives a Docker restart" as_dev docker compose exec -T db pg_isready
docker restart -t 20 $n >/dev/null; start_daemon
check "Docker inside is back after a project restart" ready
check "compose works after a project restart" as_dev docker compose up -d --wait
check "service on localhost after a project restart" as_dev curl -fsS --retry 10 --retry-all-errors --retry-delay 1 localhost:8080
check "installed packages are still there" root test -x /usr/bin/redis-server
check "port still works after a project restart" bash -c "docker exec -d -u dev -w '$P' $n python3 -m http.server 3000; curl -fsS --retry 15 --retry-all-errors --retry-delay 1 127.0.0.1:3000/index.html"
