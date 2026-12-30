#!/usr/bin/env bash
# Tests the packaged hm on real Docker. Use a throwaway machine: it adds hm's Docker
# service, and makes and removes projects. Build the package first.
#   packaging/it.sh core|isolated|backup|git|agents [isolated]|agents_restart|qwen
#   packaging/it.sh window [BASE] | bases BASE... | side [WORD...] | move [WORD...]
# Every check is recorded and none stops the others. One failure fails the run.
set -uo pipefail
cd "$(dirname "$0")/.."
repo="$PWD" section="${1:-}"; shift || true
[ -n "${CI:-}${HM_THROWAWAY:-}" ] || { echo "This sets hm up and removes projects. On a machine you can throw away: HM_THROWAWAY=1 $0 $section" >&2; exit 1; }
t="$(mktemp -d)"; chmod 755 "$t"
results=() finished=
export DOCKER_HOST=unix:///run/hm-docker.sock   # for the docker commands in here. hm itself does not need it
init_msg='{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":1,"clientCapabilities":{}}}'

# --- recording
record() {   # PASS|FAIL NAME LAST-LINE
  results+=("$1 | $2 | $(tail -n 1 <<<"$3" | tr '|' '/' | cut -c1-150)"); echo "$1 $2"
  if [ "$1" = FAIL ]; then tail -n 40 <<<"$3" | sed 's/^/    /'; fi
}
check() {   # NAME COMMAND...: must exit 0
  local name="$1" out; shift
  if out="$("$@" 2>&1 </dev/null)"; then record PASS "$name" "$out"; else record FAIL "$name" "exit code $?
$out"; fi
}
same() {    # NAME WANTED COMMAND...: must print exactly this and exit 0
  local name="$1" want="$2" out rc=0; shift 2
  out="$("$@" 2>"$t/err" </dev/null)" || rc=$?
  if [ $rc = 0 ] && [ "$out" = "$want" ]; then record PASS "$name" "$out"
  else record FAIL "$name" "$(cat "$t/err")
exit code $rc, wanted: $want
got: $out"; fi
}
refuses() {   # NAME TEXT COMMAND...: must fail AND say TEXT, so that a typo here cannot pass
  local name="$1" text="$2" out rc=0; shift 2
  out="$("$@" 2>&1 </dev/null)" || rc=$?
  if [ $rc != 0 ] && grep -qiE -- "$text" <<<"$out"; then record PASS "$name" "$out"
  else record FAIL "$name" "exit code $rc, and the output should say: $text
$out"; fi
}
note() { results+=("INFO | $1 | $2"); echo "INFO $1: $2"; }
finish() {
  local rc=$?
  [ -n "$finished" ] || record FAIL "the script reached its end" "it stopped early with exit code $rc"
  echo; printf '%s\n' "${results[@]}"
  { echo "### $section $* on $(. /etc/os-release; echo "$PRETTY_NAME")"; echo; echo "| Result | Check | Last line |"; echo "|---|---|---|"
    printf '%s\n' "${results[@]}" | sed 's/^/| /; s/$/ |/'; } >> "${GITHUB_STEP_SUMMARY:-/dev/null}"
  sudo dmesg 2>/dev/null | grep -i 'apparmor="DENIED"' | tail -n 15
  if printf '%s\n' "${results[@]}" | grep '^FAIL' >/dev/null; then echo "FAILED"; exit 1; fi
  echo "all checks passed"; exit 0
}
trap 'finish "$@"' EXIT

# --- helpers
# Fedora has other packages. There, fedora-vm.sh brings dist/test, the made-up releases of install-test.sh.
pkg=deb; if command -v dnf >/dev/null; then pkg=rpm; fi
add_package() { if [ $pkg = rpm ]; then sudo dnf install -y -q "$1"; else sudo apt-get install -y -qq --allow-downgrades "$1"; fi; }   # FILE
remove_package() { if [ $pkg = rpm ]; then sudo dnf remove -y -q harness-manager; else sudo apt-get remove -y -qq harness-manager; fi; }
put_package() {   # FILE, also when that number is installed
  if [ $pkg = deb ]; then sudo dpkg -i "$1" >/dev/null; return; fi
  # A package of 0.3 refuses to replace a 0.2 whose new projects run. Before a release, this 0.3 still has a number of 0.2, so leave that check out.
  local but=; if older "$(rpm -q --qf '%{VERSION}' harness-manager)" 0.3.0; then but=--notriggerprein; fi
  sudo rpm -U --quiet --nosignature --replacepkgs --oldpackage $but "$1"
}
made_up() {   # NAME VERSION KIND [WORD]: a later hm, as $t/NAME.deb or .rpm. See made-up.sh
  if [ $pkg = rpm ]; then cp "dist/test/$1/harness-manager.rpm" "$t/$1.rpm"; return; fi
  rm -rf "$t/unpacked"; dpkg-deb -R ./dist/harness-manager_*.deb "$t/unpacked"; sed -i "s/^Version: .*/Version: $2/" "$t/unpacked/DEBIAN/control"
  (cd "$t/unpacked/usr/share/harness-manager" && "$repo/packaging/made-up.sh" "${@:2}") && dpkg-deb --root-owner-group -b "$t/unpacked" "$t/$1.deb"
}
older() { [ "$1" != "$2" ] && [ "$(printf '%s\n' "$1" "$2" | sort -V | sed -n 1p)" = "$1" ]; }
retry() { local i; for i in $(seq "$1"); do "${@:2}" >/dev/null 2>&1 && return; sleep 1; done; "${@:2}"; }   # SECONDS COMMAND...
web() { curl -fsS --max-time 5 --retry 15 --retry-all-errors --retry-delay 1 "$@"; }
facts() { docker inspect -f "$2" "hm-$1"; }        # PROJECT FORMAT
root_in() { docker exec -u 0 -w / "hm-$1" "${@:2}"; }   # what an agent with sudo can do
docker_ready() { retry 90 hm run "$1" -- docker version; }
restart_docker() {   # hm's own. systemd refuses after three starts in a minute, unless its count is reset
  sudo systemctl reset-failed hm-docker 2>/dev/null; sudo systemctl restart hm-docker; retry 60 docker version
}
again() { hm stop "$1" --yes && hm run "$1" -- true; }   # PROJECT
mounts() { facts "$1" '{{range .Mounts}}{{println .Type .RW .Destination}}{{end}}' | grep . | sort; }
acp() {     # PROJECT TOOL: only JSON may come out
  local out; out="$( (echo "$init_msg"; sleep 25) | timeout 90 hm acp "$1" "$2" 2>"$t/acp-$2.err")"
  if grep '"protocolVersion":1' <<<"$out" >/dev/null && ! grep -v '^{' <<<"$out"; then echo "answered"; return; fi
  echo "stdout: $out"; echo "stderr: $(tail -n 20 "$t/acp-$2.err")"; return 1
}
hm_msg() {   # PROJECT: its unit tests with the one in the project, which finds sessions by what Docker shows a project of itself
  docker cp -q tests/test_hm_msg.py "hm-$1:/tmp/"; check "hm-msg in $1" hm run "$1" -- env HM_MSG=/opt/hm/hm-msg python3 -W ignore /tmp/test_hm_msg.py
}
bridge_ip() { ip="$(env -u DOCKER_HOST docker network inspect bridge -f '{{(index .IPAM.Config 0).Gateway}}')"; }
install_hm() {
  check "install the package" add_package ./dist/harness-manager[-_]*."$pkg"
  check "hm setup" hm setup --yes
  # Here once with all of its output, and not hidden in the first hm init. Codeberg, where fj comes from, has outages.
  hm update tools > "$t/log" 2>&1 || { cat "$t/log"; echo "::warning::not every shared tool could be installed, see above"; }
  check "the shared tools are installed" bash -c "hm --version --verbose > '$t/log' && cat '$t/log' && grep '^claude .*[0-9]' '$t/log' && ! grep -v '^fj ' '$t/log' | grep 'not installed'"
  note docker "$(docker version -f '{{.Server.Version}}'), $(docker info -f '{{.Driver}} {{.SecurityOptions}}'), kernel $(uname -r)"
  check "Docker runs containers in a user namespace" bash -c "docker info -f '{{.SecurityOptions}}' | grep name=userns"
}

[ "${BASH_SOURCE[0]}" = "$0" ] || return 0   # packaging/break-out.sh uses only what is above

