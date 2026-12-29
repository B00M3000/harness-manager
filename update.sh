# hm update: installs the newest release. Sourced by hm.
# Only the new version knows what has to change in projects made by an older one.
# So hm unpacks it and runs its "hm update --plan OLD" before the install, which
# changes nothing and fails if something is in the way. After the install it runs
# "hm update --finish OLD". Every later version must keep both.
update_help() {
  cat <<'H'
hm update           show what is new, ask, then install the newest version of hm
hm update --check   only look; change nothing
hm update --yes     install without asking (a later step may still ask)

Use this for every upgrade. It checks the download, then asks the new version what
it would change in your projects. If something is in the way, nothing is installed.
If the new version stores things differently, it converts your projects as part of
this command. It tells you what is kept and what is not, and asks first.
H
}
# The few things that differ between the two packages. $kind is deb or rpm.
package_is() {   # FILE: its name and version
  if [ "$kind" = rpm ]; then rpm -qp --qf '%{NAME} %{VERSION}' "$1" 2>/dev/null; else dpkg-deb -W --showformat='${Package} ${Version}' "$1"; fi
}
unpack_package() {   # FILE DIR
  mkdir "$2"
  if [ "$kind" = rpm ]; then rpm2cpio "$1" | (cd "$2" && cpio -idm --quiet); else dpkg-deb -x "$1" "$2"; fi
}
install_package() {   # FILE
  if [ "$kind" = rpm ]; then sudo dnf install -y -q "$1"; return; fi
  sudo apt-get update -qq || true
  sudo env DEBIAN_FRONTEND=noninteractive apt-get install -y -qq "$1"
}
finish_update() {   # OLD, or nothing if hm was the newest already. Never fails because of a project
  local reached=1; docker info >/dev/null 2>&1 || reached=''
  # A terminal from before "hm setup" has no docker group yet. Then hm starts itself once more with it.
  if [ -z "$reached" ] && (join_docker_group update --finish "${1:-$version}"; exit 9) </dev/null; then return; fi
  echo "Your projects, code and logins need no changes for hm $version."
  if [ -z "$reached" ]; then
    echo "Docker cannot be reached now, so your projects get what is new with the next hm update or hm enter."
  else
    echo "What is new in hm goes into your running projects now. Nothing is restarted: agents that are running keep what they"
    echo "started with, and new ones get it. A stopped project gets it when you start it."
    local name project
    while IFS='|' read -r name project; do
      [ "$name" = "$project" ] && [[ "$name" = hm-* ]] || continue
      raise_process_limit "${name#hm-}" ''
      bring "${name#hm-}"
    done < <(docker ps --filter label=com.docker.compose.service=agent --format '{{.Names}}|{{.Label "com.docker.compose.project"}}' 2>/dev/null)
  fi
  echo "Newer coding tools, or a newer base image, come with hm build, once, and then hm up PROJECT for each project."
  echo "That restarts the project and ends agents running in it. Code and logins stay."
}
hm_update() {
  local repo=B00M3000/harness-manager yes='' check='' a new base notes reply sum_ok file kind=deb rc=0
  for a in "$@"; do
    case "$a" in
      --yes) yes=1 ;;
      --check) check=1 ;;
      --plan) echo "Your projects, code and logins need no changes for hm $version. Running projects get what is new without a restart."; return ;;   # then the version you have
      --finish) finish_update "${2:-}"; return ;;
      -h|--help) update_help; return ;;
      *) update_help >&2; exit 1 ;;
    esac
  done
  not_root
  if rpm -q harness-manager >/dev/null 2>&1; then kind=rpm; fi
  [ "$here" = /usr/share/harness-manager ] && { [ $kind = rpm ] || command -v dpkg >/dev/null; } \
    || die "This hm runs from $here, not from the package. Update it there with git pull, or switch to the package with the install command in the README."

  # HM_DOWNLOAD_URL and HM_LATEST are used by the tests.
  new="${HM_LATEST:-}"
  if [ -z "$new" ]; then
    new="$(curl -fsSL --retry 3 -o /dev/null -w '%{url_effective}' "https://github.com/$repo/releases/latest")" \
      || die "Could not reach GitHub to look for a new version. Nothing was changed."
    new="${new##*/v}"
  fi
  [[ "$new" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || die "GitHub did not name a release. Nothing was changed."
  if [ "$(printf '%s\n' "$new" "$version" | sort -V | tail -n1)" = "$version" ]; then
    echo "hm $version is the newest version."
    [ -n "$check" ] || finish_update
    return
  fi

  echo "hm $new is available. You have $version."
  # The changelog of the new version, from the first release you do not have.
  # Only plain text goes to the terminal.
  notes="$(curl -fsSL --retry 3 "${HM_DOWNLOAD_URL:-https://raw.githubusercontent.com/$repo/v$new}/CHANGELOG.md" 2>/dev/null \
    | LC_ALL=C tr -cd '\11\12\40-\176' | awk -v have="$version" '
      function num(v, p) { split(v, p, "."); return p[1] * 1000000 + p[2] * 1000 + p[3] }
      $1 == "##" { on = ($2 ~ /^[0-9]+[.][0-9]+[.][0-9]+$/ && num($2) > num(have)) } on')" || notes=''
  if [ -n "$notes" ]; then printf '\n%s\n\n' "$notes"; else echo "(Could not load the release notes. They are at https://github.com/$repo/releases)"; fi
  if [ -n "$check" ]; then echo "To install it: hm update"; return; fi
  [ -n "$yes" ] || [ -t 0 ] || die "Nothing was changed. Run this in a terminal, or add --yes."

  base="${HM_DOWNLOAD_URL:-https://github.com/$repo/releases/download/v$new}"
  file="harness-manager.$kind"
  tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
  chmod 755 "$tmp"   # apt reads the file as its own user
  echo "Downloading hm $new"
  curl -fsSL --retry 3 -o "$tmp/$file" "$base/$file" \
    && curl -fsSL --retry 3 -o "$tmp/SHA256SUMS" "$base/SHA256SUMS" \
    || die "The download failed. Nothing was changed."
  # Only the line of the .deb is a plain one; see packaging/build-deb.sh.
  sum_ok="$(cd "$tmp" && sed 's/^# //' SHA256SUMS | grep "^[0-9a-f]*  $file\$" | sha256sum --check 2>/dev/null)" || sum_ok=''
  [ "$sum_ok" = "$file: OK" ] || die "The download is damaged. Nothing was changed."
  [ "$(package_is "$tmp/$file")" = "harness-manager $new" ] \
    || die "The download is not hm $new. Nothing was changed."

  # Ask the new version what it would do with your projects, before installing it.
  unpack_package "$tmp/$file" "$tmp/new" || die "The download cannot be unpacked. Nothing was changed."
  "$tmp/new/usr/share/harness-manager/hm" update --plan "$version" </dev/null || rc=$?
  case "$rc" in
    0) ;;
    126|127) echo "(hm $new cannot check your projects before it is installed. It checks them right after.)" ;;
    *) die "hm $new cannot take over your projects yet; see above. Nothing was changed." ;;
  esac
  if [ -z "$yes" ]; then
    read -rp "Install hm $new? [y/N]: " reply
    [[ "$reply" = [Yy]* ]] || die "Nothing was changed."
  fi

  echo "Installing it (uses sudo)"
  install_package "$tmp/$file" </dev/null >"$tmp/log" 2>&1 \
    || { cat "$tmp/log" >&2; die "The install failed. Your projects were not touched. hm is now: $(cat "$here/VERSION" 2>/dev/null || echo missing)"; }
  rm -rf "$tmp"
  echo "hm $new is installed."
  exec "$here/hm" update --finish "$version"
}
