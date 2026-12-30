#!/usr/bin/env bash
# Tests git-login with real git against a small server that only looks like Forgejo.
# Needs git, jq, curl and python3, but no Docker. it.sh tests the real servers.
# With TOOLS=DIR it uses the real fj and gt from that folder, instead of stand-ins.
set -euo pipefail
cd "$(dirname "$0")/.."
t="$(mktemp -d)"; server=
trap 'kill $server 2>/dev/null || true; rm -rf "$t"' EXIT
fail() { echo "FAILED: $*" >&2; exit 1; }
unset XDG_CONFIG_HOME XDG_DATA_HOME GIT_ASKPASS SSH_ASKPASS GITEA_TOKEN GH_TOKEN GITHUB_TOKEN
export HOME="$t/home" GIT_TERMINAL_PROMPT=0 GIT_SSH_COMMAND=false
export GIT_CONFIG_GLOBAL="$HOME/.config/git/config" GIT_CONFIG_SYSTEM="$t/system" HM_GIT_CONF="$HOME/.config" HM_TOOLS="$t/tools" HM_PROJECT=PROJECT
mkdir -p "$HOME/.config/git" "$t/bin"
cp guest/git-login "$t/"
for x in fj gt gh; do
  mkdir -p "$t/tools/$x/current"
  [ ! -e "${TOOLS:-/none}/$x" ] || cp "$TOOLS/$x" "$t/tools/$x/current/"
  printf '#!/bin/sh\nexec %s/git-login run %s "$@"\n' "$t" "$x" > "$t/bin/$x"   # in a project, launch does this
done
[ -n "${TOOLS:-}" ] || cat > "$t/tools/fj/current/fj" <<'S'
#!/bin/sh
# fj --host URL auth add-token | fj --host URL whoami | fj auth logout HOST
d="$XDG_DATA_HOME/forgejo-cli"; mkdir -p "$d"
if [ "$2" = logout ]; then rm -f "$d/keys.json"; exit; fi
if [ "$3" = whoami ]; then sed -i s/expired/renewed/ "$d/keys.json"; echo "$@" >> "$d/used"; exit; fi
[ ! -e "$d/keys.json" ] || { echo "already exists" >&2; exit; }
read -r token; h="${2#*://}"
printf '{"hosts":{"%s":{"type":"Application","token":"%s"}},"aliases":{},"default_ssh":[]}' "${h%/}" "$token" > "$d/keys.json"
S
[ -n "${TOOLS:-}" ] || printf '#!/bin/sh\necho "$XDG_CONFIG_HOME $*"\n' > "$t/tools/gt/current/gt"
cat > "$t/tools/gh/current/gh" <<'S'
#!/bin/sh
# gh auth login --with-token | auth git-credential get | api user
d="$XDG_CONFIG_HOME/gh"; mkdir -p "$d"
case "$1 $2" in
  "auth login") read -r token; [ "$token" != wrong ] || { echo "HTTP 401" >&2; exit 1; }; printf 'github.com:\n    oauth_token: %s\n' "$token" > "$d/hosts.yml" ;;
  "auth git-credential") printf 'username=octo\npassword=%s\n' "$(sed -n 's/.*oauth_token: //p' "$d/hosts.yml")" ;;
  "api user") echo octo ;;
