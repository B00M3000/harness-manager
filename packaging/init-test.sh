#!/usr/bin/env bash
# Tests hm init against real Git servers, and builds every preset base image.
set -euo pipefail
t="$(mktemp -d)"; chmod 755 "$t"
ip="$(docker network inspect bridge -f '{{(index .IPAM.Config 0).Gateway}}')"
cleanup() { for p in gh1 gitea1 forgejo1 tty1 iso1 iso2; do hm down $p >/dev/null 2>&1 || true; done; docker rm -f srv-gitea srv-forgejo >/dev/null 2>&1 || true; }
trap cleanup EXIT
fail() { echo "FAILED: $*"; exit 1; }

echo "== refusals"
hm init "$t/x" --yes --image 'bad;image' 2>/dev/null && fail "bad image accepted"
hm init "$t/x" --yes --git-host gitea --git-url https://g.example 2>/dev/null && fail "missing token accepted"
hm init "$HOME" --yes 2>/dev/null && fail "home folder accepted"
hm init "$t/x" --yes --repo https://u:p@h/r 2>/dev/null && fail "login in address accepted"
hm init "$t/x" --yes --isolated 2>"$t/err" && fail "folder accepted with --isolated"
grep -q 'not in a folder' "$t/err" || fail "--isolated with a folder: unclear message"
hm init --yes --isolated 2>/dev/null && fail "--isolated without a name accepted"
[ ! -e "$t/x" ] || fail "a refused init left files"

echo "== interactive, without a repository"
printf '\n\n%s\n\n\n\nTest Person\ntest@example.com\nn\n2g\n3456\ny\n' "$t/tty1" > "$t/answers"
script -qec "hm init" /dev/null < "$t/answers" | tail -25
[ "$(docker exec hm-tty1 git config --global user.email)" = test@example.com ] || fail "commit email"
docker port hm-tty1 | grep -q '127.0.0.1:3456' || fail "port"
[ -z "$(docker ps -q --filter name=hm-tty1-docker)" ] || fail "Docker daemon started"
mem() { docker inspect -f '{{.HostConfig.Memory}} {{.HostConfig.MemorySwap}}' "hm-$1"; }
[ "$(mem tty1)" = "2147483648 2147483648" ] || fail "2g memory cap: $(mem tty1)"
sed -i 's/^HM_MEM=.*/HM_MEM=none/' ~/.config/harness-manager/tty1.env
hm up tty1 >/dev/null 2>&1
[ "$(mem tty1)" = "0 0" ] || fail "memory cap not removed: $(mem tty1)"

echo "== enter"
mkdir -p "$t/tty1/a/b"
[ "$(cd "$t/tty1/a/b" && hm enter -- pwd </dev/null)" = "$t/tty1/a/b" ] || fail "enter: same folder"
[ "$(cd / && hm enter tty1 -- pwd </dev/null)" = "$t/tty1" ] || fail "enter: by name"
hm down tty1 >/dev/null 2>&1
[ "$(cd "$t/tty1" && hm enter -- sh -c 'echo $HM_PROJECT' </dev/null 2>/dev/null)" = tty1 ] || fail "enter: start when stopped"
(cd "$t/tty1" && hm enter -- sh -c 'exit 7' </dev/null) && fail "enter: exit code"
(cd / && hm enter </dev/null 2>/dev/null) && fail "enter: outside a project"
printf 'echo in-$HM_PROJECT; exit\n' > "$t/keys"
script -qec "hm enter tty1" /dev/null < "$t/keys" | grep -q 'in-tty1' || fail "enter: interactive"

if [ -n "${GITHUB_REPO:-}" ]; then
  echo "== GitHub, private clone"
  HM_GIT_TOKEN="$GITHUB_REPO_TOKEN" hm init "$t/gh1" --yes --no-docker --git-host github \
    --repo "git@github.com:$GITHUB_REPO.git" --git-name T --git-email t@example.com | tail -5
  [ -f "$t/gh1/README.md" ] || fail "GitHub clone"
  docker exec -e HOME=/tmp hm-gh1 git ls-remote -q >/dev/null || fail "GitHub login with another HOME"
fi

