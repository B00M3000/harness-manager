#!/usr/bin/env bash
# Installs or upgrades harness-manager on Ubuntu or Fedora:
#   curl -fsSL https://raw.githubusercontent.com/B00M3000/harness-manager/main/install.sh | bash
#
# HM_INSTALL_VERSION=0.1.0   install that version instead of the latest
# HM_SKIP_SETUP=1            do not install Docker or change your groups
set -euo pipefail

# Everything is in a function, so a download cut off halfway runs nothing.
main() {
  local releases=https://github.com/B00M3000/harness-manager/releases base sudo= before='' file install
  # Fedora first, because it also has a package with apt-get. Its Atomic editions cannot use dnf like this.
  if [ "$(. /etc/os-release; echo "${ID:-}")" = fedora ] && [ ! -e /run/ostree-booted ]; then file=harness-manager.rpm
  elif command -v apt-get >/dev/null; then file=harness-manager.deb
  else echo "hm supports Ubuntu and Fedora (not its Atomic editions), and this is neither. Nothing was installed." >&2; exit 1; fi
  command -v curl >/dev/null || { echo "Install curl first." >&2; exit 1; }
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
  if ! curl -fsSL --retry 3 -o "$tmp/$file" "$base/$file" \
    || ! curl -fsSL --retry 3 -o "$tmp/SHA256SUMS" "$base/SHA256SUMS"; then
    echo "Download failed. Nothing was installed. Is there a release with $file at $releases ?" >&2; exit 1
  fi
  # Only the line of the .deb is a plain one; see packaging/build-deb.sh.
  (cd "$tmp" && sed 's/^# //' SHA256SUMS | grep "^[0-9a-f]*  $file\$" | sha256sum --check --quiet) || { echo "The download is damaged. Nothing was installed." >&2; exit 1; }

  if [ "$file" = harness-manager.rpm ]; then
    before="$(rpm -q --qf '%{VERSION}' harness-manager)" || before=''
    install=(dnf install -y -q)
  else
    before="$(dpkg-query -W -f '${Version}' harness-manager 2>/dev/null || true)"
    $sudo apt-get update -qq || true
    install=(env DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --allow-downgrades)
  fi
  $sudo "${install[@]}" "$tmp/$file" </dev/null >"$tmp/log" 2>&1 \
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
