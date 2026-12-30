#!/usr/bin/env bash
# Tests hm init against real Git servers, and builds every preset base image.
set -euo pipefail
t="$(mktemp -d)"; chmod 755 "$t"
ip="$(docker network inspect bridge -f '{{(index .IPAM.Config 0).Gateway}}')"
cleanup() { for p in gh1 gitea1 forgejo1 gitea2 forgejo2 tty1; do hm down $p >/dev/null 2>&1 || true; done; docker rm -f srv-gitea srv-forgejo >/dev/null 2>&1 || true; }
trap cleanup EXIT
fail() { echo "FAILED: $*"; exit 1; }

echo "== refusals"
hm init "$t/x" --yes --image 'bad;image' 2>/dev/null && fail "bad image accepted"
hm init "$t/x" --yes --git-host gitea --git-url https://g.example 2>/dev/null && fail "missing token accepted"
hm init "$HOME" --yes 2>/dev/null && fail "home folder accepted"
for d in "$HOME" /; do
  out="$(cd "$d" && hm up . 2>&1)" && fail "hm up took $d"
  [ "$out" = "Pick a project folder, not $d: agents can edit everything in it." ] || fail "hm up in $d: $out"
done
hm init "$t/x" --yes --repo https://u:p@h/r 2>/dev/null && fail "login in address accepted"
[ ! -e "$t/x" ] || fail "a refused init left files"

echo "== interactive, without a repository"
printf '\n%s\n\n\n\nTest Person\ntest@example.com\nn\n2g\n3456\ny\n' "$t/tty1" > "$t/answers"
script -qec "hm init" /dev/null < "$t/answers" | tail -25
[ "$(docker exec hm-tty1 git config --global user.email)" = test@example.com ] || fail "commit email"
grep -q '127.0.0.1:3456' <<<"$(docker port hm-tty1)" || fail "port"
[ -z "$(docker ps -q --filter name=hm-tty1-docker)" ] || fail "Docker daemon started"
mem() { docker inspect -f '{{.HostConfig.Memory}} {{.HostConfig.MemorySwap}}' "hm-$1"; }
[ "$(mem tty1)" = "2147483648 2147483648" ] || fail "2g memory cap: $(mem tty1)"
sed -i 's/^HM_MEM=.*/HM_MEM=none/' ~/.config/harness-manager/tty1.env
hm up tty1 >/dev/null 2>&1
[ "$(mem tty1)" = "0 0" ] || fail "memory cap not removed: $(mem tty1)"

echo "== hm init in the home folder, and only Enter for the folder"
printf '\n\n' > "$t/answers"
shown="$(cd && script -qec "hm init --name home1 --image node --packages '' --git-host none --git-name T --git-email t@example.com --no-docker --memory none --ports ''" /dev/null < <(cat "$t/answers"; echo n))" || true
[[ "$shown" = *"Project folder [$HOME/ws/myproject]"*"Folder     $HOME/ws/myproject"* ]] || fail "hm init in the home folder: $shown"
[ ! -e "$HOME/ws/myproject" ] || fail "a no made the folder"

echo "== enter"
mkdir -p "$t/tty1/a/b"
[ "$(cd "$t/tty1/a/b" && hm enter -- pwd </dev/null)" = "$t/tty1/a/b" ] || fail "enter: same folder"
[ "$(cd / && hm enter tty1 -- pwd </dev/null)" = "$t/tty1" ] || fail "enter: by name"
hm down tty1 >/dev/null 2>&1
[ "$(cd "$t/tty1" && hm enter -- sh -c 'echo $HM_PROJECT' </dev/null 2>/dev/null)" = tty1 ] || fail "enter: start when stopped"
(cd "$t/tty1" && hm enter -- sh -c 'exit 7' </dev/null) && fail "enter: exit code"
(cd / && hm enter </dev/null 2>/dev/null) && fail "enter: outside a project"
printf 'echo in-$HM_PROJECT; exit\n' > "$t/keys"
shown="$(script -qec "hm enter tty1" /dev/null < "$t/keys")" && grep -q 'in-tty1' <<<"$shown" || fail "enter: interactive"