server() {   # KIND IMAGE BINARY PORT
  local kind=$1 url="http://$ip:$4" tok
  echo "== $kind ($2)"
  docker run -d --name "srv-$kind" -p "$4:3000" -e GITEA__security__INSTALL_LOCK=true -e GITEA__server__ROOT_URL="$url/" "$2" >/dev/null
  for _ in $(seq 60); do curl -fs "$url/api/v1/version" && break; sleep 2; done; echo
  docker exec -u git "srv-$kind" "$3" admin user create --admin --username tester --password 'Passw0rd!x' --email t@example.com --must-change-password=false >/dev/null
  tok="$(docker exec -u git "srv-$kind" "$3" admin user generate-access-token --username tester --token-name t --scopes write:repository,write:user --raw | tail -1)"
  curl -fsS -H "Authorization: token $tok" -H 'Content-Type: application/json' -d '{"name":"demo","private":true,"auto_init":true}' "$url/api/v1/user/repos" >/dev/null
  # Gitea tests the default folder and --memory none; Forgejo a given folder and no --memory.
  local where=("$t/${kind}1") folder="$t/${kind}1"
  if [ "$kind" = gitea ]; then where=(--name gitea1 --memory none) folder="$HOME/ws/demo"; fi
  HM_GIT_TOKEN="$tok" hm init "${where[@]}" --yes --no-docker --image python --packages "file" \
    --git-host "$kind" --git-url "$url" --repo "$url/tester/demo.git" --git-name T --git-email t@example.com | tee "$t/log" | tail -8
  [ -d "$folder/.git" ] || fail "$kind: not cloned into $folder"
  [ "$(mem "${kind}1")" = "0 0" ] || fail "$kind: memory is capped: $(mem "${kind}1")"
  if [ "$kind" = forgejo ] && ! docker exec hm-forgejo1 sh -c 'command -v fj' >/dev/null; then echo "::warning::fj not tested"
  elif grep -q '^Note: git works' "$t/log"; then docker exec "hm-${kind}1" sh -c 'gt auth login --help; fj auth add-token --help' || true; fail "$kind CLI login"; fi
  docker exec "hm-${kind}1" bash -ec 'date > new.txt; git add .; git commit -qm test; git push -q; python3 --version; command -v file'
  # The login must also reach Antigravity, which runs with a different HOME.
  docker exec -e HOME=/tmp "hm-${kind}1" git ls-remote -q | sed -n 1p
}
server gitea gitea/gitea:latest gitea 3101
server forgejo codeberg.org/forgejo/forgejo:10 forgejo 3102
docker exec hm-gitea1 gt auth status
if docker exec hm-forgejo1 sh -c 'command -v fj' >/dev/null; then docker exec hm-forgejo1 fj --host "http://$ip:3102" whoami; fi

echo "== logins stay in their project, and survive down/up"
docker exec hm-tty1 test ! -e /home/dev/.config/git/credentials || fail "login leaked"
hm down forgejo1 >/dev/null 2>&1; hm up forgejo1 >/dev/null 2>&1
docker exec hm-forgejo1 git ls-remote -q >/dev/null || fail "login lost"

echo "== isolated"
# grep without -q below: -q closes the pipe early, which fails under pipefail.
url="http://$ip:3101"
tok="$(docker exec -u git srv-gitea gitea admin user generate-access-token --username tester --token-name iso --scopes write:repository,write:user --raw | tail -1)"
HM_GIT_TOKEN="$tok" hm init --isolated --yes --name iso1 --git-host gitea --git-url "$url" --repo "$url/tester/demo.git" \
  --git-name T --git-email t@example.com > "$t/log" || { tail -30 "$t/log"; fail "isolated init"; }
tail -12 "$t/log"; grep -q 'volume hm-iso1_code' "$t/log" || fail "summary does not say where the code is"
c=/isolated/iso1
only_volumes() {   # CONTAINER...
  local n types
  for n in "$@"; do
    types="$(docker inspect -f '{{range .Mounts}}{{println .Type}}{{end}}' "$n" | sort -u | grep .)"
    [ "$types" = volume ] || fail "$n has a host mount: $types"
  done
}
only_volumes hm-iso1 hm-iso1-docker
for n in hm-iso1 hm-iso1-docker; do
  docker inspect -f '{{range .Mounts}}{{println .Name .Destination}}{{end}}' $n | grep -x "hm-iso1_code $c" >/dev/null || fail "$n: code volume"
done
[ ! -e "$c" ] || fail "a host folder was created"
docker exec hm-iso1 bash -ec 'test -f README.md; echo unpushed > work.txt; git add .; git commit -qm iso; git push -q'

