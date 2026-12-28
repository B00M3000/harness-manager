#!/usr/bin/env bash
# Tests the packaged hm on real Docker. Use a throwaway machine: it changes Docker's
# settings, and makes and removes projects. Build the package first.
#   packaging/it.sh core|isolated|git|agents [isolated]|agents_restart|qwen
#   packaging/it.sh window [BASE] | bases BASE... | upgrade [VERSION [COMMIT]]
# Every check is recorded and none stops the others. One failure fails the run.
set -uo pipefail
cd "$(dirname "$0")/.."
repo="$PWD" section="${1:-}"; shift || true
[ -n "${CI:-}${HM_THROWAWAY:-}" ] || { echo "This changes Docker's settings and removes projects. On a machine you can throw away: HM_THROWAWAY=1 $0 $section" >&2; exit 1; }
t="$(mktemp -d)"; chmod 755 "$t"
results=() finished=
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
retry() { local i; for i in $(seq "$1"); do "${@:2}" >/dev/null 2>&1 && return; sleep 1; done; "${@:2}"; }   # SECONDS COMMAND...
web() { curl -fsS --max-time 5 --retry 15 --retry-all-errors --retry-delay 1 "$@"; }
facts() { docker inspect -f "$2" "hm-$1"; }        # PROJECT FORMAT
root_in() { docker exec -u 0 -w / "hm-$1" "${@:2}"; }   # what an agent with sudo can do
docker_ready() { retry 90 hm run "$1" -- docker version; }
restart_docker() {   # systemd refuses after three starts in a minute, unless its count is reset
  sudo systemctl reset-failed docker.service 2>/dev/null; sudo systemctl restart docker; retry 60 docker version
}
again() { hm stop "$1" --yes && hm run "$1" -- true; }   # PROJECT
mounts() { facts "$1" '{{range .Mounts}}{{println .Type .RW .Destination}}{{end}}' | grep . | sort; }
acp() {     # PROJECT TOOL: only JSON may come out
  local out; out="$( (echo "$init_msg"; sleep 25) | timeout 90 hm acp "$1" "$2" 2>"$t/acp-$2.err")"
  if grep '"protocolVersion":1' <<<"$out" >/dev/null && ! grep -v '^{' <<<"$out"; then echo "answered"; return; fi
  echo "stdout: $out"; echo "stderr: $(tail -n 20 "$t/acp-$2.err")"; return 1
}
bridge_ip() { ip="$(docker network inspect bridge -f '{{(index .IPAM.Config 0).Gateway}}')"; }
install_hm() {
  check "install the package" sudo apt-get install -y -qq ./dist/harness-manager_*.deb
  check "hm setup" hm setup --yes
  # Here once with all of its output, and not hidden in the first hm init. Codeberg, where fj comes from, has outages.
  hm update tools > "$t/log" 2>&1 || { cat "$t/log"; echo "::warning::not every shared tool could be installed, see above"; }
  check "the shared tools are installed" bash -c "hm --version --verbose > '$t/log' && cat '$t/log' && grep '^claude .*[0-9]' '$t/log' && ! grep -v '^fj ' '$t/log' | grep 'not installed'"
  note docker "$(docker version -f '{{.Server.Version}}'), $(docker info -f '{{.Driver}} {{.SecurityOptions}}'), kernel $(uname -r)"
  check "Docker runs containers in a user namespace" bash -c "docker info -f '{{.SecurityOptions}}' | grep name=userns"
}

[ "${BASH_SOURCE[0]}" = "$0" ] || return 0   # packaging/break-out.sh uses only what is above

core() {
  local P="$HOME/priv/ws/proj" b n n2; mkdir -p "$P"; chmod 750 "$HOME/priv"
  sudo sysctl -q fs.inotify.max_user_instances=128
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
  same "a server of the machine, at $ip" "from the machine" hm run proj -- curl -fsS --retry 15 --retry-all-errors --retry-delay 1 "http://$ip:3999/"
  kill "$n"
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

  echo "== stop, start, rm"
  check "hm stop" hm stop proj --yes
  same "stopped" false facts proj '{{.State.Running}}'
  same "hm run starts it" up hm run proj -- echo up
  refuses "hm rm asks" "nothing was changed" hm rm proj
  check "hm rm" hm rm proj --yes
  check "hm rm keeps your folder" test -f "$P/dev.txt"
  check "hm rm keeps shared accounts" test -f "$HOME/.local/share/harness-manager/accounts/claude/one/.credentials.json"
  same "hm rm removes the rest" "" sh -c "docker ps -aq --filter label=hm.project=proj; docker volume ls -q --filter label=hm.project=proj; docker network ls -q --filter label=hm.project=proj"
}