esac
S
chmod +x "$t"/bin/* "$t"/tools/*/current/*; export PATH="$t/bin:$PATH"
gl() { "$t/git-login" "$@"; }
git config --system credential.helper "$t/git-login"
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
        user = open(root + "/user").read().strip()
        repo = {"full_name": "me/demo", "ssh_url": open(root + "/ssh").read().strip() + "me/demo.git"}
        api = {"/api/v1/version": {"version": "28.0.0"}, "/api/v1/user": {"id": 1, "login": user, "username": user},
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
echo good-token > "$t/srv/token"; echo me > "$t/srv/user"; echo ssh://git@127.0.0.1:2222/ > "$t/srv/ssh"; : > "$t/seen"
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
fresh() { rm -rf "$HOME/.config/data" "$HOME/.config/gitea-cli" "$HOME/.config/git/credentials" "$HOME/.config/git/hm-servers"; cp "$t/clean" "$GIT_CONFIG_GLOBAL"; }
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
[ -z "$(ask http git.example.com 2>/dev/null)" ] || fail "token over plain http"
[[ "$(ask https Git.Example.com:443 username=alice)" = $'username=alice\npassword=secret' ]] || fail "https, capitals and default port"
[ -z "$(ask https git.example.com.evil.example)$(ask https example.com)" ] || fail "token for another host"
[ -z "$(ask http git.example.com:3000 2>&1)" ] || fail "it speaks about a server without a login"

echo "== an fj login for https never goes over http"
fresh; : > "$t/seen"
echo good-token | fj --host "https://127.0.0.1:$port" auth add-token >/dev/null 2>&1
grep -q good-token "$HOME/.config/data/forgejo-cli/keys.json" || fail "fj did not save the login"
gl sync; gl sync all
[ -z "$(ask http "127.0.0.1:$port" 2>/dev/null)" ] || fail "token over plain http"
git clone -q "$url/me/demo.git" "$t/none" 2>"$t/err" && fail "git used an https login over http"
grep -q "hm git PROJECT forgejo $url" "$t/err" || fail "it does not say what to do: $(cat "$t/err")"
[ ! -s "$t/seen" ] || fail "the token was sent over plain http: $(cat "$t/seen")"
git config --global --get-regexp insteadof | grep -q http: && fail "SSH addresses go over plain http"
[[ "$(ask https "127.0.0.1:$port")" = *password=good-token* ]] || fail "no answer over https"
fj auth logout "127.0.0.1:$port" >/dev/null 2>&1; echo good-token | fj --host "$url/" auth add-token >/dev/null 2>&1
every_address "fj, now for http"
fj auth logout "127.0.0.1:$port" >/dev/null 2>&1; echo good-token | fj --host "https://127.0.0.1:$port" auth add-token >/dev/null 2>&1
[ -z "$(ask http "127.0.0.1:$port" 2>/dev/null)" ] || fail "an earlier http login still counts"

if [ -z "${TOOLS:-}" ]; then
  echo "== an fj browser login is renewed before use"
  echo '{"hosts":{"git.example.com":{"type":"OAuth","token":"expired"}}}' > "$HOME/.config/data/forgejo-cli/keys.json"
  [[ "$(ask https git.example.com)" = *password=renewed ]] || fail "expired token"
  grep -q -- '--host https://git.example.com whoami' "$HOME/.config/data/forgejo-cli/used" || fail "fj was asked about another address"
fi

echo "== another GIT_CONFIG_GLOBAL, and commands that only mention a login"
fresh; echo good-token | GIT_CONFIG_GLOBAL=/dev/null fj --host "$url" auth add-token >/dev/null 2>&1
every_address "fj with another GIT_CONFIG_GLOBAL"
said="$(GIT_CONFIG_GLOBAL=/dev/null gt issue create --repo a/b --title x --body "please run gt auth login first" 2>&1 || true)"
[[ "$said" != *credential-store* ]] || fail "gt got an option that is not for it: $said"
if [ -z "${TOOLS:-}" ]; then
  [[ "$said" = "$HOME/.config issue create"* ]] || fail "gt looks for its login in another place: $said"
  [[ "$(gt --debug auth login)" = *"auth login --credential-store file" ]] || fail "gt would use a keyring"
fi

echo "== hm git"
fresh
echo wrong-token | gl login forgejo "$url" 2>"$t/err" && fail "a wrong token was accepted"
grep -q 'did not accept that token' "$t/err" || fail "unclear message for a wrong token: $(cat "$t/err")"
echo good-token | gl login forgejo http://127.0.0.1:9 2>"$t/err" && fail "no server, but logged in"
grep -q 'could not reach' "$t/err" || fail "unclear message without a server"
cmp "$t/clean" "$GIT_CONFIG_GLOBAL" || fail "a refused login changed the settings"
echo good-token | gl login forgejo "$url" 2>&1 | tee "$t/log"; grep -q Note: "$t/log" && fail "fj login"
every_address "hm git"
cp "$GIT_CONFIG_GLOBAL" "$t/once"; echo good-token | gl login forgejo "$url" >/dev/null
cmp "$t/once" "$GIT_CONFIG_GLOBAL" || fail "a second login left duplicates in the settings: $(diff "$t/once" "$GIT_CONFIG_GLOBAL")"
echo newer-token > "$t/srv/token"; echo newer-token | gl login forgejo "$url" >/dev/null
[ "$(wc -l < "$HOME/.config/git/credentials")" = 1 ] || fail "a second login left an old one"
grep -q newer-token "$HOME/.config/data/forgejo-cli/keys.json" || fail "fj kept its old token"
every_address "a second hm git"
echo other > "$t/srv/user"; echo others-token > "$t/srv/token"; echo others-token | gl login forgejo "$url" >/dev/null
[ "$(wc -l < "$HOME/.config/git/credentials")" = 1 ] || fail "a login as another user left the old one"
[[ "$(git credential fill <<<"url=$url")" = *username=other*password=others-token* ]] || fail "git still uses the first user"
every_address "hm git as another user"; echo me > "$t/srv/user"

echo "== the server does not accept the login any more"
expired="The login for $url does not work any more. It has probably expired or was removed. On the machine: hm git app forgejo $url"
git clone -q "$url/me/demo.git" "$t/expired"; echo changed-token > "$t/srv/token"; export HM_PROJECT=app
says() {   # WHAT TIMES TEXT: that many lines of git fetch are this one
  git -C "$t/expired" fetch 2>"$t/err" && fail "$1: git fetch works"
  [ "$(grep -cxF -- "$3" "$t/err")" = "$2" ] || fail "$1: $(cat "$t/err")"
}
says "a refused login, with one of fj behind it" 1 "$expired"; says "the login of fj" 1 "$expired"; says "and again" 1 "$expired"
rm -r "$HOME/.config/data"; says "a login that git deleted" 1 "$expired"; grep -q "could not read Username" "$t/err" || fail "git still has a login: $(cat "$t/err")"
git config --file "$HOME/.config/git/hm-servers" --unset "hm.$url.login"; says "a login from 0.3.0, or from before 0.2.9" 1 "${expired/forgejo $url/gitea $url (or forgejo)}"
git -C "$t/expired" -c "credential.$url.helper=" -c "credential.$url.helper=!printf 'username=a\npassword=changed-token\n';:" fetch -q || fail "a login of your own"
cp "$GIT_CONFIG_GLOBAL" "$t/once"; cp "$t/clean" "$GIT_CONFIG_GLOBAL"; says "never logged in" 0 "$expired"; ! grep -q "hm git" "$t/err" || fail "it speaks about a server without a login: $(cat "$t/err")"
printf 'url=%s\nusername=me\npassword=typed-by-hand\n\n' "$url" | git credential reject 2>"$t/err"; [ ! -s "$t/err" ] || fail "a password that you typed: $(cat "$t/err")"
cp "$t/once" "$GIT_CONFIG_GLOBAL"
mv "$t/tools/gh/current/gh" "$t/gh"; mkdir -p "$HOME/.config/gh"; github="The login for https://github.com does not work any more. It has probably expired or was removed. On the machine: hm git app github"
for h in github.com gist.github.com; do [ -z "$(gl erase <<<"protocol=https"$'\n'"host=$h" 2>&1)" ] || fail "it speaks about $h without a login"; done
printf 'github.com:\n    user: me\n' > "$HOME/.config/gh/hosts.yml"
for h in github.com gist.github.com; do [ "$(gl erase <<<"protocol=https"$'\n'"host=$h" 2>&1)" = "$github" ] || fail "a refused login for $h"; done
printf '#!/bin/sh\nin="$(cat)"; case "$in" in *username=me*) ;; *username=*) exit 1 ;; esac; printf "username=me\\npassword=good\\n"\n' > "$t/tools/gh/current/gh"; chmod +x "$t/tools/gh/current/gh"   # as gh answers
mkdir -p "$HOME/.config/gitea-cli"; printf 'https://git.example.com:3000:\n    user: me\n' > "$HOME/.config/gitea-cli/hosts.yml"; git config --global credential.https://gitlab.com.helper '!glab auth git-credential'
quiet() { [ -z "$(printf "%s\n" "${@:3}" "" | gl "$1" 2>&1)" ] || fail "$2"; }
quiet get "it says that a good login of gh does not work, for an address with another user's name" protocol=https host=github.com username=someone
quiet erase "it says that a good login of gh does not work, after another password was refused" protocol=https host=github.com username=someone password=typed
quiet erase "a login for another port of the same machine" protocol=https host=git.example.com username=me password=old
quiet erase "a login that hm did not make" protocol=https host=gitlab.com username=me password=old
[ "$(gl erase <<<$'protocol=https\nhost=github.com\nusername=me\npassword=good' 2>&1)" = "$github" ] || fail "a refused login of gh"
[[ "$(gl erase <<<$'protocol=https\nhost=git.example.com:3000\nusername=me\npassword=old' 2>&1)" = *"hm git app gitea https://git.example.com:3000" ]] || fail "a refused login of gt"
mv "$t/gh" "$t/tools/gh/current/gh"; rm -r "$HOME/.config/gh" "$HOME/.config/gitea-cli"; git config --global --unset credential.https://gitlab.com.helper
export HM_PROJECT=PROJECT; echo others-token > "$t/srv/token"; echo others-token | gl login forgejo "$url" >/dev/null; every_address "hm git after that"
fj auth logout "127.0.0.1:$port" >/dev/null 2>&1   # the login is good, but this address has another user's name in it
git ls-remote "${url/:\/\//://someone@}/me/demo.git" >/dev/null 2>"$t/err" && fail "a login for another user"
! grep -q "does not work" "$t/err" || fail "it says that a good login does not work: $(cat "$t/err")"
printf 'url=%s\nusername=someone\npassword=typed\n\n' "$url" | git credential reject 2>"$t/err"; [ ! -s "$t/err" ] || fail "a typed password: $(cat "$t/err")"

echo "== a newer login made with fj replaces a refused one"
echo newest > "$t/srv/token"; fj auth logout "127.0.0.1:$port" >/dev/null 2>&1; echo newest | fj --host "$url" auth add-token >/dev/null 2>&1
every_address "newer fj login"

echo "== without fj"
fresh; mv "$t/tools/fj" "$t/tools/none"
echo newest | gl login forgejo "$url" 2>&1 | tee "$t/log"
grep -q 'hm update tools fj' "$t/log" || fail "it does not say that fj is missing"
every_address "without fj"; mv "$t/tools/none" "$t/tools/fj"

echo "== a user name that would write a login for another server"
fresh
for x in 'x\nhost=github.com' '' 'a b' '\u001b[2J'; do
  printf '%s' "$x" > "$t/srv/user"
  gl login forgejo "$url" <<<newest 2>/dev/null && fail "it accepted the user name $x"
done
echo me > "$t/srv/user"; [ ! -e "$HOME/.config/git/credentials" ] || fail "it saved something"

echo "== GitHub"
fresh; echo 'https://old:old@github.com' > "$HOME/.config/git/credentials"
gl login github https://github.com <<<wrong 2>"$t/err" && fail "a wrong token was accepted"
grep -q 'GitHub did not accept that token' "$t/err" || fail "unclear message for a wrong GitHub token"
for _ in 1 2; do [ "$(gl login github https://github.com <<<hub-token)" = octo ] || fail "GitHub user name"; done
[[ "$(git credential fill <<<url=https://github.com)" = *password=hub-token* ]] || fail "git does not use gh's login"
[ -z "$(ask http github.com 2>&1)$(ask https github.com.evil.example 2>&1)" ] || fail "GitHub's token went elsewhere"
for x in git@github.com: ssh://git@github.com/ ssh://git@ssh.github.com:443/; do
  [ "$(git ls-remote --get-url "${x}a/b.git")" = https://github.com/a/b.git ] || fail "GitHub address $x"
done

echo "== addresses of other servers"
echo git@github.com: > "$t/srv/ssh"; fresh; gl login forgejo "$url" <<<newest >/dev/null
git config --global --get-regexp insteadof | grep -q github && fail "a server claimed GitHub's addresses"
gl rewrite https://github.com
[ "$(git ls-remote --get-url git@github.com:a/b.git)" = https://github.com/a/b.git ] || fail "GitHub address"
[ "$(git ls-remote --get-url git@gitlab.com:a/b.git)" = git@gitlab.com:a/b.git ] || fail "another server's address changed"
git config --global credential.https://github.com.helper '!gh'   # as gh auth setup-git does
git config --global --remove-section url.https://github.com/; gl sync; gl sync all
[ "$(git ls-remote --get-url git@github.com:a/b.git)" = git@github.com:a/b.git ] || fail "sync put back what the user removed"
gl rewrite http://127.0.0.1:9 keep; [ "$(git ls-remote --get-url git@127.0.0.1:a/b)" = "$url/a/b" ] || fail "sync moved an address"
gl rewrite http://127.0.0.1:9; [ "$(git ls-remote --get-url git@127.0.0.1:a/b)" = http://127.0.0.1:9/a/b ] || fail "the newest login does not win"
fresh; printf 'connect-to = "::127.0.0.1:%s"\n' "$port" > "$HOME/.curlrc"   # any name reaches the test server
for x in git@bank.co.uk: ssh://git@co.uk:2222/ git@notshop.co.uk: ssh://git@ssh.shop.co.uk:2222/; do
  echo "$x" > "$t/srv/ssh"; gl login forgejo http://shop.co.uk <<<newest >/dev/null
done
rm "$HOME/.curlrc"
[ "$(git config --global --get-regexp insteadof | sed 's/.* //' | sort | tr '\n' ' ')" = "git@shop.co.uk: ssh://git@shop.co.uk/ ssh://git@ssh.shop.co.uk:2222/ " ] \
  || fail "a server claimed another's addresses: $(git config --global --get-regexp insteadof)"

if [ -n "${TOOLS:-}" ]; then
  echo "== gt logged in by its own command only"
  echo ssh://git@127.0.0.1:2222/ > "$t/srv/ssh"; fresh
  gt auth login --host "$url" --with-token <<<newest
  every_address "gt only"
  [ -z "$(ask http 127.0.0.1 2>&1)$(ask https example.com 2>&1)" ] || fail "gt's token went to another host"
  fresh; for _ in 1 2; do gl login gitea "$url" <<<newest 2>&1 | tee "$t/log"; grep -q Note: "$t/log" && fail "gt login"; done
  every_address "hm git gitea"
fi
echo "git-login test passed"