from_0_3_0() {   # its firewall rules opened this machine to projects on Fedora, and nothing put them back. An update of hm is enough
  local base=https://github.com/B00M3000/harness-manager/releases/download/v0.3.0 gateway n last
  fw() { sudo /usr/share/harness-manager/hm-fw "$@"; }
  open() { docker exec before python3 -c "import socket; socket.create_connection(('$gateway', $1), timeout=5); print('open')"; }
  released() { (cd "$t" && curl -fsSLO --retry 5 "$base/harness-manager.$pkg" -O "$base/SHA256SUMS" && sed 's/^# //' SHA256SUMS | grep "  harness-manager.$pkg$" | sha256sum --check); }
  check "get hm 0.3.0" released; check "install it" add_package "$t/harness-manager.$pkg"
  check "hm setup of 0.3.0" hm setup --yes
  # Something that runs in hm's Docker on a bridge as projects have, with an open connection to a service of this machine.
  mkdir -m 777 "$t/w"; cp packaging/side-by-side.py "$t/w/"; python3 packaging/side-by-side.py serve 7010 >/dev/null 2>&1 & n=$!
  docker network create -o com.docker.network.bridge.name=hmbr100 before >/dev/null
  gateway="$(docker network inspect before -f '{{(index .IPAM.Config 0).Gateway}}')"
  docker run -d --name before --network before -v "$t/w:/w" python:3-alpine python3 /w/side-by-side.py hold /w/hold.probe open "$gateway" 7010 >/dev/null
  check "a connection to this machine" retry 15 grep ' ok$' "$t/w/hold.probe"
  last="$(systemctl show hm-docker -p MainPID) $(docker inspect -f '{{.State.StartedAt}}' before)"
  check "the new package" put_package ./dist/harness-manager[-_]*."$pkg"
  check "its firewall rules hold, without hm setup" retry 15 fw check
  check "and something puts them back" systemctl is-active hm-fw
  if [ $pkg = rpm ]; then refuses "projects reach no service of this machine any more" "refused|unreachable" open 7010; else same "as before, projects reach services of this machine" open open 7010; fi
  sleep 3
  check "the open connection goes on" bash -c "! grep fail '$t/w/hold.probe' && [ \$((\$(date +%s) - \$(tail -n 1 '$t/w/hold.probe' | cut -d. -f1))) -lt 3 ]"
  same "nothing restarted" "$last" bash -c "echo \"\$(systemctl show hm-docker -p MainPID) \$(docker inspect -f '{{.State.StartedAt}}' before)\""
  check "hm setup --check" hm setup --check
  same "this is not news" 0 bash -c "hm ls 2>&1 | grep -c firewall || true"
  # And back. 0.3.0 does not have the service that puts rules back.
  check "back to 0.3.0" put_package "$t/harness-manager.$pkg"
  same "that ends the service" "inactive gone" bash -c "echo \"\$(systemctl is-active hm-fw) \$(ls /usr/lib/systemd/system/hm-fw.service 2>/dev/null || echo gone)\""
  check "its own firewall rules are complete" fw check
  if [ $pkg = rpm ]; then   # now as after a restart of the machine: firewalld has read the zone of 0.3.0, and there is a port of the owner in it
    sudo firewall-cmd -q --permanent --delete-zone=hm-projects; fw up; sudo firewall-cmd -q --reload
    sudo firewall-cmd -q --permanent --zone=hm-projects --add-port=7011/tcp; sudo firewall-cmd -q --reload
    same "0.3.0 lets projects reach services of this machine" open open 7010
  fi
  check "the new package again" put_package ./dist/harness-manager[-_]*."$pkg"
  check "its rules too" retry 15 fw check
  if [ $pkg = rpm ]; then
    refuses "it closes a zone that firewalld uses already" "refused|unreachable" open 7010
    check "and keeps the port of the owner" sudo firewall-cmd --zone=hm-projects --query-port=7011/tcp
    check "also in the file" sudo firewall-cmd --permanent --zone=hm-projects --query-port=7011/tcp
  fi
  same "nothing restarted at all" "$last" bash -c "echo \"\$(systemctl show hm-docker -p MainPID) \$(docker inspect -f '{{.State.StartedAt}}' before)\""
  docker rm -f before >/dev/null; docker network rm before >/dev/null; kill "$n"
}
backends() {   # hm-fw with both kinds of iptables, in a network of its own. This machine and its Dockers do not notice
  local kind name; [ $pkg = deb ] || return 0   # Fedora has only one kind
  for kind in nft legacy; do
    mkdir "$t/$kind"; for name in iptables iptables-save iptables-restore; do ln -s "$(command -v "${name/iptables/iptables-$kind}")" "$t/$kind/$name"; done
    ln -s /bin/true "$t/$kind/systemctl"   # "down" would stop the real service
    sudo unshare -n "$t/$kind/iptables" -S >/dev/null 2>&1 || { note "iptables-$kind" "this kernel does not have it"; continue; }
    check "the firewall rules with iptables-$kind" sudo unshare -n env PATH="$t/$kind:$PATH" bash -xeuc '
      fw=/usr/share/harness-manager/hm-fw; rules() { iptables-save | grep -v "^[#:]"; }
      iptables --version | grep "$1"; iptables -A FORWARD -s 192.0.2.9 -j ACCEPT; iptables -t nat -A POSTROUTING -s 192.0.2.0/24 -j MASQUERADE
      $fw up; $fw check; good="$(rules)"
      for _ in 1 2 3; do
        iptables -F HM-FORWARD; iptables -D DOCKER-USER -j HM-FORWARD; iptables -t nat -D POSTROUTING -s "$(sed -n s/HM_NET=//p /etc/hm/net).0.0/16" ! -o hmbr+ -j MASQUERADE
        if $fw check; then exit 1; fi
        $fw own; $fw check; diff <(echo "$good") <(rules)
      done
      iptables -F; $fw own; $fw check
      iptables-save > "$2"; iptables-restore --noflush < "$2"; $fw down   # now some are there twice
      if rules | grep -E "hmbr|HM-"; then exit 1; fi
      rules | grep 192.0.2.0' _ "${kind/nft/nf_tables}" "$t/$kind/saved"
  done
}
flushed() {   # another program empties the firewall, and nobody runs hm
  local n; n="$(facts proj '{{.State.StartedAt}}')"
  sudo iptables -F; sudo iptables -t nat -F
  refuses "hm's rules are gone" "nothing leads to the chain HM-FORWARD" sudo /usr/share/harness-manager/hm-fw check
  check "they come back by themselves" retry 45 sudo /usr/share/harness-manager/hm-fw check
  check "and so does the internet" hm run proj -- curl -fsS -m 10 --retry 3 --retry-all-errors -o /dev/null https://deb.debian.org/
  same "also in Docker inside" ok hm run proj -- docker run --rm busybox sh -c 'wget -q -T 10 -O /dev/null http://deb.debian.org/ && echo ok'
  same "nothing restarted" "$n" facts proj '{{.State.StartedAt}}'
  check "hm ls says it, and what the machine's Docker may need" bash -c "hm ls 2>&1 >/dev/null | tee /dev/stderr | tr '\n' ' ' | grep 'hm has put them back, and nothing restarted.*sudo systemctl restart docker'"
  same "once" "" bash -c "hm ls 2>&1 >/dev/null"
  check "hm setup --check still knows" bash -c "hm setup --check | grep 'another program removed firewall rules of hm'"
  sudo systemctl restart docker   # its own rules, which hm does not touch
}