isolated() {
  install_hm
  local shared="$HOME/.local/share/harness-manager/accounts/claude/shared"
  mkdir -p "$shared"; echo stand-in > "$shared/.credentials.json"
  refuses "a folder does not go with --isolated" folder hm init "$t/x" --yes --isolated --name x
  check "hm init --isolated" hm init --isolated --yes --name iso --repo https://github.com/octocat/Hello-World --git-name T --git-email t@example.com
  only_guest() { [ "$(mounts "$1" | grep -v '^volume ')" = "bind false /opt/hm" ] || { mounts "$1"; return 1; }; }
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
  local kind image bin port cli saved="$HOME/.local/share/harness-manager/git"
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

  echo "== after a restart"
  check "stop and start" again win
  check "the cut-off conversation is offered" term 100x30 "hm window win" 'wait=Cut off by a restart' 'wait=claude'
  same "the skin and the icons are as before" "bg=#1f5b57,fg=#ffffff,bold off" sh -c "docker exec -u dev hm-win tmux -L hm show-options -gv @hm_badge \\; show-options -gv @hm_icons | paste -sd ' '"
  same "and not started by itself" "" root_in win sh -c 'grep -lz "^HM_WINDOW=" /proc/[0-9]*/environ 2>/dev/null; true'
}

old_package() {   # VERSION COMMIT: the released .deb, or one built from the commit when there is none (0.1.0 has no files)
  local base="https://github.com/B00M3000/harness-manager/releases/download/v$1" d="$t/old"
  mkdir -p "$d/latest"
  if curl -fsSL --retry 5 -o "$d/latest/harness-manager.deb" "$base/harness-manager.deb" -o "$d/latest/SHA256SUMS" "$base/SHA256SUMS"; then echo "released package"
  else mkdir "$d/src"; git archive "$2" | tar -x -C "$d/src" && echo "$1" > "$d/src/VERSION" && "$d/src/packaging/build-deb.sh" && cp "$d/src/dist/latest/"* "$d/latest/"; fi
  (cd "$d/latest" && sha256sum --check SHA256SUMS)
}

# --- agents that work together. The model is made up, so none of this needs a login.

agents_project() {   # NAME [INIT-OPTION...]
  check "hm init $1" hm init "${@:2}" --yes --name "$1" --git-name T --git-email t@example.com
  bring "$1"
}
bring() { local f; for f in packaging/acpx-model.py packaging/acpx-directions.sh tests/test_qwen_models.py; do docker cp -q "$f" "hm-$1:/tmp/"; done; }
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
  same "acpx has the pinned version" "$(sed -n 's/^ACPX_VERSION=\([^ ]*\).*/\1/p' guest/update-tools.sh)" hm run "$p" -- acpx --version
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

