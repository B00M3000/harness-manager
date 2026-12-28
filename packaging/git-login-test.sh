#!/usr/bin/env bash
# Tests git-login with real git against a small server that only looks like Forgejo.
# Needs git, jq, curl and python3, but no Docker. init-test.sh tests the real servers.
# With TOOLS=DIR it uses the real fj and gt from that folder, instead of a stand-in for fj.
set -euo pipefail
cd "$(dirname "$0")/.."
t="$(mktemp -d)"; server=
trap 'kill $server 2>/dev/null || true; rm -rf "$t"' EXIT
fail() { echo "FAILED: $*" >&2; exit 1; }
unset XDG_CONFIG_HOME XDG_DATA_HOME GIT_ASKPASS SSH_ASKPASS GITEA_TOKEN GH_TOKEN GITHUB_TOKEN
export HOME="$t/home" GIT_TERMINAL_PROMPT=0 GIT_SSH_COMMAND=false
export GIT_CONFIG_GLOBAL="$HOME/.config/git/config" GIT_CONFIG_SYSTEM="$t/system"
mkdir -p "$HOME/.config/git" "$t/bin" "$t/tools"
cp git-login "$t/tools/"
for x in fj gt; do
  [ -z "${TOOLS:-}" ] || cp "$TOOLS/$x" "$t/tools/"
  printf '#!/bin/sh\nexec %s/tools/git-login run %s "$@"\n' "$t" "$x" > "$t/bin/$x"