core() {
  local P="$HOME/priv/ws/proj" b n n2; mkdir -p "$P"; chmod 750 "$HOME/priv"
  sudo sysctl -q fs.inotify.max_user_instances=128
  echo "== a machine with hm 0.3.0"; from_0_3_0
  install_hm
  # The package only raises it. A system file with a higher number wins, as on GitHub's Ubuntu 26.04.
  note "file watcher limit is set in" "$(grep -rs '^[^#]*max_user_instances' /etc/sysctl.conf /etc/sysctl.d /run/sysctl.d /usr/lib/sysctl.d | tr '\n' ' ')"
  check "file watcher limit was raised" bash -c 'n="$(cat /proc/sys/fs/inotify/max_user_instances)"; echo "$n"; [ "$n" -ge 1024 ]'
  check "hm setup again changes nothing" hm setup --yes

  echo "== init"
  refuses "bad image name" image hm init "$t/x" --yes --image 'bad;image'
  refuses "bad package name" package hm init "$t/x" --yes --packages 'a;id'
  refuses "home folder" folder hm init "$HOME" --yes
  refuses "login in a repository address" address hm init "$t/x" --yes --repo https://u:p@h.example/r
  refuses "an image that does not exist" "nothing was changed" hm init "$t/x" --yes --image hm-no-such-image:1
  refuses "missing token" token hm init "$t/x" --yes --git-host gitea --git-url https://g.example
  check "refused init left nothing behind" test ! -e "$t/x"
  check "hm init" hm init "$P" --yes --name proj --packages redis-server --ports 3456 --git-name T --git-email t@example.com
  refuses "same name again" proj hm init "$t/y" --yes --name proj
  refuses "a project in another one" "inside the project" hm init "$P/sub" --yes --name sub
  refuses "a folder of the machine" "belongs to this machine" hm init /tmp --yes --name tmp
  check "Docker inside is ready" docker_ready proj
  same "commit identity" t@example.com hm run proj -- git config --global user.email
  same "1 GB of shared memory" 1048576 hm run proj -- sh -c "df -k /dev/shm | awk 'NR==2{print \$2}'"
  check "hm ls: since when, and its Docker is ready" retry 60 bash -c "hm ls | grep -E '(^|[^a-z])proj +running \\([a-z0-9 ]+\\) +ready '"
  same "the list for scripts" "proj running True" bash -c "hm ls --json | python3 -c 'import json, sys; [p] = json.load(sys.stdin); print(p[\"name\"], p[\"state\"], p[\"docker\"])'"
  check "hm setup --check" hm setup --check

  echo "== Docker inside"
  check "storage driver" hm run proj -- docker info -f '{{.Driver}} cgroup={{.CgroupVersion}}'
  printf 'FROM alpine:3\nRUN apk add --no-cache curl && curl --version\n' > "$P/Dockerfile"
  check "build with network" hm run proj -- docker build -q -t t .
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
  inner_web() { hm run proj -- curl -fsS --retry 15 --retry-all-errors --retry-delay 1 "$1"; }
  check "compose up with a healthcheck" hm run proj -- docker compose up -d --wait
  same "service on localhost" hello inner_web localhost:8080
  same "service bound to 127.0.0.1 only" hello inner_web 127.0.0.1:8081
  same "Postgres on localhost:5432" connected hm run proj -- bash -c 'exec 3<>/dev/tcp/localhost/5432 && echo connected'
  same "containers can use service names" hello hm run proj -- docker compose exec -T db wget -qO- http://web/
  # With Docker's usual addresses, the Docker inside would take the one that the machine has.
  bridge_ip; mkdir "$t/www"; echo "from the machine" > "$t/www/index.html"
  (cd "$t/www" && exec python3 -m http.server 3999 --bind "$ip") >/dev/null 2>&1 & n=$!
  if [ $pkg = rpm ]; then   # firewalld hides it from your network, and so from projects
    same "it listens" "from the machine" web "http://$ip:3999/"
    refuses "a project does not reach it" "refused|connect to $ip" hm run proj -- curl -sS -m 5 "http://$ip:3999/"
    check "what the README says to do" bash -ec "$(grep -m 1 'zone=hm-projects --add-port' README.md | sed 's/5432/3999/')"
  fi
  same "a server of the machine, at $ip" "from the machine" hm run proj -- curl -fsS --retry 15 --retry-all-errors --retry-delay 1 "http://$ip:3999/"
  kill "$n"
  # One limit for a project and its Docker together: what runs in a container in it counts too. hm 0.2 had 2048.
  same "16384 processes and threads" 16384 hm run proj -- cat /sys/fs/cgroup/pids.max
  check "3000 processes in a container in it" hm run proj -- docker run -d --rm --name crowd busybox sh -c 'i=0; while [ $i -lt 3000 ]; do sleep 300 & i=$((i+1)); done; wait'
  check "count in the project" retry 60 bash -c 'n="$(docker exec hm-proj cat /sys/fs/cgroup/pids.current)"; echo "$n"; [ "$n" -gt 3000 ]'
  check "and end with that container" hm run proj -- docker rm -f crowd
  same "nested memory limit" 67108864 hm run proj -- docker run --rm --memory 64m busybox cat /sys/fs/cgroup/memory.max
  same "nested container writes to the project" n hm run proj -- sh -c 'docker run --rm -v "$PWD:/app" busybox sh -c "echo n > /app/nested.txt" && cat nested.txt'
  # Without the project's own /sys it does not start. The documents say so.
  note "plain docker run --privileged" "$(hm run proj -- docker run --rm --privileged busybox echo starts 2>&1 </dev/null | grep -oE 'error mounting.*|^starts$' | cut -c1-120)"
  same "docker run --privileged with -v /sys:/sys" starts hm run proj -- docker run --rm --privileged -v /sys:/sys busybox echo starts
  mkdir "$P/priv"; printf 'services:\n  p: { image: busybox, privileged: true, volumes: ["/sys:/sys"], command: echo starts }\n' > "$P/priv/compose.yaml"
  check "the same in a Compose file" bash -c "cd '$P/priv' && hm run -- docker compose up --exit-code-from p | grep starts"

  echo "== sudo, files, folders"
  check "sudo apt install" hm run proj -- sh -c 'sudo apt-get update -qq && sudo apt-get install -y -qq openssh-server'
  check "write as dev" hm run proj -- sh -c 'echo d > dev.txt; mkdir -p a/b; echo keep > ~/marker'
  same "files made by an agent are yours" "$(id -u):$(id -g)" stat -c %u:%g "$P/dev.txt"
  same "hm run keeps the subfolder" "$P/a/b" bash -c "cd '$P/a/b' && hm run -- pwd"
  check "a folder stands for its project, as in 0.2" hm enter "$P" -- true
  refuses "hm run outside a project" project bash -c "cd / && hm run -- true"
  same "hm run returns the exit code" 7 bash -c "hm run proj -- sh -c 'exit 7'; echo \$?"
  check "bytes pass through unchanged" bash -c "head -c 20000000 /dev/urandom > '$t/r'; [ \"\$(hm run proj -- cat < '$t/r' | sha256sum)\" = \"\$(sha256sum < '$t/r')\" ]"

  echo "== tools and accounts"
  for b in claude qwen agy; do check "hm run $b without a terminal" bash -c "hm run --new proj $b --version | grep '[0-9]'"; done
  refuses "hm run returns the tool's exit code" option hm run proj claude --no-such-option
  refuses "a mistyped account is not created" new hm run proj claude@typo --version
  for b in one two; do check "new account claude@$b" hm run --new proj claude@$b --version; done
  # All at the same time. Both Claude accounts have to be running together.
  for b in claude@one claude@two qwen agy; do (acp proj "$b" > "$t/out-$b"; echo $? > "$t/rc-$b") & done
  sleep 15
  check "two accounts run at once" root_in proj sh -c '
    n=0; for a in one two; do grep -lzx "CLAUDE_CONFIG_DIR=/home/dev/.accounts/claude/$a" /proc/[0-9]*/environ 2>/dev/null | grep . && n=$((n+1)); done; [ $n = 2 ]'
  # It runs with another HOME, where Git would not find its settings.
  check "Antigravity finds the Git logins" root_in proj sh -c '
    for p in $(grep -lzx "HOME=/home/dev/.accounts/agy/default" /proc/[0-9]*/environ 2>/dev/null); do grep -zx "GIT_CONFIG_GLOBAL=/home/dev/.config/git/config" $p && exit; done; exit 1'
  wait
  for b in claude@one claude@two qwen agy; do check "ACP initialize: $b" bash -c "cat '$t/out-$b'; exit \$(cat '$t/rc-$b')"; done
  hm_msg proj
  same "account folders are private" 700 stat -c %a "$HOME/.local/share/harness-manager/accounts/claude/one"
  check "hm account ls" bash -c "hm account ls | grep claude@two"
  echo '{"claudeAiOauth":{"accessToken":"stand-in"}}' > "$HOME/.local/share/harness-manager/accounts/claude/one/.credentials.json"

  echo "== ports, memory: nothing restarts"
  n="$(facts proj '{{.State.StartedAt}}')"
  echo hi > "$P/index.html"
  serve() { docker exec -d -u dev -w "$P" hm-proj python3 -m http.server "$1" --bind 127.0.0.1; }
  serve 3000; serve 3456
  check "open a port" hm set proj port+=3000
  same "a server that listens only on 127.0.0.1" hi web 127.0.0.1:3000/index.html
  same "port given to hm init" hi web 127.0.0.1:3456/index.html
  check "open only on this machine" bash -c "docker port hm-proj-port-3000 | grep '127.0.0.1:3000\$'"
  refuses "a port that a project has" "belongs to the project proj" hm set proj port+=3000:5000
  python3 -m http.server 3998 --bind 127.0.0.1 >/dev/null 2>&1 & n2=$!; retry 10 curl -fs 127.0.0.1:3998 >/dev/null
  refuses "a port that another program has" "port 3998 of this machine is in use" hm set proj port+=3998:5000
  kill "$n2"
  check "another port of this machine, in one line" hm set proj port-=3000 port+=3002:3000
  same "the server on its new port" hi web 127.0.0.1:3002/index.html
  check "and back" hm set proj port-=3000 port+=3000
  check "close a port" hm set proj port-=3456
  refuses "a removed port is closed" "connect|refused" curl -sS --max-time 5 127.0.0.1:3456
  cap() { root_in proj cat /sys/fs/cgroup/memory.max; }
  refuses "less memory than it uses asks first" "nothing was changed" hm set proj memory=8m
  check "memory 3g" hm set proj memory=3g
  same "memory cap" 3221225472 cap
  check "memory none" hm set proj memory=none
  check "no cap below the machine's memory" bash -c "m=\$(docker exec hm-proj cat /sys/fs/cgroup/memory.max); echo \$m; [ \$m = max ] || [ \$m -ge \$((\$(docker info -f '{{.MemTotal}}') - 4096)) ]"
  check "hm update tools" hm update tools gh
  full() { hm ls proj > "$t/full" && cat "$t/full" && for w in 'running: .*db' '127.0.0.1:3000 -> 3000' 'claude@one' 'in use'; do grep -E "$w" "$t/full" >/dev/null || { echo "missing: $w"; return 1; }; done; }
  check "one project in full" full
  same "nothing restarted" "$n" facts proj '{{.State.StartedAt}}'

  echo "== another program empties the firewall"; backends; flushed

  echo "== stop, restart, Docker restarts"
  refuses "hm stop asks, and no terminal means no" "nothing was changed" hm stop proj
  same "still running" true facts proj '{{.State.Running}}'
  docker exec -d -u dev hm-proj sh -c 'while :; do date +%s > /tmp/tick; sleep 1; done'
  restart_docker; sleep 3
  check "agents survive a Docker restart" bash -c "[ \$((\$(date +%s) - \$(docker exec hm-proj cat /tmp/tick))) -lt 4 ]"
  check "Docker inside survives a Docker restart" hm run proj -- docker compose exec -T db pg_isready
  check "stop and start" again proj
  check "Docker inside is back" docker_ready proj
  check "compose works after a restart" hm run proj -- docker compose up -d --wait
  same "service on localhost after a restart" hello inner_web localhost:8080
  check "installed packages are still there" hm run proj -- sh -c 'command -v redis-server && test -x /usr/sbin/sshd'
  serve 3000
  same "port works after a restart" hi web 127.0.0.1:3000/index.html

  echo "== the container is removed by hand"
  docker rm -f hm-proj >/dev/null
  check "it is made again" hm run proj -- true
  check "Docker inside is back again" docker_ready proj
  check "packages from hm init" hm run proj -- sh -c 'command -v redis-server'
  check "packages from sudo apt install" hm run proj -- test -x /usr/sbin/sshd
  same "home folder" keep hm run proj -- sh -c 'cat ~/marker'
  check "harness login" hm run proj -- grep stand-in /home/dev/.accounts/claude/one/.credentials.json
  same "commit identity is still there" t@example.com hm run proj -- git config --global user.email
  check "images inside Docker" hm run proj -- docker image inspect t
  serve 3000
  same "port works again" hi web 127.0.0.1:3000/index.html

  echo "== what people see"
  # Projects, and never the names of containers or Docker's own messages.
  no_containers() {
    { hm ls; hm ls proj; hm set proj; hm set proj port+=3999; hm set proj port-=3999; hm account ls; hm setup --check; hm stop proj; hm stop proj --yes
      hm ls; hm ls proj; hm run proj -- true; hm run nope -- true; hm set proj port+=3000:1; hm rm proj; hm --help; } > "$t/seen" 2>&1 </dev/null
    ! grep -nE 'hm-proj|[Cc]ontainer|daemon' "$t/seen"
  }
  check "no container names" no_containers
  same "Tab knows the projects" proj hm __complete "hm stop pr"
  same "Tab knows the accounts" claude@two hm __complete "hm run proj claude@t"

  keeps_data

  versions   # from here on, a later hm is installed, and proj still has the first one

  echo "== stop, start, rm"
  check "hm stop" hm stop proj --yes
  same "stopped" false facts proj '{{.State.Running}}'
  same "hm run starts it" up hm run proj -- echo up
  same "with the same process limit" 16384 hm run proj -- cat /sys/fs/cgroup/pids.max
  # At the limit, its Docker cannot go around it. A low one, so this needs no 16384 processes, and here, because nothing after it needs that Docker.
  check "Docker inside is ready" docker_ready proj
  docker update --pids-limit $(($(docker exec hm-proj cat /sys/fs/cgroup/pids.current) + 200)) hm-proj >/dev/null
  refuses "the limit holds for a container in it" "can't fork|temporarily unavailable" hm run proj -- docker run --rm busybox sh -c 'i=0; while [ $i -lt 1000 ]; do sleep 60 & i=$((i+1)); done; echo all of them'
  refuses "hm rm asks" "nothing was changed" hm rm proj
  check "hm rm" hm rm proj --yes
  check "hm rm keeps your folder" test -f "$P/dev.txt"
  check "hm rm keeps shared accounts" test -f "$HOME/.local/share/harness-manager/accounts/claude/one/.credentials.json"
  same "hm rm removes the rest" "" sh -c "docker ps -aq --filter label=hm.project=proj; docker volume ls -q --filter label=hm.project=proj; docker network ls -q --filter label=hm.project=proj"
}