upgrade() {   # [VERSION [COMMIT]]: from a release of 0.1 or 0.2, with projects and logins in it. COMMIT: before it is released
  local old="${1:-0.2.1}" url tok ip tool A="$HOME/.local/share/harness-manager/accounts"
  check "get v$old" old_package "$old" "${2:-v$old}"
  check "install v$old" sudo apt-get install -y -qq "$t/old/latest/harness-manager.deb"
  same "it is v$old" "$old" hm version
  check "its hm setup" hm setup

  echo "== projects and logins made with v$old"
  # The server keeps its data in a folder, to start it again after Docker has changed.
  bridge_ip; mkdir "$t/gitea"; server gitea gitea/gitea:latest gitea 3101 -v "$t/gitea:/data"
  check "a project" env HM_GIT_TOKEN="$tok" hm init "$HOME/it/app" --yes --name app --packages file --memory 1g --ports 3456 \
    --git-host gitea --git-url "$url" --repo "$url/tester/demo.git" --git-name T --git-email t@example.com
  check "a second one, without Docker" hm init "$HOME/it/plain" --yes --name plain --no-docker --git-name P --git-email p@example.com
  local own=''; if dpkg --compare-versions "$old" ge 0.2.3; then own=1   # from then on, a login made with gt itself works for git
    check "a login made with gt itself" bash -c "echo '$tok' | docker exec -i hm-plain gt auth login --host '$url' --with-token"
    check "git uses it" docker exec -e GIT_TERMINAL_PROMPT=0 hm-plain git ls-remote -q "$ssh/tester/demo.git"; fi
  check "stand-in logins" docker exec hm-app bash -ec '
    cd ~/.accounts
    for a in claude/default claude/work qwen/default agy/home; do mkdir -p $a; chmod 700 $a; echo "stand-in for $a" > $a/login; chmod 600 $a/login; done
    mkdir -p claude/work/projects/x; echo history > claude/work/projects/x/s.jsonl; ln -s login claude/work/link'
  echo work > "$HOME/it/app/uncommitted.txt"
  sums() { find . -type f -exec sha256sum {} + | LC_ALL=C sort -k 2; }
  docker exec -w /home/dev/.accounts hm-app bash -c "$(declare -f sums); sums" > "$t/accounts.before"
  docker exec -w /home/dev/.config hm-app bash -c "$(declare -f sums); sums" > "$t/config.before"
  check "the lists for comparing are complete" bash -c "grep claude/work/login '$t/accounts.before' && grep git/credentials '$t/config.before'"
  docker rm -f srv-gitea >/dev/null
  local talk=''; if dpkg --compare-versions "$old" ge 0.2.5; then talk=1   # after the lists, as this changes files of the accounts
    bring app; check "conversations with workers of acpx" docker exec -w "$HOME/it/app" hm-app /tmp/acpx-directions.sh busy
    docker exec hm-app pkill -f acpx; fi
  start_tool() {   # keeps running until its stdin is closed
    rm -f "$t/in"; mkfifo "$t/in"; docker exec -i hm-app harness --acp claude@work < "$t/in" > "$t/acp" 2>&1 & tool=$!
    exec 9> "$t/in"; echo "$init_msg" >&9; retry 60 grep protocolVersion "$t/acp"
  }
  start_tool; check "a tool is running" grep protocolVersion "$t/acp"

  echo "== install the new version"
  # Built with a high number, so this also works before the number is raised.
  cp -r "$repo" "$t/new"; echo 99.0.0 > "$t/new/VERSION"
  check "build the package" "$t/new/packaging/build-deb.sh"
  sed 's/^## Unreleased$/## 99.0.0 - 2030-01-01/' "$repo/CHANGELOG.md" > "$t/new/dist/latest/CHANGELOG.md"
  export HM_DOWNLOAD_URL="file://$t/new/dist/latest" HM_LATEST=99.0.0
  if [ -f /usr/share/harness-manager/update.sh ]; then
    refuses "hm update stops while a tool runs" "running" hm update --yes
    same "and installs nothing" "$old" hm version
    exec 9>&-; wait "$tool" 2>/dev/null
    hm update --yes </dev/null 2>&1 | tail -n 40   # installs; then the new version has questions, and no terminal
    same "hm update installs the new version" 99.0.0 hm version
    start_tool
  else
    install_new() { bash "$repo/install.sh" > "$t/log" 2>&1; cat "$t/log"; grep 'hm update' "$t/log"; }
    check "install.sh installs it and says to run hm update" install_new
  fi
  same "containers were left alone" "true true" bash -c "echo \$(docker inspect -f '{{.State.Running}}' hm-app hm-plain)"
  refuses "other commands say to run hm update" "hm update" hm run app claude --version

  echo "== the move"
  check "hm update --dry-run shows what happens" bash -c "hm update --dry-run | tee /dev/stderr | grep app"
  refuses "hm update asks first" "nothing was changed" hm update --stop-running
  refuses "hm update --yes does not cut off a running tool" "running" hm update --yes
  check "its container still runs" bash -c "docker inspect -f '{{.State.Running}}' hm-app | grep true"
  same "and Docker is as before" 0 bash -c "docker info -f '{{.SecurityOptions}}' | grep -c name=userns; true"
  check "hm update --yes --stop-running" hm update --yes --stop-running
  exec 9>&-; wait "$tool" 2>/dev/null
  check "Docker runs containers in a user namespace" bash -c "docker info -f '{{.SecurityOptions}}' | grep name=userns"
  new_sums() { (cd "$1" && sums); }
  new_sums "$A" > "$t/accounts.after"   # with more files than before: the tool that ran made some
  same "every login and its history came along" "" bash -c "grep -vxFf '$t/accounts.after' '$t/accounts.before' | sed 's/^/missing or changed: /'"
  same "logins are private" "600 700" bash -c "echo \$(stat -c %a '$A/claude/work/login' '$A/claude/work')"
  same "links came along" login readlink "$A/claude/work/link"
  check "hm update again changes nothing" hm update --yes
  check "hm setup changes nothing" hm setup --yes
  # --userns=host: only so that this test server finds its files under the same user as before.
  docker run -d --name srv-gitea --userns=host -p 3101:3000 -v "$t/gitea:/data" gitea/gitea:latest >/dev/null
  retry 120 curl -fs "$url/api/v1/version" || { echo "The Git server of this test did not start again:"; docker logs --tail 50 srv-gitea; }
  moved_projects

  echo "== back to 0.2, and forward again"
  docker rm -f srv-gitea >/dev/null
  refuses "hm update --undo asks" "nothing was changed" hm update --undo
  # What the owner changed since then stays.
  sudo python3 -c 'import json; p="/etc/docker/daemon.json"; d=json.load(open(p)); d["max-concurrent-downloads"]=5; json.dump(d, open(p, "w"))'
  check "hm update --undo" hm update --undo --yes --stop-running
  same "your own Docker setting stayed" 5 sudo python3 -c 'import json; d=json.load(open("/etc/docker/daemon.json")); assert "userns-remap" not in d; print(d["max-concurrent-downloads"])'
  check "the old volumes and containers are back" bash -c "docker volume inspect hm-accounts hm-app_git-auth && docker inspect hm-app-docker"
  check "the old settings are back" test -f "$HOME/.config/harness-manager/app.env"
  refuses "other commands say to run hm update again" "hm update" hm run app claude --version
  in_volume() { docker run --rm -v "$1:/v" busybox sh -c "$2"; }
  check "a newer login in 0.2" in_volume hm-accounts 'echo newer > /v/claude/work/login'
  check "a newer commit name in 0.2" in_volume hm-app_git-auth 'printf "[user]\n\tname = Later\n" >> /v/git/config'
  sed -i 's/^HM_PORTS=.*/HM_PORTS=3456 3457/' "$HOME/.config/harness-manager/app.env"
  check "hm update after an undo" hm update --yes --stop-running
  same "the newer login came along" newer cat "$A/claude/work/login"
  sed -i '/claude.work.login$/d' "$t/accounts.before"
  check "the project starts again" hm up app
  same "the newer commit name came along" Later hm enter app -- git config --global user.name
  same "the newer port came along" "127.0.0.1:3457 -> 3457" bash -c "hm ls app | grep -o '127.0.0.1:3457 -> 3457'"
  same "work in the project folder is still there" work hm enter app -- cat uncommitted.txt
  same "every login is still there" "" bash -c "cd '$A' && sha256sum --quiet --check '$t/accounts.before'"
  check "Git logins are still there" hm enter app -- test -s /home/dev/.config/git/credentials
  [ -z "$talk" ] || { bring app; told "the conversations with workers go on" app again moved; }
}

