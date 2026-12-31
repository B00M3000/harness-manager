#!/usr/bin/env bash
# Fills the shared tools volume. "hm update tools" runs this in a short-lived container that has nothing
# else mounted; projects only ever get the volume read-only.
#   update-tools.sh TOOL[@VERSION]...   install, check, then switch
# HM_KEEP has versions of acpx that stay: each hm works with one, and projects can have an older hm.
# Layout: TOOL/VERSION/, and the links TOOL/current and TOOL/previous. A version that is still
# there is not downloaded again, so TOOL@PREVIOUS-VERSION is a quick way back.
set -euo pipefail
root="${HM_TOOLS:-/opt/hm-tools}"
# Pinned: small versions change its command line, which guest/acpx and the skill hm-agents depend on.
ACPX_VERSION="$(sed -n 's/^  "version": "\(.*\)",$/\1/p' "$(dirname "${BASH_SOURCE[0]}")/tools/acpx.json")"
die() { echo "$*" >&2; exit 1; }
link() { readlink "$root/$1/$2" 2>/dev/null || true; }
set_link() {   # TOOL NAME VERSION. A rename, so nobody ever sees a missing link.
  ln -sfn "$3" "$root/$1/.link"; mv -T "$root/$1/.link" "$root/$1/$2"
}
number() { grep -oE '[0-9]+(\.[0-9]+)+[A-Za-z0-9.+-]*' | sed -n 1p || true; }
nice() { echo "${1//_/, ACP adapter }"; }
latest_tag() {   # SERVER REPOSITORY. These servers are often too busy, or refuse for a while
  curl -fsS "$1/api/v1/repos/$2/releases/latest" -o "$tmp/latest" 2>"$tmp/why" \
    && node -p 'JSON.parse(require("fs").readFileSync(process.argv[1])).tag_name' "$tmp/latest" 2>/dev/null | sed 's/^v//' \
    || die "$1 did not say which version is the newest$(sed -n '$s/^curl: ([0-9]*) \(.*\)/: \1/p' "$tmp/why"). Try again later."
}

# Deletes versions that are not current or previous or in HM_KEEP, unless something still runs them: every
# running tool holds a shared lock on its version's .lock file.
prune() {
  local d v
  for d in "$root/$1"/*/; do
    d="${d%/}"; v="${d##*/}"
    [ -d "$d" ] && [ ! -L "$d" ] || continue
    [ "$v" != "$(link "$1" current)" ] && [ "$v" != "$(link "$1" previous)" ] || continue
    [ "$1" != acpx ] || [[ " ${HM_KEEP:-} " != *" $v "* ]] || continue
    if (exec 8<"$d/.lock" && flock -n -x 8 && rm -rf "$d") 2>/dev/null; then echo "$1: removed $(nice "$v")"
    else echo "$1: kept $(nice "$v"), which is still running"; fi
  done
}

acp_works() {   # DIR. The adapter has no version option, so start it and say hello.
  local d; d="$(mktemp -d)"; mkfifo "$d/in"; exec 7<>"$d/in"
  HOME="$d" "$1/node" "$1/bin/claude-agent-acp" <"$d/in" >"$d/out" 2>"$d/err" & local pid=$! ok=1
  echo '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":1,"clientCapabilities":{}}}' >&7
  for _ in $(seq 60); do
    if grep -q '"protocolVersion"' "$d/out"; then ok=0; break; fi
    kill -0 $pid 2>/dev/null || break; sleep 0.5
  done
  kill $pid 2>/dev/null || true; wait $pid 2>/dev/null || true; exec 7>&-
  [ $ok = 0 ] || tail -n 5 "$d/err" >&2
  # What it started can still write there for a moment, and then rm fails.
  for _ in 1 2 3 4 5; do rm -rf "$d" 2>/dev/null && break; sleep 1; done
  return $ok
}

npm_version() {   # PACKAGE VERSION-OR-TAG
  local v; v="$(npm view "$1@$2" version 2>/dev/null | tail -n 1)" || true
  [[ "$v" =~ ^[0-9][A-Za-z0-9.+-]*$ ]] || die "npm has no $1 version $2, or cannot be reached."
  echo "$v"
}
own_node() {   # FILE. One copy of each Node version is shared by everything that needs it.
  local n; n="$root/.node/$(node -p process.version)"
  [ -e "$n" ] || { mkdir -p "$root/.node"; cp "$(command -v node)" "$n.tmp"; mv "$n.tmp" "$n"; }
  ln "$n" "$1"
}
get_npm() {   # DIR PACKAGE@VERSION...
  local d="$1"; shift
  npm install -g --prefix "$d" --no-fund --no-audit --loglevel=error "$@"
  own_node "$d/node"     # the one in a project's image can be too old
}