keeps_data() {   # part of core: a moved folder, a lost settings file, a cut-off setup, a job in a window. No advice of hm may cost a database
  local K="$HOME/priv/ws/keep" n old
  echo "== what hm says must keep every database"; make_term
  said() { "$@" 2>&1 </dev/null | sed -n 's/^    //p'; }   # the commands in what hm says
  data() { same "$1: its data is there" "keep rows" hm run keep -- sh -c 'echo "$(cat ~/marker) $(docker run --rm -v data:/d busybox cat /d/db)"'; }
  # The setup goes on in the project when its hm is killed, and apt-get works for one at a time. Java takes long enough for that
  setsid hm init "$K-cut" --yes --name cut --no-docker --packages default-jdk-headless > "$t/cut" 2>&1 & n=$!
  check "a setup runs" retry 300 bash -c 'docker exec hm-cut sh -c "cat /proc/[0-9]*/cmdline" | tr "\0" " " | grep "bash /opt/hm/setup.sh" >/dev/null'
  sleep 2; kill -9 -- "-$n"
  check "the next command waits for a setup that was cut off" bash -c "hm run cut -- true 2>&1 | tee /dev/stderr | grep 'cut off is still running. Waiting for it'"
  check "and then the project is complete" hm run cut -- sh -c 'command -v java && command -v tmux'; check "hm rm" hm rm cut --yes
  check "hm init" hm init "$K" --yes --name keep --ports 3998 --git-name T --git-email t@example.com
  check "Docker inside is ready" docker_ready keep
  check "a volume with data" hm run keep -- sh -c 'echo keep > ~/marker; echo one > which; docker run --rm -v data:/d busybox sh -c "echo rows > /d/db"; docker run -d --name db --restart unless-stopped -v data:/d busybox sleep 1000000'

  check "a job in a window" term 100x30 "hm window keep" 'wait=c Claude' send=s 'wait=\$' 'send=sleep 4000\r' 'wait=sleep 4000'
  refuses "hm stop names it" "cut off by this: bash, sleep" hm stop keep
  refuses "and what runs in its Docker" "in its Docker: db" hm stop keep
  (sleep 8; hm stop keep --yes) >/dev/null 2>&1 &
  check "a stop from elsewhere says why the windows closed" term 100x30 "sh -c 'hm window keep; echo code-\$?; sleep 1'" 'wait=sleep 4000' 'wait=closed because it stopped' 'wait=code-137'
  wait $!

  check "it runs" hm run keep -- true
  mv "$K" "$K-old"; mkdir "$K"; echo two > "$K/which"
  same "a folder that was moved while it ran" one hm run keep -- cat which
  check "hm run says so" bash -c "hm run keep -- true 2>&1 | grep 'still works in $K-old, .* hm stop keep, then hm enter keep'"
  check "hm ls says so" bash -c "hm ls keep 2>&1 | grep 'still works in $K-old'"
  check "hm stop" hm stop keep --yes
  same "then it has the new one, and hm says nothing" two bash -c "hm run keep -- true >/dev/null 2>&1; hm run keep -- cat which 2>&1"
  rm -r "$K"; mkdir "$K"
  check "a folder that was deleted while it ran, and made again" bash -c "hm run keep -- true 2>&1 | grep 'works in the folder that was deleted while it ran.* hm stop keep'"
  check "hm stop" hm stop keep --yes; rmdir "$K"
  refuses "a folder with another name" "mv NEW-FOLDER $K" hm run keep -- true
  check "the way that hm names" bash -ec "$(said hm run keep -- true | sed -n "s#NEW-FOLDER#$K-old#; /mount --bind/p")"
  same "it works with that" one hm run keep -- cat which; data "in another place"
  check "hm stop" hm stop keep --yes; sudo umount "$K"; rmdir "$K"
  mkdir "$t/big"; mv "$K-old" "$t/big/keep"; ln -s "$t/big/keep" "$K"
  refuses "a link to another place" "is a link to $t/big/keep" hm run keep -- true
  check "the way that hm names for that" bash -ec "$(said hm run keep -- true | grep 'mount --bind')"
  same "it works with that too" one hm run keep -- cat which; data "in place of a link"
  check "hm stop" hm stop keep --yes; sudo umount "$K"; rmdir "$K"; mv "$t/big/keep" "$K"

  check "it runs, with a port" hm run keep -- true
  rm "$HOME/.config/harness-manager/projects/keep.json"
  refuses "a lost settings file" "keep is still there, with its databases" hm enter keep -- true
  refuses "hm init says so too" "keep is still there, with its databases" hm init "$K" --yes --name keep
  check "the way back that hm names" bash -ec "$(said hm enter keep -- true)"
  check "Docker inside is ready again" docker_ready keep; data "after a lost settings file"
  same "commit identity" t@example.com hm run keep -- git config --global user.email
  same "its port" 127.0.0.1:3998 docker port hm-keep-port-3998 3998

  # hm update tools takes away what it has replaced: no name, and nothing uses it. Two builds of one name leave such an image
  build() { docker build -q -t "$1" - <<<"FROM busybox
LABEL n=$2"; }
  old="$(build hm-it-used 1)"; docker run -d --name hm-it-used hm-it-used sleep 1000000 >/dev/null; build hm-it-used 2 >/dev/null
  n="$(build hm-it-unused 3)"; build hm-it-unused 4 >/dev/null
  check "both are there without a name" docker image inspect "$old" "$n"
  check "hm update tools" hm update tools gh
  check "an old image that is in use stays" docker image inspect "$old" hm-it-used hm-it-unused
  refuses "one that nothing uses is gone" "no such image" docker image inspect "$n"
  docker rm -f hm-it-used >/dev/null; docker rmi hm-it-used hm-it-unused >/dev/null

  refuses "hm rm says that databases are deleted" "every database and image in its Docker" hm rm keep
  check "hm rm" hm rm keep --yes; check "and your folder stays" test -f "$K/which"
}

versions() {   # part of core: a later hm leaves every project at its version. And what later versions will do works
  local share=/usr/share/harness-manager kept=/var/lib/harness-manager/versions first later again between before pid n editor
  echo "== every project has its own version of hm"
  make_term; first="$(cat $share/ID)"
  link() { docker cp "hm-$1:/opt/hm" - | tar -tvf - | sed 's/.* -> //'; }   # also when it does not run
  version() { python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))[sys.argv[2]])' "$HOME/.config/harness-manager/projects/$1.json" "${2:-version}"; }
  files() { find "$kept/$1" -type f ! -name '*.pyc' -printf '%p %i %m %T@\n' -exec sha256sum {} + | sort | sha256sum; }   # ID
  state() { facts "$1" '{{.Id}} {{.State.StartedAt}} {{.State.FinishedAt}} {{.State.Status}}'; link "$1"; version "$1"; version "$1" made_by; }
  all() { state proj; state rest; files "$first"; }
  # What runs in proj for as long as it runs, by its number. The tools of hm run and hm set come and go
  programs() { root_in proj sh -c 'pgrep -P 1 -a -f "[/]boot.sh"; pgrep -a -f "[/]portd.py|[d]ockerd --host|[h]m-tick|[c]laude-agent-acp|^tmux.*[n]ew-session -d"' | sort -n; }
  ticks() { root_in proj sh -c 'echo $(($(date +%s) - $(cat /tmp/tick))) $(cat /tmp/gaps)'; }   # seconds since the last one, and those that came late
  ask() { echo "{\"jsonrpc\":\"2.0\",\"id\":$1,\"method\":\"hm/none\"}" >&7; retry 20 grep "\"id\":$1[,}]" "$t/editor"; }
  usual() {   # NAME: the commands that people use every day
    check "$1: hm run" hm run proj -- true
    check "$1: a tool" bash -c "hm run proj claude --version | grep '[0-9]'"
    check "$1: Docker inside" hm run proj -- docker compose exec -T db pg_isready
    same "$1: its port" hi web 127.0.0.1:3000/index.html
    check "$1: another port" hm set proj port+=3456; serve 3456; same "$1: it answers" hi web 127.0.0.1:3456/index.html; check "$1: and closes" hm set proj port-=3456
    check "$1: the window that was open" term 150x40 "hm window proj" 'wait=before-42'
    check "$1: the editor's session" ask "$((++n))"
    check "$1: Tab" bash -c "hm __complete 'hm stop pr' | grep -x proj"
    same "$1: nothing else stopped" "$pid" programs
    check "$1: and nothing waited" bash -c "set -- $(ticks); echo \"\$*\"; [ \$1 -lt 4 ] && [ \$# = 1 ]"
    same "$1: the versions, the containers and the files are as they were" "$before" all
  }

  serve 3000; check "containers in the project" hm run proj -- docker compose up -d --wait
  check "a project that is stopped" bash -c "hm init '$t/rest' --yes --name rest --no-docker && hm stop rest --yes"
  same "the link in a project" "/opt/hm-versions/$first/guest" root_in proj readlink /opt/hm
  same "its version, and the one that made it" "$first $first $first" bash -c "$(declare -f version facts); echo \"\$(version proj) \$(version proj made_by) \$(facts proj '{{index .Config.Labels \"hm.version\"}}')\""
  same "its scripts are those of the package" "" diff -r -x __pycache__ $share/guest "$kept/$first/guest"
  check "hm ls shows it" bash -c "hm ls | grep -E 'proj .* ready +${first%-*} +[~/]'"
  # An editor, a window, a port, and a program that writes the time all the time
  mkfifo "$t/asks"; hm acp proj claude@one < "$t/asks" > "$t/editor" 2>/dev/null & editor=$!; exec 7> "$t/asks"; n=10
  echo "$init_msg" >&7; check "an editor is connected" retry 60 grep '"protocolVersion":1' "$t/editor"
  check "a window with a shell" term 150x40 "hm window proj" 'wait=c Claude' send=s 'wait=\$' 'send=echo before-$((40+2))\r' wait=before-42
  docker exec -d -u dev hm-proj sh -c ': hm-tick; : > /tmp/gaps; last=$(date +%s); while :; do now=$(date +%s); [ $((now - last)) -lt 4 ] || echo "$now" >> /tmp/gaps; last=$now; echo $now > /tmp/tick; sleep 1; done'
  sleep 2; pid="$(programs)"; before="$(all)"; echo "$pid"; echo "$before"
  check "the programs that this watches" test "$(wc -l <<<"$pid")" -ge 6

  echo "== a later hm, and what it asks for is a restart"
  check "made-up versions" bash -ec "$(declare -f made_up); pkg=$pkg t=$t repo=$repo; made_up later 0.3.99 RESTART; made_up again 0.3.99 'RESTART, security=True' again; made_up between 0.3.98 LIVE"
  check "install it" put_package "$t/later.$pkg"; later="$(cat $share/ID)"
  same "this is another hm" 0.3.99 hm version
  usual "with 0.3.99"
  check "hm ls says what it takes" bash -c "hm ls | grep -E 'proj .* ${first%-*}, restart for 0.3.99 +[~/]'"
  same "also for scripts" "${first%-*} restart False" bash -c "hm ls proj --json | python3 -c 'import json, sys; p = json.load(sys.stdin); print(p[\"version\"], p[\"needs\"], p[\"security_fix\"])'"
  check "hm setup --check" hm setup --check
  check "a new project" hm init "$t/newer" --yes --name newer --no-docker
  same "it has the new version" 0.3.99 hm run newer -- cat /opt/hm/made-up
  same "in all places" "/opt/hm-versions/$later/guest $later" bash -c "$(declare -f link version); echo \"\$(link newer) \$(version newer)\""
  refuses "the first one does not have those scripts" "No such file" hm run proj -- cat /opt/hm/made-up
  check "start the stopped one" hm run rest -- true; check "and stop it" hm stop rest --yes
  same "it still has its version" "/opt/hm-versions/$first/guest $first $first" bash -c "$(declare -f link version); echo \"\$(link rest) \$(version rest) \$(version rest made_by)\""
  before="$(all)"

  echo "== the same number with other files, and this one has a security fix"
  check "install it" put_package "$t/again.$pkg"; again="$(cat $share/ID)"
  check "it is another version" test "$again" != "$later"
  same "the project from before keeps its files" 0.3.99 hm run newer -- cat /opt/hm/made-up
  check "hm ls says so" bash -c "hm ls 2>&1 | tee '$t/ls' && grep -E 'newer .* 0.3.99, another build ' '$t/ls' && grep -E 'proj .* restart for 0.3.99 \(security fix\)' '$t/ls' && grep 'closes a security hole that is still open in proj' '$t/ls'"
  usual "with the other 0.3.99"

  echo "== back to an older one"
  check "install 0.3.98" put_package "$t/between.$pkg"; between="$(cat $share/ID)"
  same "this is an older hm" 0.3.98 hm version
  check "hm ls says that a project is newer" bash -c "hm ls | grep -E 'newer .* 0.3.99, newer than hm 0.3.98 '"
  check "and that another one needs no restart" bash -c "hm ls | grep -E 'proj .* ${first%-*}, no restart for 0.3.98 +[~/]'"
  check "that project stops and starts" again newer
  same "and keeps its version" 0.3.99 hm run newer -- cat /opt/hm/made-up
  usual "with 0.3.98"

  echo "== for later: ONE running project gets another version, and goes back"
  # All that a later hm has to do in the project: one rename, as root in there.
  give() { root_in "$1" sh -c 'ln -s "$1" /opt/.hm.new && mv -T /opt/.hm.new /opt/hm' _ "/opt/hm-versions/$2/guest"; }
  check "give it 0.3.99" give proj "$later"
  same "it has the new scripts" 0.3.99 hm run proj -- cat /opt/hm/made-up
  refuses "the others do not notice" "No such file" bash -c "hm run rest -- cat /opt/hm/made-up"; hm stop rest --yes >/dev/null 2>&1
  same "nothing stopped" "$pid" programs
  check "a tool" bash -c "hm run proj claude --version | grep '[0-9]'"
  check "the window that was open, now with the keys and the bar of 0.3.99" term 150x40 "hm window proj" 'wait=before-42'
  same "its tmux knows" "HM_GUEST=/opt/hm-versions/$later/guest" docker exec -u dev hm-proj tmux -L hm show-environment -g HM_GUEST
  check "the editor's session" ask 50
  same "its port" hi web 127.0.0.1:3000/index.html
  check "what starts again in it is of 0.3.99" root_in proj sh -c 'old=$(pgrep -f "[/]portd.py"); kill $old; sleep 4; new=$(pgrep -f "[/]opt/hm[/]portd.py"); echo "$old, then $new"; [ "$new" ] && [ "$new" != "$old" ]'
  same "its port after that" hi web 127.0.0.1:3000/index.html
  # Bash, sh, Python and the window while the link changes 300 times
  docker exec -d -u dev hm-proj sh -c 'for what in "/opt/hm/skin --env" "/opt/hm/launch gh --version" "/opt/hm/git-login get"; do
    (n=0 said="$(mktemp)"; while [ ! -e /tmp/enough ]; do $what </dev/null >"$said" 2>&1; r=$?; [ $r -lt 126 ] && ! grep -qE "Traceback|No such file" "$said" || { echo "$what: $r $(cat "$said")" >> /tmp/broken; }; n=$((n+1)); done; echo "$n $what" >> /tmp/ran) & done; wait'
  check "300 changes" bash -c "docker exec -u 0 hm-proj sh -c 'for i in \$(seq 150); do for v in $later $first; do ln -s /opt/hm-versions/\$v/guest /opt/.hm.new && mv -T /opt/.hm.new /opt/hm || exit 1; sleep 0.02; done; done'"
  root_in proj touch /tmp/enough; sleep 5
  check "scripts ran all the time" root_in proj sh -c 'cat /tmp/ran; [ $(wc -l < /tmp/ran) = 3 ]'
  same "and none broke" "" root_in proj sh -c 'cat /tmp/broken 2>/dev/null; true'
  same "it is back" "/opt/hm-versions/$first/guest" link proj
  check "the window" term 150x40 "hm window proj" 'wait=before-42'
  check "the editor's session, still" ask 51
  pid="$(programs)"; hm run rest -- true >/dev/null 2>&1; hm stop rest --yes >/dev/null 2>&1; before="$(all)"
  # And hm has to write it down. That counts from the next start on.
  note_version() { python3 -c 'import json, sys; f = sys.argv[1]; d = json.load(open(f)); d["version"] = sys.argv[2]; json.dump(d, open(f, "w"))' "$HOME/.config/harness-manager/projects/$1.json" "$2"; }
  note_version rest "$later"
  same "the next start of a stopped one brings it" 0.3.99 hm run rest -- cat /opt/hm/made-up
  check "hm ls PROJECT says both" bash -c "hm ls rest | grep -E 'Version +0.3.99, newer than hm 0.3.98, made by ${first%-*}'"
  note_version rest "$first"; check "and back" again rest; same "it has the first one again" "/opt/hm-versions/$first/guest" link rest; hm stop rest --yes >/dev/null 2>&1

  echo "== for later: the complete older hm, for a project that cannot move"
  old_hm() { "$kept/$first/hm" "$@"; }
  same "it is there" "${first%-*}" old_hm version
  check "hm ls" bash -c "'$kept/$first/hm' ls | grep -E 'proj .* ready +${first%-*} +[~/]'"
  check "hm run" old_hm run proj -- true
  check "hm set" old_hm set proj port+=3456; check "hm set" old_hm set proj port-=3456
  check "hm window" term 150x40 "$kept/$first/hm window proj" 'wait=before-42'
  check "stop and start" bash -c "'$kept/$first/hm' run rest -- true && '$kept/$first/hm' stop rest --yes"

  echo "== for later: copies that nobody uses go away"
  check "remove one" sudo rm -rf "$kept/$again"
  before="$(all)"; usual "after that"
  same "the other projects too" 0.3.99 hm run newer -- cat /opt/hm/made-up
  check "somebody removes the one of this hm" sudo rm -rf "$kept/$between"
  refuses "hm setup --check" "PROBLEM .*hm's own files" hm setup --check
  refuses "a new project needs its files" "not installed completely" hm init "$t/none" --yes --name none --no-docker
  check "hm setup puts them back" hm setup --yes; check "they are there" test -x "$kept/$between/guest/launch"
  usual "after hm setup"
  exec 7>&-; kill "$editor" 2>/dev/null
  check "hm rm" bash -c "hm rm rest --yes && hm rm newer --yes"
  note "a copy takes" "$(sudo du -sh "$kept/$first" | cut -f1)"
}