done
[ -n "${TOOLS:-}" ] || cat > "$t/tools/fj" <<'S'
#!/bin/sh
# fj --host URL auth add-token | fj auth logout HOST
d="$XDG_DATA_HOME/forgejo-cli"; mkdir -p "$d"
if [ "$2" = logout ]; then rm -f "$d/keys.json"; exit; fi
[ ! -e "$d/keys.json" ] || { echo "already exists" >&2; exit; }
read -r token; h="${2#*://}"
printf '{"hosts":{"%s":{"type":"Application","token":"%s"}},"aliases":{},"default_ssh":[]}' "${h%/}" "$token" > "$d/keys.json"
S
chmod +x "$t"/bin/* "$t"/tools/*; export PATH="$t/bin:$PATH"
gl() { "$t/tools/git-login" "$@"; }
git config --system credential.helper "$t/tools/git-login"
git config --global user.name T; git config --global user.email t@example.com
git config --global init.defaultBranch main

cat > "$t/server.py" <<'S'
import base64, json, os, subprocess, sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
root, ports, log = sys.argv[1], sys.argv[2], sys.argv[3]
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def reply(self, code, body=b"", headers=()):
        self.send_response(code)
        for k, v in headers: self.send_header(k, v)
        self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
    def do_GET(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        good = open(root + "/token").read().strip()
        kind, _, value = (self.headers.get("Authorization") or "").partition(" ")
        if kind == "Basic": value = base64.b64decode(value).decode().partition(":")[2]
        path, _, query = self.path.partition("?")
        if value: open(log, "a").write(path + "\n")
        port = self.server.server_port
        repo = {"full_name": "me/demo", "ssh_url": open(root + "/ssh").read().strip() + "me/demo.git"}
        api = {"/api/v1/version": {"version": "28.0.0"}, "/api/v1/user": {"id": 1, "login": "me", "username": "me"},
               "/api/v1/repos/search": {"ok": True, "data": [repo]}}
        if path == "/api/v1/version": return self.reply(200, json.dumps(api[path]).encode())
        if value != good: return self.reply(401, b"{}", [("WWW-Authenticate", 'Basic realm="x"')])
        if path in api: return self.reply(200, json.dumps(api[path]).encode(), [("Content-Type", "application/json")])
        if path.startswith("/api/"): return self.reply(404)
        env = dict(os.environ, GIT_PROJECT_ROOT=root, GIT_HTTP_EXPORT_ALL="1", REMOTE_USER="me", PATH_INFO=path,
                   QUERY_STRING=query, REQUEST_METHOD=self.command, CONTENT_TYPE=self.headers.get("Content-Type", ""),
                   CONTENT_LENGTH=str(len(body)), HTTP_CONTENT_ENCODING=self.headers.get("Content-Encoding", ""))
        out = subprocess.run(["git", "http-backend"], input=body, env=env, stdout=subprocess.PIPE).stdout
        head, _, rest = out.partition(b"\r\n\r\n")
        headers = [l.split(": ", 1) for l in head.decode().split("\r\n") if l]
        code = next((int(v.split()[0]) for k, v in headers if k == "Status"), 200)
        self.reply(code, rest, [h for h in headers if h[0] != "Status"])
    do_POST = do_GET
s = ThreadingHTTPServer(("127.0.0.1", 0), H)
open(ports, "w").write(str(s.server_port)); s.serve_forever()
S
mkdir -p "$t/srv/me"; git init -q --bare "$t/srv/me/demo.git"
echo good-token > "$t/srv/token"; echo ssh://git@127.0.0.1:2222/ > "$t/srv/ssh"; : > "$t/seen"
python3 -I "$t/server.py" "$t/srv" "$t/port" "$t/seen" & server=$!
for _ in $(seq 50); do [ -s "$t/port" ] && break; sleep 0.1; done
port="$(cat "$t/port")" url="http://127.0.0.1:$(cat "$t/port")"

ask() { printf 'protocol=%s\nhost=%s\n%s\n' "$1" "$2" "${3:-}" | gl get; }
push() {   # WHAT ADDRESS
  local d="$t/work-$RANDOM$RANDOM"
  git clone -q "$2" "$d" 2>"$t/err" || { cat "$t/err"; fail "$1: clone $2"; }
  date +%N > "$d/$RANDOM$RANDOM"; git -C "$d" add .; git -C "$d" commit -qm x
  git -C "$d" push -q origin HEAD:main || fail "$1: push $2"
  git -C "$d" fetch -q || fail "$1: fetch $2"
}
every_address() { push "$1" "$url/me/demo.git"; push "$1" git@127.0.0.1:me/demo.git; push "$1" ssh://git@127.0.0.1/me/demo.git; push "$1" ssh://git@127.0.0.1:2222/me/demo.git; }
fresh() { rm -rf "$HOME/.config/data" "$HOME/.config/gitea-cli" "$HOME/.config/git/credentials"; cp "$t/clean" "$GIT_CONFIG_GLOBAL"; }
cp "$GIT_CONFIG_GLOBAL" "$t/clean"

echo "== no login"
[ -z "$(ask https git.example.com 2>&1)" ] || fail "it speaks without a login"
gl sync; cmp "$t/clean" "$GIT_CONFIG_GLOBAL" || fail "sync changed something without a login"
git clone -q "$url/me/demo.git" "$t/none" 2>/dev/null && fail "the test server needs no login"

echo "== fj logged in by its own command only"
echo good-token | fj --host "$url" auth add-token >/dev/null 2>&1
every_address "fj only"
[[ "$(ask http "127.0.0.1:$port")" = *password=good-token* ]] || fail "no answer for the server"
for other in "http 127.0.0.1" "http 127.0.0.1:1$port" "https example.com" "http x127.0.0.1:$port" "ftp 127.0.0.1:$port" "http 127.0.0.1:$port/x"; do
  [ -z "$(ask $other 2>&1)" ] || fail "it gave the token to $other"
done
[ -z "$(printf 'protocol=http\nhost=127.0.0.1:%s\n\n' "$port" | gl store; printf 'protocol=http\nhost=127.0.0.1:%s\n\n' "$port" | gl erase)" ] || fail "it answers more than get"
cp "$GIT_CONFIG_GLOBAL" "$t/once"; gl sync; gl sync all; cmp "$t/once" "$GIT_CONFIG_GLOBAL" || fail "sync twice changed the settings"
fj auth logout "127.0.0.1:$port" >/dev/null 2>&1
[ -z "$(ask http "127.0.0.1:$port" 2>&1)" ] || fail "it still answers after fj logged out"

echo "== a login without a port goes over https only"
mkdir -p "$HOME/.config/data/forgejo-cli"
echo '{"hosts":{"git.example.com":{"type":"Application","token":"secret"}}}' > "$HOME/.config/data/forgejo-cli/keys.json"
[ -z "$(ask http git.example.com)" ] || fail "token over plain http"
[[ "$(ask https Git.Example.com:443 username=alice)" = $'username=alice\npassword=secret' ]] || fail "https, capitals and default port"
[ -z "$(ask https git.example.com.evil.example)$(ask https example.com)" ] || fail "token for another host"

echo "== hm auth"
fresh
echo wrong-token | gl login forgejo "$url" 2>"$t/err" && fail "a wrong token was accepted"
grep -q 'did not accept that token' "$t/err" || fail "unclear message for a wrong token: $(cat "$t/err")"
echo good-token | gl login forgejo http://127.0.0.1:9 2>"$t/err" && fail "no server, but logged in"
grep -q 'could not reach' "$t/err" || fail "unclear message without a server"
cmp "$t/clean" "$GIT_CONFIG_GLOBAL" || fail "a refused login changed the settings"
echo good-token | gl login forgejo "$url" | tee "$t/log"; grep -q Note: "$t/log" && fail "fj login"
every_address "hm auth"
cp "$GIT_CONFIG_GLOBAL" "$t/once"; echo good-token | gl login forgejo "$url" >/dev/null
cmp "$t/once" "$GIT_CONFIG_GLOBAL" || fail "a second login left duplicates in the settings: $(diff "$t/once" "$GIT_CONFIG_GLOBAL")"
echo newer-token > "$t/srv/token"; echo newer-token | gl login forgejo "$url" >/dev/null
[ "$(wc -l < "$HOME/.config/git/credentials")" = 1 ] || fail "a second login left an old one"
grep -q newer-token "$HOME/.config/data/forgejo-cli/keys.json" || fail "fj kept its old token"
every_address "a second hm auth"

echo "== a newer login made with fj replaces a refused one"
echo newest > "$t/srv/token"; fj auth logout "127.0.0.1:$port" >/dev/null 2>&1; echo newest | fj --host "$url" auth add-token >/dev/null 2>&1
every_address "newer fj login"

echo "== without fj, and sent into an older container"
fresh; mkdir "$t/few"; for x in bash git jq curl sed env; do ln -s "$(command -v $x)" "$t/few/"; done
echo newest | (cd / && env GIT_CONFIG_SYSTEM=/dev/null PATH="$t/few" bash -c "$(cat "$OLDPWD/git-login")" git-login login forgejo "$url") | tee "$t/log"
grep -q 'fj command is missing' "$t/log" || fail "it does not say that fj is missing"
(export GIT_CONFIG_SYSTEM=/dev/null; every_address "without fj")

echo "== addresses of other servers"
echo git@github.com: > "$t/srv/ssh"; fresh; gl login forgejo "$url" <<<newest >/dev/null
git config --global --get-regexp insteadof | grep -q github && fail "a server claimed GitHub's addresses"
gl rewrite https://github.com
[ "$(git ls-remote --get-url git@github.com:a/b.git)" = https://github.com/a/b.git ] || fail "GitHub address"
[ "$(git ls-remote --get-url git@gitlab.com:a/b.git)" = git@gitlab.com:a/b.git ] || fail "another server's address changed"
gl rewrite http://127.0.0.1:9 keep; [ "$(git ls-remote --get-url git@127.0.0.1:a/b)" = "$url/a/b" ] || fail "sync moved an address"
gl rewrite http://127.0.0.1:9; [ "$(git ls-remote --get-url git@127.0.0.1:a/b)" = http://127.0.0.1:9/a/b ] || fail "the newest login does not win"

if [ -n "${TOOLS:-}" ]; then
  echo "== gt logged in by its own command only"
  echo ssh://git@127.0.0.1:2222/ > "$t/srv/ssh"; fresh
  gt auth login --host "$url" --with-token <<<newest
  every_address "gt only"
  [ -z "$(ask http 127.0.0.1 2>&1)$(ask https example.com 2>&1)" ] || fail "gt's token went to another host"
  fresh; for _ in 1 2; do gl login gitea "$url" <<<newest | tee "$t/log"; grep -q Note: "$t/log" && fail "gt login"; done
  every_address "hm auth gitea"
fi
echo "git-login test passed"