# Each sets "version" and fills $new with the tool, or sets "have" if it is there already.
have_version() { [ -e "$root/$1/$version/.lock" ] && have=1; }
fetch() {   # TOOL WANTED
  local t="$1" want="$2" d adapter
  case "$t" in
    docker)   # hm puts the files of the docker image in .image before this
      local image="$root/docker/.image"
      [ -x "$image/bin/dockerd" ] || die "docker: its files could not be copied from the Docker image."
      version="$("$image/bin/dockerd" --version | number)"; [ -n "$version" ] || return 1
      [ -z "$want" ] || [ "$want" = "$version" ] || die "docker: asked for $want, but the image has $version."
      ! have_version docker || return 0
      cp -r "$image/bin" "$image/cli-plugins" "$new/"
      "$new/bin/docker" --version >/dev/null && "$new/bin/runc" --version >/dev/null && "$new/cli-plugins/docker-compose" version >/dev/null ;;
    node)
      version="$(node -p process.versions.node)"
      [ -z "$want" ] || [ "$want" = "$version" ] || die "node: only $version is offered."
      ! have_version node || return 0
      mkdir -p "$new/bin" "$new/lib/node_modules"; own_node "$new/bin/node"
      d="$(readlink -f "$(command -v npm)")"; cp -r "${d%/bin/*}" "$new/lib/node_modules/npm"
      # Projects cannot write here, so "npm install -g" goes to the home folder. Only this npm reads this.
      echo 'prefix=/home/dev/.local' >> "$new/lib/node_modules/npm/npmrc"
      for d in npm npx; do ln -s "../lib/node_modules/npm/bin/$d-cli.js" "$new/bin/$d"; done
      PATH="$new/bin:$PATH" npm --version >/dev/null ;;
    claude)
      version="$(npm_version @anthropic-ai/claude-code "${want:-latest}")"
      # Going back to a version that is still here brings back the adapter it had.
      if [ -n "$want" ]; then
        for d in "$root/claude/${version}"_*/; do [ -e "$d/.lock" ] || continue; d="${d%/}"; version="${d##*/}"; have=1; return; done
      fi
      adapter="$(npm_version @agentclientprotocol/claude-agent-acp latest)"
      local plain="$version"; version="${version}_$adapter"; ! have_version claude || return 0
      get_npm "$new" "@anthropic-ai/claude-code@$plain" "@agentclientprotocol/claude-agent-acp@$adapter"
      # The adapter brings a Claude Code of its own, and guest/claude-worker starts that one.
      d="$(cd "$new" && find lib/node_modules -path '*/claude-agent-sdk-linux-*/claude' -type f ! -path '*musl*' | sed -n 1p)"
      [ -n "$d" ] || die "claude: the ACP adapter came without its Claude Code."
      ln -s "../$d" "$new/bin/claude-of-acp"
      [ "$("$new/bin/claude" --version | number)" = "$plain" ] && [ -x "$new/bin/claude-of-acp" ] && acp_works "$new" ;;
    acpx)
      version="$ACPX_VERSION"
      [ -z "$want" ] || [ "$want" = "$version" ] || die "acpx: this version of hm works only with $version."
      ! have_version acpx || return 0
      get_npm "$new" --ignore-scripts "acpx@$version"
      [ "$("$new/node" "$new/bin/acpx" --version | number)" = "$version" ] ;;
    qwen)
      version="$(npm_version @qwen-code/qwen-code "${want:-latest}")"; ! have_version qwen || return 0
      get_npm "$new" "@qwen-code/qwen-code@$version"
      [ "$("$new/node" "$new/bin/qwen" --version | number)" = "$version" ] ;;
    agy)   # Google's installer always takes the newest
      if [ -n "$want" ]; then
        version="$want"; have_version agy || die "agy: Google only offers the newest version, so another one works only while hm still has it."
        return 0
      fi
      curl -fsSL https://antigravity.google/cli/install.sh -o "$tmp/agy.sh"
      mkdir -p "$tmp/agy"; cp ~/.curlrc "$tmp/agy/"
      HOME="$tmp/agy" bash "$tmp/agy.sh" --dir "$tmp/agy/bin" >"$tmp/log" 2>&1 || { cat "$tmp/log" >&2; return 1; }
      install -m 755 "$tmp/agy/bin/agy" "$new/agy"
      version="$(HOME="$tmp/agy" "$new/agy" --version | number)"; [ -n "$version" ] || return 1
      have_version agy || true ;;
    gh)   # from GitHub's apt repository, which is signed
      curl -fsSL https://cli.github.com/packages/githubcli-archive-keyring.gpg -o "$tmp/gh.gpg"
      echo "deb [signed-by=$tmp/gh.gpg] https://cli.github.com/packages stable main" > "$tmp/gh.list"
      mkdir -p "$tmp/apt/state/lists/partial" "$tmp/apt/cache/archives/partial"
      local apt=(-o Dir::Etc::sourcelist="$tmp/gh.list" -o Dir::Etc::sourceparts=- -o Dir::State="$tmp/apt/state"
        -o Dir::State::status=/dev/null -o Dir::Cache="$tmp/apt/cache" -o APT::Sandbox::User=root)
      apt-get "${apt[@]}" update -qq
      version="${want:-$(apt-cache "${apt[@]}" madison gh | awk 'NR==1{print $3}')}"; ! have_version gh || return 0
      (cd "$tmp" && apt-get "${apt[@]}" download -qq "gh=$version") || die "gh: GitHub has no version $version."
      dpkg-deb -x "$tmp"/gh_*.deb "$tmp/gh"; install -m 755 "$tmp/gh/usr/bin/gh" "$new/gh"
      [ "$("$new/gh" --version | number)" = "$version" ] ;;
    gt)   # Gitea's installer verifies the download
      version="${want:-$(latest_tag https://gitea.com gitea/cli)}"; [ -n "$version" ]; ! have_version gt || return 0
      curl -fsSL https://gitea.com/gitea/cli/raw/branch/main/scripts/install.sh -o "$tmp/gt.sh"
      GITEA_CLI_VERSION="$version" GITEA_CLI_INSTALL_DIR="$new" sh "$tmp/gt.sh"
      "$new/gt" --version >/dev/null ;;
    fj)
      version="${want:-$(latest_tag https://codeberg.org forgejo-contrib/forgejo-cli)}"; [ -n "$version" ]; ! have_version fj || return 0
      curl -fsSL --retry 1 --max-time 90 -o "$tmp/fj.tgz" "https://codeberg.org/forgejo-contrib/forgejo-cli/releases/download/v$version/forgejo-cli-$(uname -m)-linux.tar.gz"
      mkdir "$tmp/fj"; tar xzf "$tmp/fj.tgz" -C "$tmp/fj" --no-same-owner
      install -m 755 "$(find "$tmp/fj" -type f -name fj | sed -n 1p)" "$new/fj" ;;   # needs a newer glibc than here, so not run
    *) die "$t: unknown tool" ;;
  esac
}

