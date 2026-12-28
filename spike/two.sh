#!/usr/bin/env bash
# Throwaway: two.sh shared|nft|own. A real 0.2.2 project keeps running while hm gets its own Docker service.
set -uo pipefail
mode="$1" here="$(cd "$(dirname "$0")" && pwd)" T=/tmp/two POOL=10.213.0.0/16 fails=0 results=() phase=setup
OLD="$HOME/ws/old" NEW="$HOME/ws/new"; mkdir -p "$T" "$OLD" "$NEW"; chmod 777 "$OLD"   # the private Docker of 0.2.2 is always user 1000
ND="docker -H unix:///run/hm-docker.sock"
check() { local name="$phase: $1" out rc=0; shift; declare -F "$1" >/dev/null || set -- timeout 90 "$@"; out="$("$@" 2>&1 </dev/null)" || rc=$?
  if [ $rc = 0 ]; then results+=("PASS | $name | $(tail -n1 <<<"$out" | cut -c1-110)")
  else results+=("FAIL | $name | $(tail -n1 <<<"$out" | cut -c1-160)"); fails=$((fails+1)); echo "FAIL $name ($rc)"; tail -n 12 <<<"$out" | cut -c1-300; fi; }
note() { results+=("NOTE | $phase: $*"); }
phase() { phase="$1"; echo "$(date +%s.%N) $1" >> $T/phases; echo "=== $1"; }
finish() { phase end; sleep 3; sudo pkill -f spike/probe.py; sudo journalctl -u hm-docker --no-pager 2>/dev/null > $T/hm-docker.log; sudo journalctl -u docker --no-pager > $T/docker.log
  grep -hE 'level=(error|fatal)' $T/hm-docker.log | cut -c1-260 | sort -u -k8 | tail -n 12
  python3 "$here/summary.py" $T $T/*.probe "$OLD"/*.probe "$NEW"/*.probe | tee $T/summary; cp "$OLD"/*.probe "$NEW"/*.probe $T/ 2>/dev/null
  printf '%s\n' "${results[@]}" | tee $T/results; echo "mode $mode, failed checks: $fails"; [ $fails = 0 ] || exit 1; }
rules() {   # the firewall without counters, order of addresses or handles; container addresses become names
  local c ip s=()
  for c in hm-old hm-old-docker other; do for ip in $(docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}} {{end}}' $c); do s+=(-e "s/\b$ip\b/<$c>/g"); done; done
  s+=(-e "s/$(docker network inspect -f '{{slice .Id 0 12}}' hm-old_default)/<old>/g")
  { sudo iptables-save; sudo ip6tables-save; } | grep -v '^#' | sed -E 's/\[[0-9]+:[0-9]+\]//' | sed "${s[@]}" > "$T/$1.ipt"
  sudo nft list ruleset 2>/dev/null | sed -E 's/counter packets [0-9]+ bytes [0-9]+/counter/' | sed "${s[@]}" > "$T/$1.nft"; }
state() { docker inspect -f '{{.Name}} {{.Id}} {{.State.StartedAt}} {{.State.Running}}' hm-old hm-old-docker other; }
old_web() { docker exec -d hm-old node "$OLD/old.js" "$OLD/old.probe"; sleep 1; }
lan() { sudo ip netns exec lan "$@"; }
old_checks() {
  check "old: published ports answer" bash -c 'curl -fsS -m 3 127.0.0.1:8123 && curl -fsS -m 3 -o /dev/null 127.0.0.1:8124'
  check "old: published port from another machine" sudo ip netns exec lan curl -fsS -m 3 -o /dev/null http://10.98.7.1:8124
  check "old: private Docker, internet from a container in it" docker exec hm-old docker run --rm busybox wget -q -T 5 -O /dev/null http://deb.debian.org/
  check "old: internet from the project" docker exec hm-old curl -fsS -m 5 -o /dev/null https://deb.debian.org/; }
same() { check "old: same containers, never restarted" diff $T/state <(state); }
old_back() {   # after the machine's Docker was restarted
  local i how="its restart policy" ok=
  for i in $(seq 30); do docker exec hm-old docker version >/dev/null 2>&1 && ok=1 && break; sleep 1; done
  [ -n "$ok" ] || { how="hm down and hm up"; docker logs --tail 12 hm-old-docker 2>&1 | cut -c1-250; hm down old; hm up old; }
  note "the old side came back with $how after ${i}s"; old_web
  docker exec hm-old sh -c 'for i in $(seq 20); do docker ps -q | grep -q . && exit; sleep 1; done'; state > $T/state; }
in_new() { $ND exec -u dev -w "$NEW" hm-new "$@"; }
new_checks() {
  check "new: the agent is still running" bash -c "[ \$((\$(date +%s) - \$($ND exec hm-new cat /tmp/tick))) -le 4 ] && $ND inspect -f '{{.State.StartedAt}}' hm-new | grep -xF '$started'"
  check "new: internet and DNS" $ND exec hm-new curl -fsS -m 5 -o /dev/null https://deb.debian.org/
  check "new: internet from a container inside" $ND exec -u dev hm-new docker run --rm busybox wget -q -T 5 -O /dev/null http://deb.debian.org/
  check "new: Postgres on localhost" $ND exec -u dev hm-new bash -c 'exec 3<>/dev/tcp/localhost/5432 && echo connected'
  check "new: relay port from the host" curl -fsS -m 3 -o /dev/null 127.0.0.1:8200; }
blocked() { check "$1" bash -c '! "$@"' _ "${@:2}"; }
apart() {
  local ip; ip="$($ND inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' hm-new)"
  check "new: a second project has internet" $ND exec hm-two wget -q -T 5 -O /dev/null http://deb.debian.org/
  blocked "projects cannot reach each other" $ND exec hm-two wget -q -T 3 -O /dev/null "http://$ip:8200/"
  blocked "old containers cannot reach new ones" docker exec hm-old curl -fsS -m 3 -o /dev/null "http://$ip:8200/"
  blocked "another machine cannot reach new ones directly" sudo ip netns exec lan curl -fsS -m 3 -o /dev/null "http://$ip:8200/"; }
start() { sudo systemctl reset-failed $1.service 2>/dev/null; timeout 90 sudo systemctl ${2:-restart} $1; }

# --- the machine as it is today
if [ $mode = nft ] && ! docker version -f '{{.Server.Version}}' | grep -qE '^(29|[3-9][0-9])'; then
  note "Docker $(docker version -f '{{.Server.Version}}') has no nftables backend; upgraded for this test"
  curl -fsSL https://get.docker.com | sudo sh >$T/upgrade.log 2>&1 || tail -5 $T/upgrade.log
fi
note "Docker $(docker version -f '{{.Server.Version}}'), kernel $(uname -r), $(iptables -V)"
gh release download v0.2.2 -R "$GITHUB_REPOSITORY" -p harness-manager.deb -D $T
sudo apt-get install -y -qq $T/harness-manager.deb >/dev/null; rm $T/harness-manager.deb
cp "$here/old.js" "$OLD/"
{ hm build && hm init "$OLD" --yes --ports 8123; } > $T/hm-old.log 2>&1 || { tail -20 $T/hm-old.log; exit 1; }
docker run -d --name other --restart unless-stopped -p 8124:80 nginx:alpine >/dev/null
docker exec hm-old docker run -d --name nested --restart unless-stopped -v "$OLD:$OLD" busybox sh -c "while :; do t=\$(date +%s); wget -q -T 4 -O /dev/null http://deb.debian.org/ && r=ok || r=fail; echo \$t old-nested-inet \$r >> $OLD/nested.probe; sleep 3; done" >/dev/null
sudo ip netns add lan; sudo ip link add lan0 type veth peer name eth0 netns lan
sudo ip addr add 10.98.7.1/24 dev lan0; sudo ip link set lan0 up
lan ip addr add 10.98.7.2/24 dev eth0; lan ip link set eth0 up; lan ip route add default via 10.98.7.1
old_web
trap finish EXIT
python3 "$here/probe.py" $T/host.probe old-port=http://127.0.0.1:8123/ other-port=http://127.0.0.1:8124/ "other-hostip=http://$(hostname -I | awk '{print $1}'):8124/" new-relay=http://127.0.0.1:8200/ &
lan python3 "$here/probe.py" $T/lan.probe other-lan=http://10.98.7.1:8124/ &
phase only-old; sleep 12; old_checks
phase docker-restart-before; start docker; old_back; sleep 3; old_checks
phase only-old-again; sleep 8; rules before; note "FORWARD $(sudo iptables -S FORWARD | head -1), br_netfilter $(lsmod | grep -c ^br_netfilter)"

# --- hm's own Docker service
phase start-second
sudo useradd -r -U -s /usr/sbin/nologin hm-remap
for f in uid gid; do printf 'hm-remap:1000000:1000\nhm-remap:%s:1\nhm-remap:1001001:64535\n' "$(id -${f:0:1})" | sudo tee -a /etc/sub$f >/dev/null; done
sudo mkdir -p /etc/hm
sudo python3 - "$mode" $POOL <<'P'
import json, sys
mode, pool = sys.argv[1:]
d = {"hosts": ["unix:///run/hm-docker.sock"], "group": "docker", "data-root": "/var/lib/hm-docker", "exec-root": "/run/hm-docker", "pidfile": "/run/hm-docker.pid",
     "containerd-namespace": "hm", "containerd-plugins-namespace": "hm-plugins", "bridge": "hmbr255", "default-address-pools": [{"base": pool.replace("/16", "/17"), "size": 24}],
     "userns-remap": "hm-remap", "live-restore": True, "features": {"containerd-snapshotter": False}}
if mode == "nft": d["firewall-backend"] = "nftables"
if mode == "own": d.update({"iptables": False, "ip6tables": False})
json.dump(d, open("/etc/hm/docker.json", "w"), indent=1)
P
sed "s|@MODE@|$mode|; s|@POOL@|$POOL|; s|@GATEWAY@|10.213.255.1/24|" "$here/hm-fw" | sudo install -m 755 /dev/stdin /usr/local/sbin/hm-fw
sudo tee /etc/systemd/system/hm-docker.service >/dev/null <<U
[Unit]
Description=Docker for harness-manager projects
After=network-online.target containerd.service docker.service
Wants=network-online.target containerd.service
[Service]
Type=notify
ExecStartPre=/usr/local/sbin/hm-fw up
ExecStart=/usr/bin/dockerd --config-file /etc/hm/docker.json --containerd=/run/containerd/containerd.sock
ExecReload=/bin/kill -s HUP \$MAINPID
TimeoutStartSec=0
Restart=always
RestartSec=2
LimitNPROC=infinity
LimitCORE=infinity
TasksMax=infinity
Delegate=yes
KillMode=process
OOMScoreAdjust=-500
[Install]
WantedBy=multi-user.target
U
sudo systemctl daemon-reload; sudo systemctl enable hm-docker 2>/dev/null
check "the settings are valid" sudo dockerd --validate --config-file /etc/hm/docker.json
check "hm's Docker starts" start hm-docker || true
$ND info >/dev/null 2>&1 || { sudo journalctl -u hm-docker --no-pager | tail -30; exit 1; }
sleep 8; rules second; old_checks; same
note "hm's Docker: $($ND info -f '{{.SecurityOptions}} {{.LiveRestoreEnabled}} {{.Driver}}'), memory $(ps -o rss= -p "$(cat /run/hm-docker.pid)") KB"

phase new-side
$ND create --name bin docker:29-dind >/dev/null; mkdir -p /tmp/bin; $ND cp -q bin:/usr/local/bin/. /tmp/bin; $ND cp -q bin:/usr/local/libexec/docker/cli-plugins /tmp/plugins; $ND rm bin >/dev/null
$ND network create -o com.docker.network.bridge.name=hmbr0 hm-new >/dev/null; $ND network create -o com.docker.network.bridge.name=hmbr1 hm-two >/dev/null
$ND run -d --name hm-two --network hm-two busybox sleep infinity >/dev/null
$ND create --name hm-new --hostname new --init --network hm-new -v "$NEW:$NEW" -v hm-new-docker:/var/lib/docker -w "$NEW" \
  --cap-add ALL --security-opt systempaths=unconfined --security-opt seccomp="$here/seccomp.json" --security-opt apparmor=harness-manager \
  --device /dev/net/tun --device /dev/fuse debian:13 sleep infinity >/dev/null
check "new: start a project" $ND start hm-new
check "new: apt and a user" $ND exec -w / hm-new bash -c 'export DEBIAN_FRONTEND=noninteractive; apt-get update -qq && apt-get install -y -qq --no-install-recommends curl ca-certificates python3 iptables procps >/dev/null &&
  groupadd -g 1000 dev && useradd -u 1000 -g dev -m -s /bin/bash dev && groupadd -f docker && usermod -aG docker dev && mkdir -p /usr/local/libexec/docker'
for b in docker dockerd containerd containerd-shim-runc-v2 runc ctr docker-init docker-proxy; do $ND cp -q /tmp/bin/$b hm-new:/usr/local/bin/$b; done
$ND cp -q /tmp/plugins hm-new:/usr/local/libexec/docker/cli-plugins
cat > /tmp/boot.sh <<'B'
mkdir -p /sys/fs/cgroup/init
for i in $(seq 50); do
  xargs -rn1 < /sys/fs/cgroup/cgroup.procs > /sys/fs/cgroup/init/cgroup.procs 2>/dev/null || :
  sed -e 's/ / +/g' -e 's/^/+/' < /sys/fs/cgroup/cgroup.controllers > /sys/fs/cgroup/cgroup.subtree_control && break
done
export container=docker; exec dockerd --group docker >/var/log/dockerd.log 2>&1
B
$ND cp -q /tmp/boot.sh hm-new:/boot.sh; $ND exec -d -w / hm-new bash /boot.sh
for i in $(seq 60); do in_new docker version >/dev/null 2>&1 && break; sleep 1; done
in_new bash -c 'printf "FROM alpine:3\nRUN apk add --no-cache curl && curl --version\n" > Dockerfile'
printf 'services:\n  db:\n    image: postgres:17-alpine\n    environment: { POSTGRES_PASSWORD: x }\n    ports: ["5432:5432"]\n    healthcheck: { test: ["CMD", "pg_isready", "-U", "postgres"], interval: 2s, retries: 30 }\n' > "$NEW/compose.yaml"
check "new: build with network" $ND exec -u dev -w "$NEW" hm-new docker build -q -t t .
check "new: Compose with Postgres" $ND exec -u dev -w "$NEW" hm-new docker compose up -d --wait
$ND exec -d -u dev -w "$NEW" hm-new python3 -m http.server 8200
$ND exec -d -u dev hm-new bash -c "while :; do date +%s > /tmp/tick; sleep 1; done"
$ND exec -d -u dev hm-new bash -c "while :; do t=\$(date +%s); curl -fsS -m 4 -o /dev/null http://deb.debian.org/ && r=ok || r=fail; echo \$t new-inet \$r >> $NEW/new.probe; sleep 2; done"
$ND run -d --name hm-new-port-8200 --network hm-new -p 127.0.0.1:8200:8200 alpine/socat tcp-listen:8200,fork,reuseaddr tcp:hm-new:8200 >/dev/null
started="$($ND inspect -f '{{.State.StartedAt}}' hm-new)"; sleep 3
new_checks; apart; old_checks; same; rules new

phase both-steady; sleep 15
if [ -n "${UPGRADE:-}" ]; then   # Docker's packages get an update while both sides run
  phase docker-upgrade; curl -fsSL https://get.docker.com | sudo sh >$T/upgrade.log 2>&1 || tail -5 $T/upgrade.log
  note "machine's Docker $(docker version -f '{{.Server.Version}}'), hm's Docker still $($ND version -f '{{.Server.Version}}')"
  new_checks; old_back; sleep 3; old_checks; new_checks
  phase upgrade-second; check "restart hm's Docker" start hm-docker; sleep 6; note "hm's Docker now $($ND version -f '{{.Server.Version}}')"; new_checks; apart; old_checks; same
  phase both-upgraded; sleep 10; exit
fi
phase restart-second; check "restart hm's Docker" start hm-docker; sleep 6; new_checks; apart; old_checks; same
phase restart-machine; check "restart the machine's Docker" start docker; new_checks; old_back; sleep 3; old_checks; new_checks; apart
phase steady-again; sleep 10; same

both_down() { sudo systemctl stop hm-docker; sudo systemctl stop docker.socket docker; sleep 2; check "agents run while both are stopped" sudo nsenter -t "$agent" -n curl -fsS -m 5 -o /dev/null http://127.0.0.1:8200/
  note "while both are stopped: names $(sudo nsenter -t "$agent" -n -m -r timeout 6 getent hosts deb.debian.org >/dev/null && echo work || echo do not work), an IP address $(sudo nsenter -t "$agent" -n timeout 4 curl -ksS -o /dev/null https://1.1.1.1/ 2>/dev/null && echo works || echo does not work)"; }
agent="$($ND inspect -f '{{.State.Pid}}' hm-new)"
phase machine-first; both_down; start docker start; check "start hm's Docker" start hm-docker start; old_back; sleep 3; old_checks; new_checks; apart
phase steady-3; sleep 6; same
phase hm-first; both_down
# As after a reboot: no rules yet, and nobody has turned forwarding on.
for t in filter nat raw mangle; do sudo iptables -t $t -F; sudo iptables -t $t -X; done; sudo iptables -P FORWARD ACCEPT; sudo nft delete table ip docker-bridges 2>/dev/null; sudo sysctl -qw net.ipv4.ip_forward=0
check "start hm's Docker" start hm-docker start; sleep 2; new_checks; start docker start; old_back; sleep 3; old_checks; new_checks; apart; note "FORWARD $(sudo iptables -S FORWARD | head -1)"
phase steady-4; sleep 6; same; rules both-end
if [ $mode = own ]; then   # other software, such as Kubernetes, turns this on: bridged packets then pass through iptables as well
  phase br-netfilter; sudo modprobe br_netfilter; note "bridge-nf-call-iptables $(cat /proc/sys/net/bridge/bridge-nf-call-iptables)"; sleep 4; new_checks; apart; old_checks; same
  sudo rmmod br_netfilter   # not modprobe -r: that takes the bridge module along, and every bridge with it
fi

phase remove
check "a container on the default network has internet" $ND run --rm busybox wget -q -T 5 -O /dev/null http://deb.debian.org/
$ND rm -f hm-new hm-two hm-new-port-8200 >/dev/null; $ND network rm hm-new hm-two >/dev/null; $ND volume prune -af >/dev/null
sudo systemctl disable --now hm-docker 2>/dev/null
sudo hm-fw down
[ $mode != nft ] || for f in ip ip6; do sudo nft delete table $f docker-bridges; done
note "mounts to clean up: $(mount | grep -c hm-docker)"; sudo sh -c "umount /run/hm-docker*/netns/* /var/lib/hm-docker/*/overlay2/*/merged" 2>/dev/null; sudo rm -rf /var/lib/hm-docker /run/hm-docker /run/hm-docker.* /etc/hm /etc/systemd/system/hm-docker.service /usr/local/sbin/hm-fw; sudo systemctl daemon-reload
for i in hm hm-plugins; do sudo ctr ns rm $i 2>/dev/null; done; sudo sed -i '/^hm-remap:/d' /etc/subuid /etc/subgid; sudo userdel hm-remap
sleep 6; rules after; old_checks; same
check "iptables-save is as before" diff <(sort $T/before.ipt) <(sort $T/after.ipt)
check "nft list ruleset is as before" diff <(sort $T/before.nft) <(sort $T/after.nft)
check "nothing is left" bash -c '! { ip -br link | grep hmbr; mount | grep hm-docker; pgrep -a "dockerd|containerd-shim|docker-proxy" | grep -E "hm-docker|namespace hm"; ls -d /var/lib/hm-docker /run/hm-docker*; } 2>/dev/null | grep .'
note "containerd namespaces left: $(sudo ctr ns ls -q | xargs), br_netfilter $(lsmod | grep -c ^br_netfilter)"
phase only-old-end; sleep 8; same