isolated() {
  install_hm
  local shared="$HOME/.local/share/harness-manager/accounts/claude/shared"
  mkdir -p "$shared"; echo stand-in > "$shared/.credentials.json"
  refuses "a folder does not go with --isolated" folder hm init "$t/x" --yes --isolated --name x
  check "hm init --isolated" hm init --isolated --yes --name iso --repo https://github.com/octocat/Hello-World --git-name T --git-email t@example.com
  only_guest() { [ "$(mounts "$1" | grep -v '^volume ')" = "bind false /opt/hm-versions" ] || { mounts "$1"; return 1; }; }
  check "the only host mount is hm's guest folder" only_guest iso
  check "code is in a volume" bash -c "docker inspect -f '{{range .Mounts}}{{println .Name .Destination}}{{end}}' hm-iso | grep -x 'hm-iso-code /isolated/iso'"
  check "no host folder was made" test ! -e /isolated
  check "the repository was cloned" hm run iso -- test -f README
  same "dev is not your user on the VM" 1001 hm run iso -- id -u
  check "shared accounts are not visible" hm run iso -- sh -c '! ls -A ~/.accounts/claude | grep shared'
  check "work in it" hm run iso -- sh -c 'echo unpushed > work.txt; git add .; git commit -qm iso; echo keep > ~/marker'
  check "an account of its own" hm run --new iso claude@own --version
  check "its login stays there" test ! -e "$HOME/.local/share/harness-manager/accounts/claude/own"
  check "ACP" acp iso claude@own
  hm_msg iso
  check "hm ls --isolated" bash -c "hm ls --isolated | grep iso"
  refuses "no sudo without Docker inside" "." hm run iso -- sudo -n true
  check "no-new-privileges" bash -c "docker inspect -f '{{.HostConfig.SecurityOpt}}' hm-iso | grep no-new-privileges"
  same "no added capabilities" "[]" facts iso '{{.HostConfig.CapAdd}}'
  sudo mkdir -p /isolated/iso; sudo chown "$(id -u)" /isolated/iso
  refuses "a host folder with the same path is not the project" project bash -c "cd /isolated/iso && hm run -- true"

  check "stop and start" again iso
  same "code survives a restart" unpushed hm run iso -- cat work.txt
  same "home survives a restart" keep hm run iso -- sh -c 'cat ~/marker'
  check "its accounts survive a restart" hm run iso -- sh -c 'ls ~/.accounts/claude | grep own'
  docker rm -f hm-iso >/dev/null
  same "code survives losing the container" unpushed hm run iso -- cat work.txt
  check "still no host mounts" only_guest iso

  check "hm init --isolated --docker" hm init --isolated --docker --yes --name isod
  check "Docker inside is ready" docker_ready isod
  check "still only the guest folder" only_guest isod
  same "nested containers see and change the code" "one two" hm run isod -- sh -c 'echo one > f; docker run --rm -v "$PWD:/app" busybox sh -c "echo two >> /app/f"; echo $(cat f)'
  check "hm ls keeps them apart" bash -c "hm ls --isolated | grep isod"
  refuses "hm rm asks, as the code is only there" "nothing was changed" hm rm iso
  check "hm rm" hm rm iso --yes
  same "hm rm removes the code volume" "" docker volume ls -q --filter label=hm.project=iso
  hm rm isod --yes; backup
}

