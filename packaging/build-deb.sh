#!/usr/bin/env bash
# Builds dist/harness-manager_VERSION_all.deb
set -euo pipefail
cd "$(dirname "$0")/.."
version="$(cat VERSION)"
[[ "$version" =~ ^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ ]] || { echo "VERSION must be MAJOR.MINOR.PATCH, not $version" >&2; exit 1; }
root="$(mktemp -d)"; trap 'rm -rf "$root"' EXIT
chmod 755 "$root"
share="$root/usr/share/harness-manager"

install -d "$root/DEBIAN" "$root/usr/bin" "$share"
install -m 755 hm "$share/hm"
install -m 644 VERSION "$share/VERSION"
# Whole folders, so a new file cannot be forgotten. Python's caches stay out.
find hmlib guest -type f ! -path '*/__pycache__/*' ! -name '*.pyc' -print0 | while IFS= read -r -d '' f; do
  mode=644; if [ -x "$f" ]; then mode=755; fi
  install -D -m "$mode" "$f" "$share/$f"
done
install -D -m 644 docs/migrating.md "$share/docs/migrating.md"   # hm help migrate prints it
install -D -m 644 completion/hm.bash "$root/usr/share/bash-completion/completions/hm"
install -D -m 644 completion/_hm "$root/usr/share/zsh/vendor-completions/_hm"
install -D -m 644 completion/hm.fish "$root/usr/share/fish/vendor_completions.d/hm.fish"
install -D -m 644 README.md "$root/usr/share/doc/harness-manager/README.md"
install -m 644 zed-settings.json "$root/usr/share/doc/harness-manager/"
install -D -m 644 packaging/apparmor-profile "$root/etc/apparmor.d/harness-manager"
echo /etc/apparmor.d/harness-manager > "$root/DEBIAN/conffiles"
ln -s ../share/harness-manager/hm "$root/usr/bin/hm"

# A low number, so a file from you or another package wins over it.
install -d "$root/usr/lib/sysctl.d"
cat > "$root/usr/lib/sysctl.d/10-harness-manager.conf" <<'EOT'
# File watchers for harnesses and dev servers. All projects count as one user,
# and the kernel's default of 128 instances runs out with a few of them.
fs.inotify.max_user_instances = 1024
fs.inotify.max_user_watches = 1048576
EOT

cat > "$root/DEBIAN/control" <<EOT
Package: harness-manager
Version: $version
Architecture: all
Maintainer: B00M3000 <B00M3000@users.noreply.github.com>
Section: devel
Priority: optional
Depends: python3 (>= 3.12), curl, ca-certificates, gpg
Recommends: bash-completion
Suggests: docker-ce
Homepage: https://github.com/B00M3000/harness-manager
Description: Run coding harnesses in one container per project
 Claude Code, Qwen Code and Antigravity CLI in one permanent container per
 project, with several accounts per tool, Docker inside, windows that survive a
 dropped connection, and ACP support for editors.
EOT
cat > "$root/DEBIAN/postinst" <<'EOT'
#!/bin/sh
set -e
raise() {   # FILE VALUE: only ever upwards, and a failure does not matter
  now="$(cat "$1" 2>/dev/null)" || return 0
  if [ "$now" -lt "$2" ] 2>/dev/null; then (echo "$2" > "$1") 2>/dev/null || true; fi
}
if [ "$1" = configure ]; then
  # hm starts faster this way, and nobody but root could save these later.
  python3 -m compileall -q /usr/share/harness-manager/hmlib || true
  # Not inside a container, where these belong to the machine outside.
  if [ -e /sys/kernel/security/apparmor/profiles ] && command -v apparmor_parser >/dev/null; then
    apparmor_parser -r -T -W /etc/apparmor.d/harness-manager \
      || echo "harness-manager: could not load the AppArmor profile, so Docker inside projects may not start." >&2
  fi
  raise /proc/sys/fs/inotify/max_user_instances 1024
  raise /proc/sys/fs/inotify/max_user_watches 1048576
  if [ -z "$2" ]; then
    echo "harness-manager: as your normal user, run 'hm setup', then 'hm init'."
  elif dpkg --compare-versions "$2" lt 0.3.0; then
    echo "harness-manager: your projects and logins are from an older version. Nothing is lost. As your normal user, run: hm update"
  fi
fi
EOT
cat > "$root/DEBIAN/prerm" <<'EOT'
#!/bin/sh
# What postinst compiled. dpkg does not know these files.
rm -rf /usr/share/harness-manager/hmlib/__pycache__
EOT
chmod 755 "$root/DEBIAN/postinst" "$root/DEBIAN/prerm"

mkdir -p dist
dpkg-deb --root-owner-group --build "$root" "dist/harness-manager_${version}_all.deb"
# Fixed names, so install.sh can always fetch the latest release.
mkdir -p dist/latest
cp "dist/harness-manager_${version}_all.deb" dist/latest/harness-manager.deb
(cd dist/latest && sha256sum harness-manager.deb > SHA256SUMS)
