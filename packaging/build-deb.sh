#!/usr/bin/env bash
# Builds dist/harness-manager_VERSION_all.deb
set -euo pipefail
cd "$(dirname "$0")/.."
version="$(cat VERSION)"
[[ "$version" =~ ^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ ]] || { echo "VERSION must be MAJOR.MINOR.PATCH, not $version" >&2; exit 1; }
root="$(mktemp -d)"; trap 'rm -rf "$root"' EXIT
chmod 755 "$root"
share="$root/usr/share/harness-manager"
# The unchanged scripts of hm 0.2, for the projects made with it. Always the newest 0.2 that is released: whoever
# has a newer one than this cannot install the package. After a release of 0.2.5 or later, this line is the ONLY one
# to change: the package, its checks and all tests read it from here. "it.sh side" and "it.sh move" have to pass then.
v02=v0.2.4
from="refs/tags/$v02" out=dist
# Only for "it.sh move", to test with a 0.2 that is not released yet: HM_TEST_V02=0.2.5=COMMIT. It never lands in
# dist/latest, which is what gets published.
if [ -n "${HM_TEST_V02:-}" ]; then v02="v${HM_TEST_V02%%=*}" from="${HM_TEST_V02#*=}" out=dist/test; fi
git rev-parse -q --verify "$from^{commit}" >/dev/null \
  || { echo "$from is missing, and the package contains the scripts of $v02. Get it with: git fetch origin tag $v02" >&2; exit 1; }

install -d "$root/DEBIAN" "$root/usr/bin" "$share"
install -m 755 hm "$share/hm"
install -m 644 VERSION "$share/VERSION"
# Whole folders, so a new file cannot be forgotten. Python's caches stay out.
find hmlib guest -type f ! -path '*/__pycache__/*' ! -name '*.pyc' -print0 | while IFS= read -r -d '' f; do
  mode=644; if [ -x "$f" ]; then mode=755; fi
  install -D -m "$mode" "$f" "$share/$f"
done
mkdir "$root/v02-source"
git archive "$from" | tar -x -C "$root/v02-source"
if [ -n "${HM_TEST_V02:-}" ]; then echo "${v02#v}" > "$root/v02-source/VERSION"; fi
"$root/v02-source/packaging/build-deb.sh" >/dev/null   # so it is what the package of 0.2 has
dpkg-deb -x "$root/v02-source/dist/latest/harness-manager.deb" "$root/v02-source/unpacked"
mv "$root/v02-source/unpacked/usr/share/harness-manager" "$share/v02"
rm -r "$root/v02-source"
install -m 755 packaging/hm-fw "$share/hm-fw"
install -D -m 644 packaging/hm-docker.service "$root/usr/lib/systemd/system/hm-docker.service"   # hm setup turns it on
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
Depends: bash, python3 (>= 3.12), curl, ca-certificates, gpg, iproute2, iptables
Recommends: bash-completion
Suggests: docker-ce, docker-compose-plugin
Homepage: https://github.com/B00M3000/harness-manager
Description: Run coding harnesses in one container per project
 Claude Code, Qwen Code and Antigravity CLI in one permanent container per
 project, with several accounts per tool, Docker inside, windows that survive a
 dropped connection, and ACP support for editors.
EOT
cat > "$root/DEBIAN/preinst" <<EOT
#!/bin/sh
set -e
if [ "\$1" = upgrade ] && dpkg --compare-versions "\$2" lt 0.3.0 && dpkg --compare-versions "\$2" gt ${v02#v}; then
  echo "harness-manager: you have hm \$2, and this package brings the commands of ${v02#v} for your old projects. That would be a step back for them. Wait for a newer hm 0.3." >&2
  exit 1
fi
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
  # hm's Docker is never restarted from here: agents would go on, but the ports of projects close for a moment.
  if [ -d /run/systemd/system ]; then systemctl daemon-reload || true; fi
  if [ -n "$2" ] && dpkg --compare-versions "$2" lt 0.3.0; then
    echo "harness-manager: your projects go on as before. To try the new setup beside them, run as your normal user: hm setup"
  elif [ ! -L /etc/systemd/system/multi-user.target.wants/hm-docker.service ]; then
    echo "harness-manager: as your normal user, run 'hm setup', then 'hm init'."
  fi
fi
EOT
cat > "$root/DEBIAN/prerm" <<'EOT'
#!/bin/sh
set -e
enabled() { [ -L /etc/systemd/system/multi-user.target.wants/hm-docker.service ]; }
if [ "$1" = upgrade ] && enabled && dpkg --compare-versions "$2" lt 0.3.0; then
  # The new projects would lose the files they start with, and nobody would notice until the next restart.
  echo "harness-manager: hm $2 cannot run the new projects. As your normal user, run this first: hm setup --undo" >&2
  exit 1
fi
if [ "$1" = remove ] && enabled; then
  echo "harness-manager: stopping the projects in hm's own Docker. Their data stays in /var/lib/hm-docker."
  docker="docker -H unix:///run/hm-docker.sock"
  names="$($docker ps -q 2>/dev/null)" || names=
  if [ -n "$names" ]; then $docker stop -t 30 $names >/dev/null || true; fi
  systemctl disable --now hm-docker >/dev/null 2>&1 || true
  /usr/share/harness-manager/hm-fw down || true
fi
# What postinst compiled. dpkg does not know these files.
rm -rf /usr/share/harness-manager/hmlib/__pycache__
EOT
cat > "$root/DEBIAN/postrm" <<'EOT'
#!/bin/sh
set -e
if [ -d /run/systemd/system ]; then systemctl daemon-reload || true; fi
EOT
chmod 755 "$root"/DEBIAN/{preinst,postinst,prerm,postrm}

mkdir -p "$out/latest"
dpkg-deb --root-owner-group --build "$root" "$out/harness-manager_${version}_all.deb"
# Fixed names, so install.sh can always fetch the latest release.
cp "$out/harness-manager_${version}_all.deb" "$out/latest/harness-manager.deb"
(cd "$out/latest" && sha256sum harness-manager.deb > SHA256SUMS)
