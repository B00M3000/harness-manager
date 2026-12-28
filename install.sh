#!/usr/bin/env bash
# Installs or upgrades harness-manager on Ubuntu or Fedora:
#   curl -fsSL https://raw.githubusercontent.com/B00M3000/harness-manager/main/install.sh | bash
#
# HM_INSTALL_VERSION=0.1.0   install that version instead of the latest
# HM_SKIP_SETUP=1            do not run "hm setup" afterwards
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

  local now new first rc=0 ready=/etc/systemd/system/multi-user.target.wants/hm-docker.service
  older() { [ "$1" != "$2" ] && [ "$(printf '%s\n' "$1" "$2" | sort -V | sed -n 1p)" = "$1" ]; }
  if [ "$file" = harness-manager.rpm ]; then
    installed() { local v; if v="$(rpm -q --qf '%{VERSION}' harness-manager)"; then echo "$v"; fi; }
    unpack() { (cd "$tmp/new" && rpm2cpio "../$file" | cpio -idm --quiet); }
    new="$(rpm -qp --qf '%{VERSION}' "$tmp/$file" 2>/dev/null)"
    install=(dnf install -y -q)
  else
    # A removed package can still have an entry, for its settings file.
    installed() { dpkg-query -W -f '${db:Status-Status} ${Version}' harness-manager 2>/dev/null | sed -n 's/^installed //p' || true; }
    unpack() { dpkg-deb -x "$tmp/$file" "$tmp/new"; }
    new="$(dpkg-deb -f "$tmp/$file" Version)"
    install=(env DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --allow-downgrades)
  fi
  before="$(installed)"
  if older "$new" 0.3.0; then
    # The new projects would lose the files they start with. This stops them first, and keeps their data.
    if [ -L "$ready" ]; then
      echo "hm $new cannot run the projects that you made with hm 0.3. Run this first: hm setup --undo" >&2
      echo "Then run this installer again. Nothing was installed." >&2; exit 1
    fi
  elif [ -n "$before" ] && [ "$(id -u)" -ne 0 ]; then
    # As hm update does: the new version says what it brings before it is installed, and changes nothing.
    mkdir "$tmp/new"; unpack || { echo "The download cannot be unpacked. Nothing was installed." >&2; exit 1; }
    "$tmp/new/usr/share/harness-manager/hm" update --plan "$before" </dev/null || rc=$?
    case "$rc" in
      0|126|127) ;;   # 126 and 127: it needs something that only the install brings
      *) echo "hm $new cannot be installed yet, see above. Nothing was installed, and hm $before still works." >&2; exit 1 ;;
    esac
  fi
  if [ "$file" = harness-manager.deb ]; then $sudo apt-get update -qq || true; fi
  $sudo "${install[@]}" "$tmp/$file" </dev/null >"$tmp/log" 2>&1 \
    || { cat "$tmp/log" >&2; exit 1; }
  now="$(installed)"
  echo "harness-manager $now is installed."
  # An hm linked by hand, from a cloned repository, would keep running the old version.
  first="$(command -v hm || echo /usr/bin/hm)"
  [ "$(readlink -f "$first")" = /usr/share/harness-manager/hm ] \
    || echo "Careful: your shell finds another hm first, at $first. To use this one: sudo rm $first"

  if [ -n "$before" ]; then echo "It was $before. Your projects, code and logins were not touched."; fi
  if older "$now" 0.3.0; then   # an old version was asked for, and most of those have no hm update
    [ -n "$before" ] || echo "Next: hm setup, then hm init"
  elif [ -L "$ready" ]; then echo "hm is ready."
  elif [ "$(id -u)" -eq 0 ]; then echo "Next, as your normal user: hm setup, then hm init"
  elif [ -n "$before" ] && older "$before" 0.3.0; then echo "Your 0.2 projects go on as before. To try the new setup beside them: hm setup"
  elif [ -n "${HM_SKIP_SETUP:-}" ] || ! (: </dev/tty) 2>/dev/null; then echo "Next: hm setup, then hm init"
  else /usr/bin/hm setup </dev/tty; fi   # it asks questions, and stdin is this script
}
main "$@"