backup() {   # what the cheat sheet says about a backup and another machine, there and back. Part of isolated
  local accounts="$HOME/.local/share/harness-manager/accounts"
  block() {   # NUMBER PROJECT [LINES]: that block of the section, for this project. LINES: only those that begin like this
    awk -v n="$1" '/^## / {on = /^## Backup/} on && /^```bash$/ {code = ++i == n; next} /^```$/ {code = 0} code' docs/cheatsheet.md | sed "s/\\bapp\\b/$2/g" \
      | sed -E "s|https://github.com/you/$2|https://github.com/octocat/Hello-World|; s/^(hm account [^#]*)/\1 <<<passphrase /" | grep -E "^(${3:-.})" > "$t/block"
    cat "$t/block"; [ -s "$t/block" ] && bash -e "$t/block"
  }
  sql() { hm run back -- docker exec db psql -h 127.0.0.1 -U postgres -Atc "$1"; }
  database() {
    check "$1: a database" bash -c 'for n in 1 2 3; do hm run back -- docker run -d --name db -v pgdata:/var/lib/postgresql/data -e POSTGRES_PASSWORD=x postgres:17-alpine && exit; sleep 5; done; exit 1'
    check "$1: it is ready" retry 90 sql 'select 1'
  }
  echo "== backup, and another machine"
  check "a project" hm init "$HOME/ws/back" --yes; check "an isolated one" hm init --isolated --yes --name backi
  check "their accounts" bash -c "hm run --new back claude@moved --version && hm run --new backi claude@alone --version"
  echo SIGN-IN > "$accounts/claude/moved/.credentials.json"
  check "what is only in the project" hm run back -- sh -ec 'git config --global user.name Mover; echo https://me:TOKEN@git.example.com > ~/.config/git/credentials; echo kept > ~/notes'
  check "what is only in the isolated one" hm run backi -- sh -ec 'echo code > only-here; echo kept > ~/notes; echo SIGN-IN > ~/.accounts/claude/alone/.credentials.json'
  check "Docker inside is ready" docker_ready back; database before
  check "a row in it" sql "create table t (x text); insert into t values ('mine')"

  check "save the project" block 1 back
  check "save the isolated one" block 1 backi 'umask|mkdir|hm run|hm ls'; check "its code and accounts" block 2 backi
  (umask 077; hm run back -- docker exec db sh -c 'pg_dumpall -U "${POSTGRES_USER:-postgres}"' > ~/backup/db.sql)   # as in the guide, step 3
  check "only you can read the files" bash -c 'ls -l ~/backup; [ "$(ls ~/backup | wc -l)" = 8 ] && [ -z "$(find ~/backup ! -user "$(id -u)" -o -perm /077)" ]'

  check "another machine has none of it" bash -c "hm rm back --yes && hm rm backi --yes && rm -rf ~/ws/back '$accounts'"
  same "really" "" docker volume ls -q --filter name=hm-back
  check "bring the project back" block 3 back
  check "bring the isolated one back" block 4 backi
  same "home folder and Git login" "Mover https://me:TOKEN@git.example.com kept" hm run back -- sh -c 'echo $(git config --global user.name; cat ~/.config/git/credentials ~/notes)'
  check "its code" test -f ~/ws/back/README
  same "the sign-in" SIGN-IN cat "$accounts/claude/moved/.credentials.json"
  same "code, home folder and sign-in of the isolated one" "code kept SIGN-IN" hm run backi -- sh -c 'echo $(cat only-here ~/notes ~/.accounts/claude/alone/.credentials.json)'
  check "Docker inside is ready again" docker_ready back; database after
  hm run back -- docker exec -i db sh -c 'psql -q -U "${POSTGRES_USER:-postgres}" -d postgres' < ~/backup/db.sql   # step 4. It says that the role exists
  same "the row" mine sql "select * from t"
  check "both start again" bash -c "hm stop back --yes && hm stop backi --yes && hm run back claude@moved --version && hm run backi claude@alone --version"
}

server() {   # KIND IMAGE BINARY PORT: a real Git server with a private repository; sets $url, $ssh and $tok
  url="http://$ip:$4" ssh="ssh://git@$ip:$(($4 + 1000))"
  docker run -d --name "srv-$1" -p "$4:3000" -e GITEA__server__SSH_DOMAIN="$ip" -e GITEA__server__SSH_PORT="$(($4 + 1000))" -e GITEA__security__INSTALL_LOCK=true -e GITEA__server__ROOT_URL="$url/" "${@:5}" "$2" >/dev/null
  retry 120 curl -fs "$url/api/v1/version"; echo
  docker exec -u git "srv-$1" "$3" admin user create --admin --username tester --password 'Passw0rd!x' --email t@example.com --must-change-password=false >/dev/null
  tok="$(docker exec -u git "srv-$1" "$3" admin user generate-access-token --username tester --token-name t --scopes write:repository,write:user --raw | tail -n 1)"
  curl -fsS -H "Authorization: token $tok" -H 'Content-Type: application/json' -d '{"name":"demo","private":true,"auto_init":true}' "$url/api/v1/user/repos" >/dev/null
}
every_address() {   # KIND PROJECT: clone, push and fetch work with all the addresses the server has
  local a
  for a in "$url/tester/demo.git" "git@$ip:tester/demo.git" "ssh://git@$ip/tester/demo.git" "$ssh/tester/demo.git"; do
    check "$1: clone, push and fetch with ${a/$ip/SERVER} in $2" hm run "$2" -- env GIT_TERMINAL_PROMPT=0 bash -ec 'd="$(mktemp -d)"; git clone -q "$1" "$d"; cd "$d"
      git -c user.name=T -c user.email=t@example.com commit -q --allow-empty -m x; git push -q; git fetch -q; echo done' _ "$a"
  done
}

git_logins() {
  local kind image bin port cli old n saved="$HOME/.local/share/harness-manager/git"
  install_hm; bridge_ip
  if [ -n "${GITHUB_REPO:-}" ]; then
    echo "== GitHub"
    check "GitHub: clone from an SSH address" env HM_GIT_TOKEN="$GITHUB_REPO_TOKEN" hm init "$t/gh" --yes --no-docker --git-host github \
      --repo "git@github.com:$GITHUB_REPO.git" --git-name T --git-email t@example.com
    check "GitHub: repository is there" test -f "$t/gh/README.md"
    check "GitHub: gh is logged in" hm run gh -- gh auth status
    check "GitHub: another SSH address" hm run gh -- env GIT_TERMINAL_PROMPT=0 git ls-remote -q "ssh://git@github.com/$GITHUB_REPO.git"
    check "GitHub: login works with Antigravity's settings" hm run gh -- env HOME=/tmp GIT_CONFIG_GLOBAL=/home/dev/.config/git/config git ls-remote -q
  fi
  while read -r kind image bin port cli; do
    echo "== $kind"
    server "$kind" "$image" "$bin" "$port"
    check "$kind: init and private clone" env HM_GIT_TOKEN="$tok" hm init "$t/$kind" --yes --no-docker --git-host "$kind" --git-url "$url" \
      --repo "$url/tester/demo.git" --git-name T --git-email t@example.com
    same "$kind: your files" "$(id -u)" stat -c %u "$t/$kind/README.md"
    check "$kind: commit and push" hm run "$kind" -- sh -ec 'date > new.txt; git add .; git commit -qm test; git push -q'
    every_address "$kind" "$kind"
    check "$kind: log in again and save it" env HM_GIT_TOKEN="$tok" hm git "$kind" "$kind" "$url" --save "$kind-login"
    same "$kind: no doubled Git settings" "" hm run "$kind" -- sh -c 'git config --global --list | sort | uniq -d'
    every_address "$kind" "$kind"   # after logging in twice
    refuses "$kind: a wrong token" "did not accept that token" env HM_GIT_TOKEN=wrong hm git "$kind" "$kind" "$url"
    check "$kind: restart" again "$kind"
    check "$kind: login survives a restart" hm run "$kind" -- git ls-remote -q
    old="$(docker exec -u git "srv-$kind" "$bin" admin user generate-access-token --username tester --token-name old --scopes write:repository,write:user --raw | tail -n 1)"
    check "$kind: another token" env HM_GIT_TOKEN="$old" hm git "$kind" "$kind" "$url"
    check "$kind: it works" hm run "$kind" -- git fetch
    check "$kind: remove it on the server" curl -fsS -u 'tester:Passw0rd!x' -X DELETE "$url/api/v1/users/tester/tokens/old"
    for n in first second; do   # Git itself forgets it after the first one
      same "$kind: git says how to log in again, $n time" "The login for $url does not work any more. It has probably expired or was removed. On the machine: hm git $kind $kind $url" \
        bash -c "! hm run $kind -- env GIT_TERMINAL_PROMPT=0 git fetch 2>'$t/said' && grep '^The login' '$t/said'"
    done
    check "$kind: and that works" bash -c "HM_GIT_TOKEN='$tok' hm git $kind $kind '$url' && hm run $kind -- git fetch"
    check "$kind: a saved login in another project" hm init "$t/$kind-2" --yes --no-docker --use "$kind-login" --repo "$url/tester/demo.git"
    check "$kind: it can push" hm run "$kind-2" -- sh -ec 'git -c user.name=T -c user.email=t@example.com commit -q --allow-empty -m two; git push -q'
    same "$kind: saved login is private" 600 stat -c %a "$saved/$kind-login.json"
    check "$kind: token is not in the container's settings" bash -c "docker inspect hm-$kind | grep hm.project && ! docker inspect hm-$kind | grep -F '$tok'"
    if root_in "$kind" test -x "/opt/hm-tools/$cli/current/$cli"; then
      if [ "$cli" = gt ]; then check "$kind: gt is logged in" hm run "$kind" -- gt auth status
      else check "$kind: fj is logged in" hm run "$kind" -- fj --host "$url" whoami; fi
      echo "== $kind, logged in with $cli's own command only"
      check "$kind: a project without Git" hm init "$t/$kind-own" --yes --no-docker
      if [ "$cli" = gt ]; then check "$kind: gt auth login" bash -c "echo '$tok' | hm run $kind-own -- gt auth login --host '$url' --with-token --yes"
      else check "$kind: fj auth add-token" bash -c "echo '$tok' | hm run $kind-own -- fj --host '$url' auth add-token"; fi
      every_address "$kind" "$kind-own"
      check "$kind: restart it" again "$kind-own"
      check "$kind: that login survives a restart" hm run "$kind-own" -- env GIT_TERMINAL_PROMPT=0 git ls-remote -q "$ssh/tester/demo.git"
    elif [ "$cli" = fj ]; then echo "::warning::fj was not tested, as Codeberg was down when the tools were installed"
    else check "$kind: $cli is installed" false; fi

    echo "== $kind, set up after the project was made"
    check "$kind: a project with files and no Git" hm init "$t/$kind-late" --yes --no-docker
    echo mine > "$t/$kind-late/notes.txt"
    refuses "$kind: git init needs a yes" "nothing was changed" hm git "$kind-late" --repo "$url/tester/demo.git"
    check "$kind: nothing was made without it" test ! -e "$t/$kind-late/.git"
    check "$kind: hm git sets up all of it" env HM_GIT_TOKEN="$tok" hm git "$kind-late" "$kind" "$url" --repo "$ssh/tester/demo.git" --git-name L --git-email l@example.com --yes
    same "$kind: origin has the web port" "$url/tester/demo.git" hm run "$kind-late" -- git config remote.origin.url
    same "$kind: your file is still there, and not committed" "?? notes.txt" hm run "$kind-late" -- git status --porcelain
    check "$kind: fetch from origin" hm run "$kind-late" -- git fetch -q
    refuses "$kind: another origin needs a yes" "nothing was changed" hm git "$kind-late" --repo "$url/tester/other.git"
    check "$kind: clone into an isolated project" bash -c "hm init --isolated --yes --name $kind-iso && HM_GIT_TOKEN='$tok' hm git $kind-iso $kind '$url' --repo '$url/tester/demo.git' && hm run $kind-iso -- test -f README.md"
  done <<L
gitea gitea/gitea:latest gitea 3101 gt
forgejo codeberg.org/forgejo/forgejo:10 forgejo 3102 fj
L
  check "a project without a login" hm init "$t/plain" --yes --no-docker
  refuses "logins stay in their project" "." hm run plain -- env GIT_TERMINAL_PROMPT=0 git ls-remote -q "$url/tester/demo.git"
  check "saved logins are not mounted" bash -c "docker inspect -f '{{range .Mounts}}{{println .Source}}{{end}}' hm-plain | grep . && ! docker inspect -f '{{range .Mounts}}{{println .Source}}{{end}}' hm-plain | grep -F '$saved'"
}

