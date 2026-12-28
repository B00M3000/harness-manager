#!/usr/bin/env bash
# Fills the shared tools volume. "hm update" pipes this into a short-lived container
# that has nothing else mounted; projects only ever get the volume read-only.
#   update TOOL[@VERSION]...   install, check, then switch
#   rollback TOOL...           go back to the previous version
#   reset TOOL...              go back to the version in the image
# Layout: TOOL/VERSION/, and the links TOOL/current, TOOL/previous and TOOL/pinned.
set -euo pipefail
root=/opt/hm-tools
printf 'retry = 4\nretry-all-errors\nretry-max-time = 120\nconnect-timeout = 20\n' > ~/.curlrc
die() { echo "$*" >&2; exit 1; }
link() { readlink "$root/$1/$2" 2>/dev/null || true; }
set_link() {   # TOOL NAME VERSION. A rename, so nobody ever sees a missing link.
  ln -sfn "$3" "$root/$1/.link"; mv -T "$root/$1/.link" "$root/$1/$2"
}
number() { grep -oE '[0-9]+(\.[0-9]+)+[A-Za-z0-9.+-]*' | sed -n 1p || true; }
latest_tag() { curl -fsS "$1/api/v1/repos/$2/releases/latest" | node -p 'JSON.parse(require("fs").readFileSync(0)).tag_name' | sed 's/^v//'; }

# Delete versions that are not current or previous, unless something still runs them.
# Every running tool holds a shared lock on its version's .lock file.
prune() {
  local d v
  for d in "$root/$1"/*/; do
    d="${d%/}"; v="${d##*/}"
    [ -d "$d" ] && [ ! -L "$d" ] || continue
    [ "$v" != "$(link "$1" current)" ] && [ "$v" != "$(link "$1" previous)" ] || continue
    if (exec 8<"$d/.lock" && flock -n -x 8 && rm -rf "$d") 2>/dev/null; then echo "$1: removed $v"
    else echo "$1: kept $v, which is still running"; fi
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
  rm -rf "$d"; return $ok
}

npm_version() {   # PACKAGE VERSION-OR-TAG
  local v; v="$(npm view "$1@$2" version 2>/dev/null | tail -n 1)"
  [[ "$v" =~ ^[0-9][A-Za-z0-9.+-]*$ ]] || die "npm has no $1 version $2."
  echo "$v"
}
get_npm() {   # DIR PACKAGE@VERSION...
  local d="$1"; shift
  npm install -g --prefix "$d" --no-fund --no-audit --loglevel=error "$@"
  # Its own Node, as the one in a project's image can become too old. One copy is shared.
  local n; n="$root/.node/$(node -p process.version)"
  [ -e "$n" ] || { mkdir -p "$root/.node"; cp "$(command -v node)" "$n.tmp"; mv "$n.tmp" "$n"; }
  ln "$n" "$d/node"
}

# Each sets "version" and fills $new with the tool, or sets "have" if it is there already.
have_version() { [ -e "$root/$1/$version/.lock" ] && have=1; }
fetch() {   # TOOL WANTED
  local t="$1" want="$2" d adapter
  case "$t" in
    claude)
      version="$(npm_version @anthropic-ai/claude-code "${want:-latest}")"
      # Going back to a version that is still here brings back the adapter it had.
      if [ -n "$want" ]; then
        for d in "$root/claude/${version}"_*/; do [ -e "$d/.lock" ] || continue; d="${d%/}"; version="${d##*/}"; have=1; return; done
      fi
      adapter="$(npm_version @agentclientprotocol/claude-agent-acp latest)"
      local plain="$version"; version="${version}_$adapter"; ! have_version claude || return 0
      get_npm "$new" "@anthropic-ai/claude-code@$plain" "@agentclientprotocol/claude-agent-acp@$adapter"
      [ "$("$new/bin/claude" --version | number)" = "$plain" ] && acp_works "$new" ;;
    qwen)
      version="$(npm_version @qwen-code/qwen-code "${want:-latest}")"; ! have_version qwen || return 0
      get_npm "$new" "@qwen-code/qwen-code@$version"
      [ "$("$new/node" "$new/bin/qwen" --version | number)" = "$version" ] ;;
    agy)   # Google's installer always takes the newest
      if [ -n "$want" ]; then
        version="$want"; have_version agy || die "Antigravity's installer only offers the newest version, so agy@$want is possible only if hm update still has it."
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
      (cd "$tmp" && apt-get "${apt[@]}" download -qq "gh=$version") || die "GitHub has no gh version $version."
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
  rm -rf "$new" "$tmp"
  old="$(link "$t" current)"
  # A version you ask for stays, even when the image has a newer one.
  if [ -n "$want" ]; then set_link "$t" pinned "$version"; else rm -f "$root/$t/pinned"; fi
  if [ "$old" = "$version" ]; then echo "$t: already on ${version//_/, ACP adapter }"; else
    [ -z "$old" ] || set_link "$t" previous "$old"
    set_link "$t" current "$version"
    echo "$t: ${old:+${old//_/, ACP adapter } -> }${version//_/, ACP adapter }"
  fi
  prune "$t"
}

action="$1"; shift; failed=
for item in "$@"; do
  t="${item%%@*}"
  case "$action" in
    update)   # in its own process, so that one failure does not stop the others
      ( update "$item" ) & wait $! \
        || { echo "$t: that did not work, so its version stays the same." >&2; failed+=" $t"; rm -rf "$root/$t"/.new-*; } ;;
    rollback)
      now="$(link "$t" current)" prev="$(link "$t" previous)"
      [ -n "$prev" ] && [ -d "$root/$t/$prev" ] || { echo "$t: no previous version from hm update. To use the image's: hm update --reset $t" >&2; failed+=" $t"; continue; }
      set_link "$t" pinned "$prev"; set_link "$t" current "$prev"; set_link "$t" previous "$now"
      echo "$t: ${now//_/, ACP adapter } -> ${prev//_/, ACP adapter }" ;;
    reset)
      rm -f "$root/$t/current" "$root/$t/previous" "$root/$t/pinned"
      echo "$t: back to the version in the image"; prune "$t" ;;
  esac
done
# Drop Node copies that no version links to.
find "$root/.node" -type f -links 1 -delete 2>/dev/null || true
[ -z "$failed" ] || die "Not updated:$failed"
