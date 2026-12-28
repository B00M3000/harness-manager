#!/usr/bin/env bash
# Tests hm init against real Git servers, and builds every preset base image.
set -euo pipefail
t="$(mktemp -d)"; chmod 755 "$t"
ip="$(docker network inspect bridge -f '{{(index .IPAM.Config 0).Gateway}}')"
cleanup() { for p in gh1 gitea1 forgejo1 tty1; do hm down $p >/dev/null 2>&1 || true; done; docker rm -f srv-gitea srv-forgejo >/dev/null 2>&1 || true; }
trap cleanup EXIT
fail() { echo "FAILED: $*"; exit 1; }

echo "== refusals"
hm init "$t/x" --yes --image 'bad;image' 2>/dev/null && fail "bad image accepted"
hm init "$t/x" --yes --git-host gitea --git-url https://g.example 2>/dev/null && fail "missing token accepted"
hm init "$HOME" --yes 2>/dev/null && fail "home folder accepted"
hm init "$t/x" --yes --repo https://u:p@h/r 2>/dev/null && fail "login in address accepted"
for p in 'a;id' '$(id)' '`id`' 'a|b' 'a&b' '*' '-y' '@core' 'a /etc/x.rpm' $'a\nb'; do
  hm init "$t/x" --yes --packages "$p" 2>/dev/null && fail "bad package '$p' accepted"
done
[ ! -e "$t/x" ] || fail "a refused init left files"

echo "== interactive, without a repository"
printf '\n%s\n\n\n\nTest Person\ntest@example.com\nn\n2g\n3456\ny\n' "$t/tty1" > "$t/answers"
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

echo "== other base images"
for b in go:'go version' rust:'cargo --version' java:'java -version' ubuntu:'cat /etc/os-release' fedora:'cat /etc/fedora-release'; do
  n="base-${b%%:*}" extra=
  [ "$n" != base-fedora ] || extra="ImageMagick nss_wrapper"   # capitals and _ in names
  hm init "$t/$n" --yes --no-docker --image "${b%%:*}" --packages "$extra" >"$t/log" 2>&1 || { tail -30 "$t/log"; fail "$n"; }
  docker exec "hm-$n" sh -c "${b#*:}" 2>&1 | sed -n 1p
  for h in claude qwen agy; do docker exec "hm-$n" harness $h --version >/dev/null || fail "$h on $n"; done
  if [ "$n" = base-fedora ]; then
    docker exec -e HM_PROJECT="$n" "hm-$n" bash -ec '
      gh --version; gt --version; docker --version; rpm -q ImageMagick nss_wrapper; magick -version
      if command -v fj; then
        fj version
        fj --host https://codeberg.org repo view forgejo-contrib/forgejo-cli || echo "::warning::fj could not read Codeberg"
      fi
      find --version; which tar xz gcc make; python3 -m venv /tmp/venv
      git init -q .; git config user.name T; git config user.email t@example.com
      date > new.txt; git add .; git commit -qm test
      # HTTPS from Git, curl and a Go program use the system certificates.
      git ls-remote -q https://github.com/git/git HEAD; curl -fsSo /dev/null https://github.com
      GH_TOKEN=x gh api user 2>&1 | grep "HTTP 401"
      bash -ic "echo \"\$PS1\"; command -v claude; id"' >"$t/log" 2>&1 || { cat "$t/log"; fail "tools on $n"; }
    cat "$t/log"
    grep -qF "[$n]" "$t/log" || fail "prompt on $n"
    [ "$(stat -c %u:%g "$t/$n/new.txt")" = "$(id -u):$(id -g)" ] || fail "file owner on $n"
  fi
  hm down "$n" >/dev/null 2>&1; docker rmi "$(sed -n 's/^HM_BASE_IMAGE=//p' ~/.config/harness-manager/$n.env)" >/dev/null 2>&1 || true
  rm ~/.config/harness-manager/"$n".env
done
echo "== unsupported base image"
hm init "$t/base-alpine" --yes --no-docker --image alpine:3 >"$t/log" 2>&1 && fail "alpine accepted"
grep -q 'neither apt-get nor dnf' "$t/log" || { tail -30 "$t/log"; fail "unclear error for alpine"; }
rm ~/.config/harness-manager/base-alpine.env
echo "all init tests passed"
