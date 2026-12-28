#!/usr/bin/env bash
# Installs or upgrades harness-manager on Debian or Ubuntu:
#   curl -fsSL https://raw.githubusercontent.com/B00M3000/harness-manager/main/install.sh | bash
#
# HM_INSTALL_VERSION=0.1.0   install that version instead of the latest
# HM_SKIP_SETUP=1            do not run "hm setup" afterwards
set -euo pipefail

# Everything is in a function, so a download cut off halfway runs nothing.
main() {
  local releases=https://github.com/B00M3000/harness-manager/releases base sudo= before
  command -v apt-get >/dev/null || { echo "This installer needs Debian or Ubuntu. See the README for other systems." >&2; exit 1; }
  command -v curl >/dev/null || { echo "Install curl first: sudo apt install curl" >&2; exit 1; }
  if [ "$(id -u)" -ne 0 ]; then
    command -v sudo >/dev/null || { echo "Install sudo, or run this as root." >&2; exit 1; }
    sudo=sudo
  fi
  if [ -n "${HM_DOWNLOAD_URL:-}" ]; then base="$HM_DOWNLOAD_URL"   # used by the tests
  elif [ -n "${HM_INSTALL_VERSION:-}" ]; then base="$releases/download/v${HM_INSTALL_VERSION#v}"
  else base="$releases/latest/download"; fi

  tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
  chmod 755 "$tmp"   # apt reads the file as its own user
  echo "Downloading harness-manager"
  if ! curl -fsSL --retry 3 -o "$tmp/harness-manager.deb" "$base/harness-manager.deb" \
    || ! curl -fsSL --retry 3 -o "$tmp/SHA256SUMS" "$base/SHA256SUMS"; then
    echo "Download failed. Is there a release at $releases ?" >&2; exit 1
  fi
  (cd "$tmp" && sha256sum --check --quiet SHA256SUMS) || { echo "The download is damaged. Nothing was installed." >&2; exit 1; }

  local now new first rc=0 settings="${XDG_CONFIG_HOME:-$HOME/.config}/harness-manager"
  # A removed package can still have an entry, for its settings file.
  installed() { dpkg-query -W -f '${db:Status-Status} ${Version}' harness-manager 2>/dev/null | sed -n 's/^installed //p' || true; }
  before="$(installed)"
  new="$(dpkg-deb -f "$tmp/harness-manager.deb" Version)"
  if dpkg --compare-versions "$new" lt 0.3.0; then
    # hm 0.2 would find nothing: Docker hides its projects until the move is taken back.
    if grep -Eq '"layout": *([3-9]|[1-9][0-9])' "$settings/state.json" 2>/dev/null && grep -Eq '"from": *2\b' "$settings/state.json"; then
      echo "hm $new cannot find your projects: they were moved to hm 0.3. Run this first: hm update --undo" >&2
      echo "Then run this installer again. Nothing was installed." >&2; exit 1
    fi
  elif [ -n "$before" ] && [ "$(id -u)" -ne 0 ]; then
    # As hm update does: the new version looks at the projects before it is installed, and changes nothing.
    # What runs now is not in the way of the install. hm update asks about that.
    dpkg-deb -x "$tmp/harness-manager.deb" "$tmp/new"
    "$tmp/new/usr/share/harness-manager/hm" update --plan "$before" --stop-running </dev/null || rc=$?
    case "$rc" in
      0|126|127) ;;   # 126 and 127: it needs something that only the install brings
      *) echo "hm $new cannot take over your projects yet, see above. Nothing was installed, and hm $before still works." >&2; exit 1 ;;
    esac
  fi
  $sudo apt-get update -qq || true
  $sudo env DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --allow-downgrades "$tmp/harness-manager.deb" </dev/null >"$tmp/log" 2>&1 \
    || { cat "$tmp/log" >&2; exit 1; }
  now="$(installed)"
  echo "harness-manager $now is installed."
  # An hm linked by hand, from a cloned repository, would keep running the old version.
  first="$(command -v hm || echo /usr/bin/hm)"
  [ "$(readlink -f "$first")" = /usr/share/harness-manager/hm ] \
    || echo "Careful: your shell finds another hm first, at $first. To use this one: sudo rm $first"

  if [ -n "$before" ]; then echo "It was $before. Your projects, code and logins were not touched."; fi
  if dpkg --compare-versions "$now" lt 0.3.0; then   # an old version was asked for, and most of those have no hm update
    [ -n "$before" ] || echo "Next: hm setup, then hm init"
  elif [ "$(id -u)" -eq 0 ]; then echo "Next, as your normal user: hm setup, or hm update if you had hm before"
  # Settings can be there without the package, after an apt remove.
  elif [ -n "$before" ] || [ -e "$settings/state.json" ] || compgen -G "$settings/*.env" >/dev/null; then
    echo "Run: hm update"
    echo "It shows whether your projects need anything for this version, and asks before it changes them."
  elif [ -n "${HM_SKIP_SETUP:-}" ] || ! (: </dev/tty) 2>/dev/null; then echo "Next: hm setup, then hm init"
  else /usr/bin/hm setup </dev/tty; fi   # it asks questions, and stdin is this script
}
main "$@"