survives_a_copy() {   # PROJECT: a program in a window copies with OSC 52. Some versions of tmux crash on it
  hm run "$1" -- env HM_GUEST=/opt/hm sh -ec 'tmux -L copy -f /opt/hm/tmux.conf new-session -d -x 80 -y 24 "printf \"\\033]52;c;aGVsbG8=\\007\"; sleep 60"
    sleep 2; tmux -L copy list-windows; [ "$(tmux -L copy show-buffer)" = hello ]; tmux -L copy kill-server'
}

bases() {   # BASE...
  local b n cmd; install_hm
  for b in "$@"; do
    n="base-$(tr -c 'a-z0-9\n' - <<<"$b")"
    case "$b" in node) cmd='node --version' ;; python) cmd='python3 --version' ;; go) cmd='go version' ;; rust) cmd='cargo --version' ;;
      java) cmd='java -version' ;; *) cmd='cat /etc/os-release' ;; esac
    check "$b: hm init" hm init "$t/$n" --yes --image "$b" --packages file --git-name T --git-email t@example.com
    check "$b: $cmd" hm run "$n" -- sh -c "$cmd"
    for cmd in claude qwen agy; do check "$b: $cmd" hm run --new "$n" $cmd --version; done
    check "$b: gh, gt, npm, npx, tmux" hm run "$n" -- sh -ec 'gh --version; gt --version; npm --version; npx --version; tmux -V'
    if [ "$b" = debian:12 ]; then check "$b: no fj, as its glibc is too old for it" hm run "$n" -- sh -c '! command -v fj'
    elif root_in "$n" test -x /opt/hm-tools/fj/current/fj; then check "$b: fj" hm run "$n" -- fj version
    else echo "::warning::fj was not tested, as Codeberg was down when the tools were installed"; fi
    check "$b: extra package, compiler, venv" hm run "$n" -- sh -ec 'command -v file; command -v gcc; command -v make; python3 -m venv /tmp/venv'
    check "$b: sudo" hm run "$n" -- sh -c '[ "$(sudo id -u)" = 0 ] && [ "$(id -u)" = 1000 ]'
    check "$b: HTTPS from Git and curl" hm run "$n" -- sh -ec 'git ls-remote -q https://github.com/git/git HEAD; curl -fsSo /dev/null https://github.com'
    check "$b: commit" hm run "$n" -- sh -ec 'git init -q .; date > new.txt; git add .; git commit -qm test'
    same "$b: your files" "$(id -u):$(id -g)" stat -c %u:%g "$t/$n/new.txt"
    check "$b: Docker inside is ready" docker_ready "$n"
    same "$b: service on localhost" hello hm run "$n" -- sh -c 'docker run -d -p 8080:80 busybox sh -c "echo hello > /index.html; httpd -f -h /" >/dev/null
      curl -fsS --retry 15 --retry-all-errors --retry-delay 1 localhost:8080'
    check "$b: tmux survives a copy" survives_a_copy "$n"
    check "$b: restart" again "$n"
    check "$b: Docker inside is back" docker_ready "$n"
  done
  refuses "a base without apt or dnf" "neither apt-get nor dnf" hm init "$t/base-other" --yes --no-docker --image bash:5
  refuses "a base without Bash" "not ready|not finished" hm init "$t/base-alpine" --yes --no-docker --image alpine:3
}

make_term() {   # term.py and term
  cat > "$t/term.py" <<'TERM'
"""term.py COLUMNSxROWS COMMAND STEP...: uses a program on a terminal, then hangs up like a lost connection.
Steps: wait=REGEX   send=TEXT, with escapes such as \r and \x1c   until=FILE, which goes on when the file exists"""
import fcntl, os, pty, re, select, struct, sys, termios, time
columns, rows = map(int, sys.argv[1].split("x"))
pid, fd = pty.fork()
if pid == 0:
    os.environ["TERM"] = "xterm-256color"
    os.execvp("sh", ["sh", "-c", "sleep 0.5; exec " + sys.argv[2]])
fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, columns, 0, 0))
raw, start, alive = b"", 0, True

def text():
    codes = r"\x1b(\[[0-9;:?<>=]*[ -/]*[@-~]|\][^\x07\x1b]*(\x07|\x1b\\)|P[^\x1b]*\x1b\\|[()].|.)"
    return re.sub(codes, " ", raw[start:].decode("utf-8", "replace"))

def pump(done, what):
    global raw, alive
    end = time.time() + 90
    while not done():
        if not alive or time.time() > end:
            sys.exit(f"{'timeout' if alive else 'it ended'} at {what}\n" + re.sub(r"\s+", " ", text())[-1500:])
        if select.select([fd], [], [], 0.2)[0]:
            try:
                raw += os.read(fd, 65536)
            except OSError:
                alive = False

for step in sys.argv[3:]:
    kind, _, value = step.partition("=")
    if kind == "wait":
        pump(lambda: re.search(value, text()), step)
    elif kind == "until":
        pump(lambda: os.path.exists(value), step)
    else:
        quiet = time.time() + 0.5
        pump(lambda: time.time() > quiet, step)
        start = len(raw)
        os.write(fd, value.encode().decode("unicode_escape").encode("latin-1"))
print("ok")
TERM
  term() { timeout 300 python3 "$t/term.py" "$@"; }
}

