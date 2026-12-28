#!/usr/bin/env bash
# Throwaway: does Docker inside a project work with the seccomp filter on, can a memory
# cap be removed live, and does undoing the Docker changes bring old volumes back?
set -uo pipefail
n=hm-p owner="$(id -u)" group="$(id -g)" fails=0 results=()
here="$(cd "$(dirname "$0")" && pwd)"; P="$HOME/ws/proj"; mkdir -p "$P"
check() { local name="$1" out rc=0; shift; out="$("$@" 2>&1 </dev/null)" || rc=$?
  if [ $rc = 0 ]; then results+=("PASS | $name | $(tail -n1 <<<"$out" | cut -c1-150)")
  else results+=("FAIL | $name | $(tail -n1 <<<"$out" | cut -c1-150)"); fails=$((fails+1)); echo "FAIL $name ($rc)"; tail -n 15 <<<"$out"; fi; }
finish() { docker exec -u 0 $n tail -n 30 /var/log/dockerd.log 2>/dev/null | cut -c1-300; printf '%s\n' "${results[@]}"; echo "failed checks: $fails"; [ "$fails" = 0 ] || exit 1; }
root() { docker exec -u 0 -w / $n "$@"; }
as_dev() { docker exec -u dev -w "$P" $n "$@"; }
sudo install -m 644 "$here/../packaging/apparmor-profile" /etc/apparmor.d/harness-manager
sudo apparmor_parser -r -T -W /etc/apparmor.d/harness-manager
docker run --rm -v before:/v busybox sh -c 'echo precious > /v/f'
sudo cp /etc/docker/daemon.json /tmp/daemon.before 2>/dev/null || echo '{}' > /tmp/daemon.before
sudo useradd -r -U -s /usr/sbin/nologin hm-remap
printf 'hm-remap:1000000:1000\nhm-remap:%s:1\nhm-remap:1001001:64535\n' "$owner" | sudo tee -a /etc/subuid
printf 'hm-remap:1000000:1000\nhm-remap:%s:1\nhm-remap:1001001:64535\n' "$group" | sudo tee -a /etc/subgid
sudo python3 -c '
import json
d=json.load(open("/tmp/daemon.before")); d["live-restore"]=True; d["userns-remap"]="hm-remap"; d.setdefault("features",{})["containerd-snapshotter"]=False
json.dump(d,open("/etc/docker/daemon.json","w"))'
sudo systemctl reset-failed docker.service; sudo systemctl reset-failed docker.service; sudo systemctl restart docker || { sudo journalctl -u docker --no-pager | tail -30; exit 1; }
trap finish EXIT
docker create --name bin docker:29-dind >/dev/null; mkdir -p /tmp/bin; docker cp -q bin:/usr/local/bin/. /tmp/bin; docker cp -q bin:/usr/local/libexec/docker/cli-plugins /tmp/plugins
docker network create $n >/dev/null
docker create --name $n --hostname proj --init --network $n --memory 3g --memory-swap 3g -v "$P:$P" -v $n-docker:/var/lib/docker -w "$P" \
  --cap-add ALL --security-opt systempaths=unconfined --security-opt seccomp="$here/seccomp.json" --security-opt apparmor=harness-manager \
  --device /dev/net/tun --device /dev/fuse debian:13 sleep infinity >/dev/null
check "start a project with the seccomp filter on" docker start $n
check "the filter is active" root grep -x 'Seccomp:.*2' /proc/self/status
check "set it up" root bash -c 'export DEBIAN_FRONTEND=noninteractive; apt-get update -qq && apt-get install -y -qq --no-install-recommends sudo curl ca-certificates python3 iptables procps git >/dev/null &&
  groupadd -g 1000 dev && useradd -u 1000 -g dev -m -s /bin/bash dev && echo "dev ALL=(ALL:ALL) NOPASSWD: ALL" > /etc/sudoers.d/dev && groupadd -f docker && usermod -aG docker dev && mkdir -p /usr/local/libexec/docker'
for b in docker dockerd containerd containerd-shim-runc-v2 runc ctr docker-init docker-proxy; do docker cp -q /tmp/bin/$b $n:/usr/local/bin/$b; done
docker cp -q /tmp/plugins $n:/usr/local/libexec/docker/cli-plugins
cat > /tmp/boot.sh <<'B'
mkdir -p /sys/fs/cgroup/init
for i in $(seq 50); do
  xargs -rn1 < /sys/fs/cgroup/cgroup.procs > /sys/fs/cgroup/init/cgroup.procs 2>/dev/null || :
  sed -e 's/ / +/g' -e 's/^/+/' < /sys/fs/cgroup/cgroup.controllers > /sys/fs/cgroup/cgroup.subtree_control && break
done
export container=docker; exec dockerd --group docker >/var/log/dockerd.log 2>&1
B
docker cp -q /tmp/boot.sh $n:/boot.sh; docker exec -d -u 0 -w / $n bash /boot.sh
ready() { for i in $(seq 60); do as_dev docker version -f '{{.Server.Version}}' 2>/dev/null && return; sleep 1; done; as_dev docker version; return 1; }
check "Docker inside is ready" ready
check "build with network" as_dev bash -c 'printf "FROM alpine:3\nRUN apk add --no-cache curl && curl --version\n" > Dockerfile; docker build -q -t t .'
printf 'services:\n  db:\n    image: postgres:17-alpine\n    environment: { POSTGRES_PASSWORD: x }\n    ports: ["5432:5432"]\n    healthcheck: { test: ["CMD", "pg_isready", "-U", "postgres"], interval: 2s, retries: 30 }\n' > "$P/compose.yaml"
check "compose with Postgres" as_dev docker compose up -d --wait
check "Postgres on localhost" as_dev bash -c 'exec 3<>/dev/tcp/localhost/5432 && echo connected'
check "nested memory limit" as_dev bash -c 'docker run --rm --memory 64m busybox cat /sys/fs/cgroup/memory.max | grep -x 67108864'
total=$(awk '/MemTotal/{printf "%d", $2*1024}' /proc/meminfo) swap=$(awk '/SwapTotal/{printf "%d", $2*1024}' /proc/meminfo)
check "memory cap taken away live" bash -c "docker update --memory $total --memory-swap $((total+swap)) $n && docker exec $n cat /sys/fs/cgroup/memory.max"
docker exec -d -u dev $n sh -c 'while :; do date +%s > /tmp/tick; sleep 1; done'; sudo systemctl reset-failed docker.service; sudo systemctl restart docker; sleep 5
check "agents survive a Docker restart" bash -c "[ \$((\$(date +%s) - \$(docker exec $n cat /tmp/tick))) -le 3 ]"
check "Docker inside survives it too" as_dev docker compose exec -T db pg_isready -U postgres
docker rm -f $n >/dev/null; sudo cp /tmp/daemon.before /etc/docker/daemon.json; sudo systemctl reset-failed docker.service; sudo systemctl restart docker
check "undo brings the old volume back" bash -c "docker run --rm -v before:/v busybox cat /v/f | grep -x precious"
