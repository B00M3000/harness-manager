#!/usr/bin/env bash
# Installs or upgrades harness-manager on Debian or Ubuntu:
#   curl -fsSL https://raw.githubusercontent.com/B00M3000/harness-manager/main/install.sh | bash
#
# HM_INSTALL_VERSION=0.1.0   install that version instead of the latest
# HM_SKIP_SETUP=1            do not install Docker or change your groups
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

  before="$(dpkg-query -W -f '${Version}' harness-manager 2>/dev/null || true)"
  $sudo apt-get update -qq || true
  $sudo env DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --allow-downgrades "$tmp/harness-manager.deb" </dev/null >"$tmp/log" 2>&1 \
    || { cat "$tmp/log" >&2; exit 1; }
  echo "harness-manager $(/usr/bin/hm version) is installed."
  # An hm linked by hand, from a cloned repository, would keep running the old version.
  local first; first="$(command -v hm || echo /usr/bin/hm)"
  [ "$(readlink -f "$first")" = /usr/share/harness-manager/hm ] \
    || echo "Careful: your shell finds another hm first, at $first. To use this one: sudo rm $first"

  if [ -n "$before" ]; then
    [ "$before" = "$(/usr/bin/hm version)" ] || echo "It was $before. Your projects, code and logins are kept."
    if [ -f /usr/share/harness-manager/update.sh ]; then echo "From now on, upgrade with: hm update"; fi
  elif [ "$(id -u)" -eq 0 ]; then echo "Next, as your normal user: hm setup, then hm init"
  elif [ -n "${HM_SKIP_SETUP:-}" ]; then echo "Next: hm setup, then hm init"
  else /usr/bin/hm setup </dev/null; fi
}
main "$@"