update() {   # TOOL[@VERSION]
  local t="${1%%@*}" want= version= have= new tmp old
  case "$1" in *@*) want="${1#*@}" ;; esac
  mkdir -p "$root/$t"; rm -rf "$root/$t"/.new-*
  new="$(mktemp -d "$root/$t/.new-XXXXXX")"; chmod 755 "$new"; tmp="$(mktemp -d)"
  fetch "$t" "$want"     # stops here if a download or a check fails
  [[ "$version" =~ ^[A-Za-z0-9][A-Za-z0-9._+-]*$ ]] || die "$t: unexpected version '$version'."
  if [ -z "$have" ]; then
    : > "$new/.lock"; chmod -R a+rX,go-w "$new"
    rm -rf "${root:?}/$t/$version"     # no .lock, so never finished
    mv -T "$new" "$root/$t/$version"
  fi
  rm -rf "$new" "$tmp" "$root/$t/.image"
  old="$(link "$t" current)"
  if [ "$old" = "$version" ]; then echo "$t: already on $(nice "$version")"; else
    [ -z "$old" ] || set_link "$t" previous "$old"
    set_link "$t" current "$version"
    echo "$t: ${old:+$(nice "$old") -> }$(nice "$version")"
  fi
  prune "$t"
}

printf 'retry = 4\nretry-all-errors\nretry-max-time = 120\nconnect-timeout = 20\n' > ~/.curlrc
failed=
for item in "$@"; do   # each in its own process, so that one failure does not stop the others
  ( update "$item" ) & wait $! \
    || { t="${item%%@*}"; echo "$t: that did not work, so its version stays the same." >&2; failed+=" $t"; rm -rf "$root/$t"/.new-*; }
done
# Drop Node copies that no version links to.
find "$root/.node" -type f -links 1 -delete 2>/dev/null || true
[ -z "$failed" ] || die "Not updated:$failed"