if [ -n "${GITHUB_REPO:-}" ]; then
  echo "== GitHub, private clone"
  HM_GIT_TOKEN="$GITHUB_REPO_TOKEN" hm init "$t/gh1" --yes --no-docker --git-host github \
    --repo "git@github.com:$GITHUB_REPO.git" --git-name T --git-email t@example.com | tail -5
  [ -f "$t/gh1/README.md" ] || fail "GitHub clone"
  docker exec -e HOME=/tmp hm-gh1 git ls-remote -q >/dev/null || fail "GitHub login with another HOME"
  for a in "git@github.com:$GITHUB_REPO.git" "ssh://git@github.com/$GITHUB_REPO.git"; do
    docker exec hm-gh1 git ls-remote -q "$a" >/dev/null || fail "GitHub over $a"
  done
fi

# Clones, pushes and fetches inside a project, over every kind of address.
every_address() {   # PROJECT URL
  local a
  for a in "$2/tester/demo.git" "git@$ip:tester/demo.git" "ssh://git@$ip/tester/demo.git" "ssh://git@$ip:2222/tester/demo.git"; do
    docker exec -e GIT_TERMINAL_PROMPT=0 "hm-$1" bash -ec 'd="$(mktemp -d)"; git clone -q "$1" "$d"; cd "$d"; date +%s%N > "$RANDOM$RANDOM"
      git add .; git -c user.name=T -c user.email=t@example.com commit -qm x; git push -q; git fetch -q' _ "$a" || fail "$1: $a"
    echo "$1: clone, push and fetch work with $a"
  done
}
server() {   # KIND IMAGE BINARY PORT
  local kind=$1 url="http://$ip:$4" tok
  echo "== $kind ($2)"
  docker run -d --name "srv-$kind" -p "$4:3000" -e GITEA__security__INSTALL_LOCK=true -e GITEA__server__ROOT_URL="$url/" \
    -e GITEA__server__SSH_DOMAIN="$ip" -e GITEA__server__SSH_PORT=2222 "$2" >/dev/null
  for _ in $(seq 60); do curl -fs "$url/api/v1/version" && break; sleep 2; done; echo
  docker exec -u git "srv-$kind" "$3" admin user create --admin --username tester --password 'Passw0rd!x' --email t@example.com --must-change-password=false >/dev/null
  tok="$(docker exec -u git "srv-$kind" "$3" admin user generate-access-token --username tester --token-name t --scopes write:repository,write:user --raw | tail -1)"
  curl -fsS -H "Authorization: token $tok" -H 'Content-Type: application/json' -d '{"name":"demo","private":true,"auto_init":true}' "$url/api/v1/user/repos" >/dev/null
  # Gitea tests the default folder and --memory none; Forgejo a given folder and no --memory.
  # Forgejo also gets an SSH address, which does not say that the website is on another port.
  local where=("$t/${kind}1") folder="$t/${kind}1" repo="ssh://git@$ip:2222/tester/demo.git"
  if [ "$kind" = gitea ]; then where=(--name gitea1 --memory none) folder="$HOME/ws/demo" repo="$url/tester/demo.git"; fi
  HM_GIT_TOKEN="$tok" hm init "${where[@]}" --yes --no-docker --image python --packages "file" \
    --git-host "$kind" --git-url "$url" --repo "$repo" --git-name T --git-email t@example.com | tee "$t/log" | tail -8
  [ -d "$folder/.git" ] || fail "$kind: not cloned into $folder"
  [ "$(mem "${kind}1")" = "0 0" ] || fail "$kind: memory is capped: $(mem "${kind}1")"
  if [ "$kind" = forgejo ] && ! docker exec hm-forgejo1 sh -c 'command -v fj' >/dev/null; then echo "::warning::fj not tested"
  elif grep -q '^Note: git works' "$t/log"; then docker exec "hm-${kind}1" sh -c 'gt auth login --help; fj auth add-token --help' || true; fail "$kind CLI login"; fi
  docker exec "hm-${kind}1" bash -ec 'date > new.txt; git add .; git commit -qm test; git push -q; python3 --version; command -v file'
  # The login must also reach Antigravity, which runs with a different HOME.
  docker exec -e HOME=/tmp "hm-${kind}1" git ls-remote -q | sed -n 1p
  every_address "${kind}1" "$url"

  echo "== $kind, logging in again"
  local both='cat ~/.config/git/config ~/.config/git/credentials' once
  once="$(docker exec "hm-${kind}1" sh -c "$both")"
  HM_GIT_TOKEN=0123456789012345678901234567890123456789 hm auth "${kind}1" "$kind" "$url" 2>"$t/err" && fail "$kind: wrong token accepted"
  grep -q 'did not accept that token' "$t/err" || fail "$kind: unclear message for a wrong token: $(cat "$t/err")"
  HM_GIT_TOKEN="$tok" hm auth "${kind}1" "$kind" "$url" | tee "$t/log"
  [ "$(docker exec "hm-${kind}1" sh -c "$both")" = "$once" ] || fail "$kind: logging in twice changed the Git settings"

  echo "== $kind, a token that was removed"
  HM_GIT_TOKEN="$(docker exec -u git "srv-$kind" "$3" admin user generate-access-token --username tester --token-name old --scopes write:repository,write:user --raw | tail -1)" \
    hm auth "${kind}1" "$kind" "$url" >/dev/null
  hm enter "${kind}1" -- git -C "$folder" fetch </dev/null || fail "$kind: the token does not work, so this tests nothing"
  curl -fsS -u 'tester:Passw0rd!x' -X DELETE "$url/api/v1/users/tester/tokens/old"
  for _ in 1 2; do
    hm enter "${kind}1" -- env GIT_TERMINAL_PROMPT=0 git -C "$folder" fetch </dev/null 2>"$t/err" && fail "$kind: the removed token still works"
    cat "$t/err"
    [ "$(grep -cxF "The login for $url does not work any more. It has probably expired or was removed. On the machine: hm auth ${kind}1 $kind $url" "$t/err")" = 1 ] || fail "$kind: git does not say how to log in again"
  done
  HM_GIT_TOKEN="$tok" hm auth "${kind}1" "$kind" "$url" >/dev/null; hm enter "${kind}1" -- git -C "$folder" fetch </dev/null || fail "$kind: logged in again, but git cannot fetch"

  echo "== $kind, logged in with its own command only"
  hm init "$t/${kind}2" --yes --no-docker --image python --packages "file" >/dev/null 2>&1 || fail "$kind: second project"
  docker exec -e GIT_TERMINAL_PROMPT=0 "hm-${kind}2" git ls-remote "$url/tester/demo.git" >/dev/null 2>&1 && fail "$kind: the login leaked into another project"
  if [ "$kind" = gitea ]; then echo "$tok" | docker exec -i hm-gitea2 gt auth login --host "$url" --with-token
  elif docker exec hm-forgejo2 sh -c 'command -v fj' >/dev/null; then echo "$tok" | docker exec -i hm-forgejo2 fj --host "$url" auth add-token
  else echo "::warning::fj not tested"; return; fi
  every_address "${kind}2" "$url"
  hm down "${kind}2" >/dev/null 2>&1; hm up "${kind}2" >/dev/null 2>&1
  every_address "${kind}2" "$url"
  if [ "$kind" = forgejo ]; then
    echo "== an image without fj"
    docker exec -u root hm-forgejo2 mv /opt/hm/bin/fj /opt/hm/fj
    docker exec hm-forgejo2 sh -c 'rm -r ~/.config/data ~/.config/git/config'
    HM_GIT_TOKEN="$tok" hm auth forgejo2 forgejo "$url" | tee "$t/log"
    grep -q 'fj command is missing' "$t/log" || fail "hm does not say that fj is missing"
    every_address forgejo2 "$url"
  fi
}
server gitea gitea/gitea:latest gitea 3101
server forgejo codeberg.org/forgejo/forgejo:10 forgejo 3102
docker exec hm-gitea1 gt auth status
if docker exec hm-forgejo1 sh -c 'command -v fj' >/dev/null; then docker exec hm-forgejo1 fj --host "http://$ip:3102" whoami; fi

echo "== logins stay in their project, and survive down/up"
docker exec hm-tty1 test ! -e /home/dev/.config/git/credentials || fail "login leaked"
hm down forgejo1 >/dev/null 2>&1; hm up forgejo1 >/dev/null 2>&1
docker exec hm-forgejo1 git ls-remote -q >/dev/null || fail "login lost"

echo "== other base images"
for b in go:'go version' rust:'cargo --version' java:'java -version' ubuntu:'cat /etc/os-release'; do
  n="base-${b%%:*}"
  hm init "$t/$n" --yes --no-docker --image "${b%%:*}" >"$t/log" 2>&1 || { tail -30 "$t/log"; fail "$n"; }
  docker exec "hm-$n" sh -c "${b#*:}" 2>&1 | sed -n 1p
  for h in claude qwen agy; do docker exec "hm-$n" harness $h --version >/dev/null || fail "$h on $n"; done
  hm down "$n" >/dev/null 2>&1; docker rmi "$(sed -n 's/^HM_BASE_IMAGE=//p' ~/.config/harness-manager/$n.env)" >/dev/null 2>&1 || true
  rm ~/.config/harness-manager/"$n".env
done
echo "all init tests passed"