echo "== isolated: Docker inside sees the code, and can write to it"
docker exec hm-iso1 bash -ec '
  printf "FROM busybox\nCOPY work.txt /w\nCMD [\"cat\",\"/w\"]\n" > Dockerfile
  docker build -q -t t . >/dev/null
  [ "$(docker run --rm t)" = unpushed ]
  docker run --rm -v "$PWD:/app" -w /app busybox sh -c "cat work.txt > nested.txt"
  [ "$(cat nested.txt)" = unpushed ]; echo more >> nested.txt' || fail "nested Docker"

echo "== isolated: harness logins are not shared"
docker exec hm-iso1 sh -c 'echo iso > ~/.accounts/iso-marker'
docker exec hm-tty1 sh -c 'echo shared > ~/.accounts/shared-marker'
docker exec hm-iso1 test ! -e /home/dev/.accounts/shared-marker || fail "isolated project sees the shared logins"
docker exec hm-tty1 test ! -e /home/dev/.accounts/iso-marker || fail "isolated login leaked"
docker exec hm-gitea1 test -e /home/dev/.accounts/shared-marker || fail "normal projects no longer share logins"

echo "== isolated: commands by name, and a host folder with the same path"
docker exec hm-iso1 mkdir -p sub
sudo mkdir -p "$c/sub"; sudo chown -R "$(id -u)" /isolated
[ "$(cd "$t/tty1/a" && hm enter iso1 -- pwd </dev/null)" = "$c" ] || fail "enter from another project"
[ "$(cd "$c/sub" && hm enter iso1 -- pwd </dev/null)" = "$c" ] || fail "enter from a folder with the same path"
(cd "$c" && hm enter -- true </dev/null 2>/dev/null) && fail "a host folder matched an isolated project"
hm up "$c" >/dev/null 2>&1 && fail "a host folder took over an isolated project"
hm init "$c" --yes --no-docker >/dev/null 2>&1 && fail "init on a host folder took over an isolated project"
hm config iso1 | grep -x HM_ISOLATED=1 >/dev/null || fail "setting not saved"
docker exec hm-iso1 harness claude@one --version >/dev/null
hm accounts iso1 | grep -x 'claude@one' >/dev/null || fail "accounts"
script -qec "hm run iso1 claude --version" /dev/null </dev/null | grep '[0-9]' >/dev/null || fail "run"
HM_GIT_TOKEN="$tok" hm auth iso1 gitea "$url" | grep 'Logged in' >/dev/null || fail "auth"
init='{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":1,"clientCapabilities":{}}}'
out="$( (echo "$init"; sleep 15) | timeout 40 hm acp iso1 claude 2>/dev/null || true)"
grep -q '"protocolVersion":1' <<<"$out" || fail "acp: $out"
hm build iso1 >"$t/log" 2>&1 || { tail -30 "$t/log"; fail "build"; }

echo "== isolated: code survives down and up"
hm down iso1 2>/dev/null | grep hm-iso1_code >/dev/null || fail "down does not say where the code is"
hm up iso1 >/dev/null 2>&1 || fail "up by name"
[ "$(docker exec hm-iso1 cat work.txt nested.txt | tr '\n' ' ')" = "unpushed unpushed more " ] || fail "code lost"
docker exec hm-iso1 test -e /home/dev/.accounts/iso-marker || fail "login lost"
only_volumes hm-iso1 hm-iso1-docker
hm down iso1 >/dev/null 2>&1
[ "$(cd / && hm enter iso1 -- pwd </dev/null 2>/dev/null)" = "$c" ] || fail "enter starts it"
sudo rm -rf /isolated

echo "== isolated, with questions"
printf '\ny\niso2\n\n\n\nTest Person\ntest@example.com\n\n\n\ny\n' > "$t/answers"
script -qec "hm init" /dev/null < "$t/answers" | tail -25
only_volumes hm-iso2
docker exec hm-iso2 sh -c 'pwd; touch ok' | grep -x /isolated/iso2 >/dev/null || fail "isolated, with questions"
[ -z "$(docker ps -q --filter name=hm-iso2-docker)" ] || fail "Docker should be off unless asked for"

echo "== settings from before HM_ISOLATED still work"
hm down tty1 >/dev/null 2>&1; sed -i /HM_ISOLATED/d ~/.config/harness-manager/tty1.env
hm up tty1 >/dev/null 2>&1 || fail "old settings"
docker inspect -f '{{range .Mounts}}{{println .Type .Source .Destination}}{{end}}' hm-tty1 | grep -x "bind $t/tty1 $t/tty1" >/dev/null || fail "normal project lost its folder"
docker exec hm-tty1 test -e /home/dev/.accounts/shared-marker || fail "normal project lost the shared logins"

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