moved_projects() {
  echo "== the moved projects"
  check "hm ls" bash -c "hm ls | grep app && hm ls | grep plain"
  check "hm up, the old way to start" hm up app
  check "Docker inside is ready" docker_ready app
  same "work in the project folder" work hm enter app -- cat uncommitted.txt
  same "commit identity" t@example.com hm enter app -- git config --global user.email
  same "commit identity of the second project" p@example.com hm enter plain -- git config --global user.email
  root_in app bash -c "cd /home/dev/.config; $(declare -f sums); sums" > "$t/config.after"
  same "Git logins came along unchanged" "" bash -c "grep -vE ' ./git/config\$' '$t/config.before' | grep -vxFf '$t/config.after' | sed 's/^/missing or changed: /'"
  check "the Git login works" hm enter app -- git ls-remote -q
  [ -z "$own" ] || check "so does the one made with gt itself, for SSH addresses" hm enter plain -- env GIT_TERMINAL_PROMPT=0 git ls-remote -q "$ssh/tester/demo.git"
  check "saved package" hm enter app -- sh -c 'command -v file'
  same "both memory caps add up" 2147483648 facts app '{{.HostConfig.Memory}}'
  echo hi > "$HOME/it/app/index.html"; docker exec -d -u dev -w "$HOME/it/app" hm-app python3 -m http.server 3456 --bind 127.0.0.1
  same "saved port" hi web 127.0.0.1:3456/index.html
  same "no Docker where there was none" "" docker volume ls -q --filter name=hm-plain-docker
  check "hm run with a moved account" hm run app claude@work --version
  check "ACP with a moved account" acp app claude@work
  check "hm accounts, the old way to list" bash -c "hm accounts plain | grep claude@work"
  check "hm config, the old way to show settings" hm config app
  check "hm down, the old way to stop" hm down app --yes
}

case "$section" in
  core|isolated|window|agents|agents_restart|qwen|upgrade|bases) "$section" "$@" ;;
  git) git_logins ;;
  *) trap - EXIT; sed -n '4,5s/^# *//p' "$0" >&2; exit 1 ;;
esac
finished=1