window() {   # [BASE]
  local id now a b rc=0
  install_hm
  zone() { sudo ln -sfn "/usr/share/zoneinfo/$1" /etc/localtime; }
  clock() { local m; for m in 0 1 2; do date -d "+$m min" +%I:%M.%p; done | paste -sd '|'; }   # now, and in case it takes long
  zone Asia/Kathmandu   # 5:45 hours from the time in the project
  make_term
  tm() { docker exec -u dev hm-win tmux -L hm "$@"; }
  windows() { tm list-windows -t =main: -F x | wc -l; }
  widths() { local w; w="$(tm list-clients -F '#{client_width}')"; echo $w; grep -x 120 <<<"$w" >/dev/null && grep -x 60 <<<"$w" >/dev/null; }

  check "hm init" hm init "$t/win" --yes --name win --image "${1:-node}" --memory 2g
  hm run win -- tmux -V
  refuses "hm window needs a terminal" terminal hm window win
  check "tmux survives a copy" survives_a_copy win
  check "the chooser, a shell, and a second window" term 100x30 "hm window win" 'wait=c Claude' send=s 'wait=\$' 'send=echo in-$((40+2))\r' wait=in-42 'send=\x1cc' 'wait=Open windows'
  same "both windows are there after the connection is lost" 2 windows
  check "a split shows the chooser" term 100x30 "hm window win" wait=shell 'send=\x1c|' 'wait=c Claude'
  check "the chooser as a popup on a small screen" term 40x20 "hm window win" 'wait=.' 'send=\x1cm' 'wait=c Claude' send=x
  # The chooser is the active part now, so the list at the bottom says "choose".
  term 120x40 "hm window win" wait=choose "until=$t/go" > "$t/a" 2>&1 & a=$!
  term 60x20 "hm window win" wait=choose "until=$t/go" > "$t/b" 2>&1 & b=$!
  check "two devices at once" retry 60 widths
  touch "$t/go"; wait "$a" || rc=1; wait "$b" || rc=1
  check "both of them showed the windows" sh -c "cat '$t/a' '$t/b'; exit $rc"

  echo "== the look and the mouse, with the tmux of this image"
  # Run inside: both lines, prefix, Git, skins, icons, menus, click, wheel and selection, also in another tmux.
  mkdir "$t/win/check"; cp -r guest tests "$t/win/check/"
  check "tests/test_look.py" hm run win -- sh -c 'cd check && python3 -B -m unittest -v tests.test_look 2>&1'
  rm -rf "$t/win/check"
  same "the project has its cap" 2147483648 facts win '{{.HostConfig.Memory}}'
  hm run win -- git init -q -b look-at-me .
  check "project, branch, CPU, memory of the cap, and the time of this machine" \
    term 150x40 "hm window win" 'wait=win .*look-at-me .* [0-9]+% .* [0-9]+% of 2G .*('"$(clock)"')'
  hm run win -- sh -c 'for i in $(seq "$(nproc)"); do timeout 60 sh -c "while :; do :; done" & done; wait' </dev/null & a=$!
  check "CPU goes up with the work in the project" term 150x40 "hm window win" 'wait= (8[0-9]|9[0-9]|100)% .* of 2G'
  wait "$a"
  zone America/St_Johns
  check "another time zone needs no restart" term 150x40 "hm window win" "wait=$(clock)"
  zone UTC
  check "the skin menu" term 100x30 "hm window win" 'wait=menu' 'send=\x1ct' 'wait=Paper' send=4 'wait=.'
  check "icons off" term 100x30 "hm window win" 'wait=menu' 'send=\x1ci' 'wait=Icons are off' 'wait=CPU +[0-9]+%'
  same "both are saved" "paper off" docker exec -u dev hm-win sh -c 'echo $(cat ~/.hm/skin ~/.hm/icons)'

  echo "== a tool in a window"
  check "hm window with a tool and a name" term 100x30 "hm window win claude -n agent" wait=agent
  has_record() { docker exec -u dev hm-win sh -c 'cat ~/.hm/windows/*.json' | grep '"claude"'; }
  check "it is noted, to continue it later" retry 60 has_record
  # Only tools have HM_WINDOW, so this finds them.
  check "it cannot see tmux" retry 60 root_in win sh -c '
    found=$(grep -lz "^HM_WINDOW=" /proc/[0-9]*/environ 2>/dev/null); [ -n "$found" ] && ! grep -lz "^TMUX" $found'
  id="$(docker exec -u dev hm-win sh -c 'basename ~/.hm/windows/*.json .json')" now="$(date +%s)"
  usage() {   # what Claude Code hands to its status line, with a name that tries to run a command
    printf '{"model":{"display_name":"M #(touch /tmp/pwned)"},"context_window":{"used_percentage":42},"rate_limits":{"five_hour":{"used_percentage":23,"resets_at":%s},"seven_day":{"used_percentage":81,"resets_at":%s}}}' $((now + 7200)) $((now + 200000)) \
      | docker exec -i -u dev -e HM_WINDOW="$id" -e CLAUDE_CONFIG_DIR=/home/dev/.accounts/claude/default hm-win /opt/hm/usage.py claude
  }
  check "Claude's numbers are saved" usage
  check "the usage bar shows them" term 120x40 "hm window win -n agent" 'wait=context.* 42%' 'wait=5h.* 23%'
  check "text in them runs nothing" docker exec hm-win test ! -e /tmp/pwned

  check "the kernel stops what takes more than the cap, and the chooser says why" term 100x30 "hm window win" 'wait=menu' 'send=\x1cc' 'wait=c Claude' send=s 'wait=\$ ' \
    $'send=exec python3 -c "b\'x\' * (3 << 30)"\\r' 'wait=(?s)The shell was stopped because win reached its memory cap.*hm set win memory=SIZE'

  echo "== after a restart"
  check "stop and start" again win
  check "the cut-off conversation is offered" term 100x30 "hm window win" 'wait=Cut off by a restart' 'wait=claude'
  same "the skin and the icons are as before" "bg=#1f5b57,fg=#ffffff,bold off" sh -c "docker exec -u dev hm-win tmux -L hm show-options -gv @hm_badge \\; show-options -gv @hm_icons | paste -sd ' '"
  same "and not started by itself" "" root_in win sh -c 'grep -lz "^HM_WINDOW=" /proc/[0-9]*/environ 2>/dev/null; true'
}

# --- agents that work together. The model is made up, so none of this needs a login.

agents_project() {   # NAME [INIT-OPTION...]
  check "hm init $1" hm init "${@:2}" --yes --name "$1" --git-name T --git-email t@example.com
  bring "$1"
}
bring() { local f;   # into the project of whichever Docker DOCKER_HOST names
  for f in packaging/acpx-model.py packaging/acpx-directions.sh tests/test_qwen_models.py; do docker cp -q "$f" "hm-$1:/tmp/"; done; }
directions() {   # PROJECT MODE...: acpx-directions.sh in the project, with all that it says
  local out rc=0; out="$(hm run "$1" -- /tmp/acpx-directions.sh "${@:2}" 2>&1 </dev/null)" || rc=$?
  echo "$out"; return $rc
}
told() {   # NAME PROJECT MODE...: the same as a check. Its warnings are for people to read, so they are shown also when it passes
  local name="$1" out rc=0; shift
  out="$(directions "$@")" || rc=$?; grep -E '^(ok|NO|::warning)' <<<"$out"
  if [ $rc = 0 ]; then record PASS "$name" "$(grep -c '^ok ' <<<"$out") ok, $(grep -c '^::warning' <<<"$out") warnings"; else record FAIL "$name" "$out"; fi
}
serve() {   # PROJECT: made-up accounts, and their model until unserve; sets $dir
  dir="$(facts "$1" '{{.Config.WorkingDir}}')"
  docker exec -d -u dev -w "$dir" "hm-$1" /tmp/acpx-directions.sh serve
  retry 60 docker exec "hm-$1" sh -c 'test -e /tmp/acpx-model-serve.log && test -e "$1/.env"' _ "$dir"; sleep 1
}
unserve() { root_in "$1" pkill -f acpx-model.py; }

agents() {   # [isolated]: every tool gives work to every other
  local p=agents options=("$t/agents"); [ "${1:-}" != isolated ] || { p=iso; options=(--isolated); }
  install_hm; make_term; agents_project "$p" "${options[@]}"
  same "acpx has the pinned version" "$(sed -n 's/^  "version": "\(.*\)",$/\1/p' guest/tools/acpx.json)" hm run "$p" -- acpx --version
  check "Claude and Qwen find the skill" hm run "$p" -- sh -ec 'for d in /etc/claude-code/.claude ~/.agents; do grep "^name: hm-agents$" $d/skills/hm-agents/SKILL.md; done'
  same "the first process is Docker's init" docker-init hm run "$p" -- cat /proc/1/comm
  check "acpx can read the container's variables" hm run "$p" -- grep -z '^HM_DEV_UID=' /run/hm-environ
  same "and only root can change them" "0 644" root_in "$p" stat -c '%u %a' /run/hm-environ
  told "nine directions, keys and permissions" "$p" nine
  told "Antigravity's terminal sandbox" "$p" sandbox

  echo "== every way in"
  serve "$p"
  hello="acpx --format quiet qwen-work exec hello"
  same "hm run" "MODEL-SAYS ok" hm run "$p" -- $hello
  check "a shell of hm enter, with Tab" term 100x30 "hm enter $p" 'wait=\$ ' 'send=acpx claude-w\t' 'wait=claude-work' 'send=\x03' "send=$hello\\r" 'wait=MODEL-SAYS ok'
  check "a shell in hm window, with Tab" term 100x30 "hm window $p" 'wait=Start' 'send=s' 'wait=\$ ' 'send=acpx claude-w\t' 'wait=claude-work' 'send=\x03' "send=$hello\\r" 'wait=MODEL-SAYS ok'
  local c
  for c in claude qwen; do
    check "hm acp: an editor's $c gives work" bash -c "python3 packaging/acpx-model.py client --cwd '$dir' 'SHELL $hello' -- hm acp $p $c | tr '\n' ' ' | tee /dev/stderr | grep 'MODEL-SAYS got: .*MODEL-SAYS ok'"
  done
  local zone=UTC0; [ "$p" = agents ] || zone=none   # an isolated project does not get this machine's
  sudo ln -sfn /usr/share/zoneinfo/UTC /etc/localtime
  check "the time zone in hm window: $zone" term 100x30 "hm window $p -n zone" 'wait=Start' 'send=s' 'wait=\$ ' 'send=echo zone=${TZ-none}.\r' "wait=zone=$zone\."
  unserve "$p"
  . packaging/messages.sh; messages "$@"
}

agents_restart() {   # conversations go on, also those of workers that were busy
  install_hm; agents_project agents "$t/agents"
  told "workers, idle and busy" agents busy
  check "hm stop and start" again agents
  told "all of them go on after a restart" agents again restarted
  told "workers again" agents busy
  check "hm stop names the workers" bash -c "hm stop agents 2>&1 </dev/null | tee /dev/stderr | grep 'qwen@work'"
  docker rm -f hm-agents >/dev/null
  check "the container is made again" hm run agents -- true
  bring agents
  told "all of them go on in the new container" agents again recreated
}

qwen() {   # new models of the account's own servers reach Qwen Code, however it is started
  local p
  install_hm; make_term
  agents_project models "$t/models"
  check "the real Qwen Code: a running one, a new session of an editor, equal names" \
    hm run models -- env QWEN=launch QWEN_MODELS=/opt/hm/qwen-models python3 -W ignore /tmp/test_qwen_models.py
  agents_project models-iso --isolated
  for p in models models-iso; do
    echo "== $p"
    told "a worker of acpx" "$p" models
    serve "$p"
    settings=/home/dev/.accounts/qwen/work/settings.json
    docker exec -u dev "hm-$p" cp "$settings" /tmp/before
    fresh() { docker exec -u dev "hm-$p" sh -c "cp /tmp/before '$settings'; cp /tmp/before /home/dev/.accounts/qwen/default/settings.json"; }
    new_model() { retry 20 docker exec "hm-$p" grep addedByHm "/home/dev/.accounts/qwen/$1/settings.json"; }
    fresh; check "$p: hm run" hm run "$p" qwen@work -p hello;                                       check "$p: it gets the new model" new_model work
    fresh; check "$p: hm window" term 100x30 "hm window $p qwen@work" 'wait=qwen';               check "$p: it gets the new model" new_model work
    fresh; check "$p: hm acp" acp "$p" qwen@work;                                                   check "$p: it gets the new model" new_model work
    fresh; check "$p: plain qwen in hm enter" term 100x30 "hm enter $p" 'wait=\$ ' 'send=qwen -p hello\r' 'wait=MODEL-SAYS'; check "$p: it gets the new model" new_model default
    fresh; docker exec -u dev "hm-$p" touch /home/dev/.accounts/qwen/work/.hm-keep-models
    check "$p: turned off for an account" bash -c "hm run $p qwen@work -p hello && sleep 3 && ! docker exec hm-$p grep addedByHm $settings"
    unserve "$p"
  done
}

case "$section" in
  backup) install_hm; backup ;;
  core|isolated|window|agents|agents_restart|qwen|bases) "$section" "$@" ;;
  side|move) . packaging/side-by-side.sh; . packaging/move.sh; "$section" "$@" ;;
  git) git_logins ;;
  *) trap - EXIT; sed -n '4,5s/^# *//p' "$0" >&2; exit 1 ;;
esac
finished=1
