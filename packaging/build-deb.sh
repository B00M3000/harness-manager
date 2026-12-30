#!/usr/bin/env bash
# Builds the .deb for Ubuntu and the .rpm for Fedora from one list of files, into dist/.
# Needs git, dpkg-deb and rpmbuild: "apt install rpm" on Ubuntu, "dnf install rpm-build dpkg" on Fedora.
set -euo pipefail
cd "$(dirname "$0")/.."
version="$(cat VERSION)"
[[ "$version" =~ ^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ ]] || { echo "VERSION must be MAJOR.MINOR.PATCH, not $version" >&2; exit 1; }
deb="harness-manager_${version}_all.deb" rpm="harness-manager-$version-1.noarch.rpm"
tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
root="$tmp/root"; share="$root/usr/share/harness-manager"
# The unchanged scripts of hm 0.2, for the projects made with it. Always the newest 0.2 that is released: whoever
# has a newer one than this cannot install the package. After a release of 0.2 this line is the ONLY one to change:
# the package, its checks and all tests read it from here. "it.sh side" and "it.sh move" have to pass then.
# v02=vNUMBER=COMMIT tests with a 0.2 before its release. Nothing with that in it can be released (publish.sh).
v02=v0.2.9=1bdaab889498769c3ac6937097dd04f8c7b11d74
from="refs/tags/$v02"; case "$v02" in *=*) from="${v02#*=}" v02="${v02%%=*}" ;; esac
git rev-parse -q --verify "$from^{commit}" >/dev/null \
  || { echo "$from is missing, and the package contains the scripts of $v02. Get it with: git fetch --tags origin" >&2; exit 1; }

# --- what both packages contain
install -d "$root/usr/bin" "$share"
install -m 755 hm "$share/hm"
install -m 644 VERSION "$share/VERSION"
# Whole folders, so a new file cannot be forgotten. Python's caches stay out.
find hmlib guest -type f ! -path '*/__pycache__/*' ! -name '*.pyc' -print0 | while IFS= read -r -d '' f; do
  mode=644; if [ -x "$f" ]; then mode=755; fi
  install -D -m "$mode" "$f" "$share/$f"
done
mkdir "$tmp/v02"
git archive "$from" | tar -x -C "$tmp/v02"
echo "${v02#v}" > "$tmp/v02/VERSION"   # a commit from before the release still has the number before it
"$tmp/v02/packaging/build-deb.sh" >/dev/null   # so it is what the package of 0.2 has
dpkg-deb -x "$tmp/v02/dist/latest/harness-manager.deb" "$tmp/v02/unpacked"
mv "$tmp/v02/unpacked/usr/share/harness-manager" "$share/v02"
install -m 755 packaging/hm-fw packaging/hm-keep "$share/"
install -D -m 644 packaging/hm-docker.service "$root/usr/lib/systemd/system/hm-docker.service"   # hm setup turns it on
install -m 644 packaging/hm-fw.service "$root/usr/lib/systemd/system/"                           # and that one starts this one
install -D -m 644 docs/migrating.md "$share/docs/migrating.md"   # hm help migrate prints it
packaging/hm-keep --id "$share" > "$tmp/ID"      # after everything that belongs to a version is there
install -m 644 "$tmp/ID" "$share/ID"
install -D -m 644 completion/hm.bash "$root/usr/share/bash-completion/completions/hm"
install -D -m 644 completion/hm.fish "$root/usr/share/fish/vendor_completions.d/hm.fish"
install -D -m 644 README.md "$root/usr/share/doc/harness-manager/README.md"
install -m 644 LICENSE "$root/usr/share/doc/harness-manager/"
install -m 644 zed-settings.json "$root/usr/share/doc/harness-manager/"
ln -s ../share/harness-manager/hm "$root/usr/bin/hm"
# A low number, so a file from you or another package wins over it.
install -d "$root/usr/lib/sysctl.d"
cat > "$root/usr/lib/sysctl.d/10-harness-manager.conf" <<'EOT'
# File watchers for harnesses and dev servers. All projects count as one user,
# and the kernel's default of 128 instances runs out with a few of them.
fs.inotify.max_user_instances = 1024
fs.inotify.max_user_watches = 1048576
EOT

url=https://github.com/B00M3000/harness-manager summary="Run coding harnesses in one container per project"
about="Claude Code, Qwen Code and Antigravity CLI in one permanent container per
project, with several accounts per tool, Docker inside, windows that survive a
dropped connection, and ACP support for editors."

# --- what both do around the install, in plain sh
before_install="$(cat <<EOT
older() { [ "\$1" != "\$2" ] && [ "\$(printf '%s\n' "\$1" "\$2" | sort -V | sed -n 1p)" = "\$1" ]; }
if [ -n "\$old" ] && older "\$old" 0.3.0 && older ${v02#v} "\$old"; then
  echo "harness-manager: you have hm \$old, and this package brings the commands of ${v02#v} for your old projects. That would be a step back for them. Wait for a newer hm 0.3." >&2
  exit 1
fi
EOT
)"
after_install="$(cat <<'EOT'
raise() {   # FILE VALUE: only ever upwards, and a failure does not matter
  now="$(cat "$1" 2>/dev/null)" || return 0
  if [ "$now" -lt "$2" ] 2>/dev/null; then (echo "$2" > "$1") 2>/dev/null || true; fi
}
# hm starts faster this way, and nobody but root could save these later.
python3 -m compileall -q /usr/share/harness-manager/hmlib || true
raise /proc/sys/fs/inotify/max_user_instances 1024
raise /proc/sys/fs/inotify/max_user_watches 1048576
# hm's Docker is never restarted from here: agents would go on, but the ports of projects close for a moment.
if [ -d /run/systemd/system ]; then
  systemctl daemon-reload || true
  # Only what looks after hm's firewall rules. So the rules of this version hold now. That ends no connection.
  if [ -L /etc/systemd/system/multi-user.target.wants/hm-docker.service ]; then systemctl restart hm-fw.service || true; fi
fi
EOT
)"
before_removal="$(cat <<'EOT'
if [ -L /etc/systemd/system/multi-user.target.wants/hm-docker.service ]; then
  echo "harness-manager: stopping the projects in hm's own Docker. Their data stays in /var/lib/hm-docker."
  docker="docker -H unix:///run/hm-docker.sock"
  if ! names="$(timeout 60 $docker ps -q 2>/dev/null)"; then   # projects go on without the service, and only it can stop them
    systemctl reset-failed hm-docker >/dev/null 2>&1 || true
    timeout 60 systemctl start hm-docker >/dev/null 2>&1 || true
    names="$(timeout 60 $docker ps -q 2>/dev/null)" \
      || { names=; echo "harness-manager: hm's Docker does not answer. What still runs in your new projects goes on until this machine restarts."; }
  fi
  if [ -n "$names" ]; then $docker stop -t 30 $names >/dev/null || true; fi
  systemctl disable --now hm-docker >/dev/null 2>&1 || true
  /usr/share/harness-manager/hm-fw down || true
fi
EOT
)"
# hm-fw stops its service when the package goes. An older hm that takes its place may not have that service.
after_removal='if [ -d /run/systemd/system ]; then
  if [ ! -e /usr/lib/systemd/system/hm-fw.service ]; then systemctl stop hm-fw.service >/dev/null 2>&1 || true; fi
  systemctl daemon-reload || true
fi'
# A copy of this version for the projects that get it. The .rpm does it at the very end, when the files of the version before are gone.
keep=/usr/share/harness-manager/hm-keep
# Projects need their versions for as long as they are there, also while hm is not installed.
forget='if [ ! -e /var/lib/hm-docker ]; then rm -rf /var/lib/harness-manager; fi'
compiled=/usr/share/harness-manager/hmlib/__pycache__   # by after_install, so the package managers do not know it

# --- the .rpm: exactly that. cpio is for "hm update", which looks into the next .rpm.
# bash-completion is required, because dnf can leave out what is only recommended.
# The macros keep the files as they are and the name of this machine out of the package.
# An rpm is not asked before another version replaces it, but the installed one may have a trigger on that. So hm
# watches its own name, and stops a step back to 0.2 there, as the .deb does in its prerm.
cp -a "$root" "$tmp/fedora"
install -D -m 644 completion/_hm "$tmp/fedora/usr/share/zsh/site-functions/_hm"
install -D -m 644 packaging/hm-docker-fedora.conf "$tmp/fedora/usr/lib/systemd/system/hm-docker.service.d/fedora.conf"
in_spec() { sed 's/%/%%/g' <<<"$1"; }
cat > "$tmp/spec" <<EOT
Name: harness-manager
Version: $version
Release: 1
Summary: $summary
License: MIT
URL: $url
BuildArch: noarch
AutoReqProv: no
Requires: bash, python3 >= 3.12, curl, ca-certificates, /usr/bin/gpg, iproute, iptables, bash-completion, cpio, findutils, gawk, tar, util-linux-core
%description
$about
%install
cp -a "$tmp/fedora/." "%{buildroot}/"
%pre
old="\$(cat /usr/share/harness-manager/VERSION 2>/dev/null)" || old=
$(in_spec "$before_install")
%post
$(in_spec "$after_install")
%triggerprein -- harness-manager < 0.3.0
if [ -L /etc/systemd/system/multi-user.target.wants/hm-docker.service ]; then
  echo "harness-manager: hm 0.2 cannot run the new projects. As your normal user, run this first: hm setup --undo" >&2
  exit 1
fi
%preun
if [ "\$1" = 0 ]; then
$(in_spec "$before_removal")
rm -rf $compiled
fi
%postun
$after_removal
if [ "\$1" = 0 ]; then $forget; fi
%posttrans
$keep
%files
%defattr(-,root,root)
$(cd "$tmp/fedora" && find usr/share/harness-manager usr/share/doc/harness-manager usr/lib/systemd/system/hm-docker.service.d -type d -printf '%%dir /%p\n')
$(find "$tmp/fedora" \( -type f -o -type l \) -printf '/%P\n')
EOT
rpmbuild -bb --quiet --define "_topdir $tmp/rpm" --define '_buildhost localhost' --define '__os_install_post %{nil}' "$tmp/spec"

# --- the .deb: the same, and the AppArmor profile, which Ubuntu needs. Fedora has SELinux instead.
install -D -m 644 completion/_hm "$root/usr/share/zsh/vendor-completions/_hm"
install -D -m 644 packaging/apparmor-profile "$root/etc/apparmor.d/harness-manager"
install -d "$root/DEBIAN"
echo /etc/apparmor.d/harness-manager > "$root/DEBIAN/conffiles"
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
Homepage: $url
License: MIT
Description: $summary
$(sed 's/^/ /' <<<"$about")
EOT
cat > "$root/DEBIAN/preinst" <<EOT
#!/bin/sh
set -e
old=; if [ "\$1" = upgrade ]; then old="\$2"; fi
$before_install
EOT
cat > "$root/DEBIAN/postinst" <<EOT
#!/bin/sh
set -e
[ "\$1" = configure ] || exit 0
$keep
$after_install
# Not inside a container, where these belong to the machine outside.
if [ -e /sys/kernel/security/apparmor/profiles ] && command -v apparmor_parser >/dev/null; then
  apparmor_parser -r -T -W /etc/apparmor.d/harness-manager \\
    || echo "harness-manager: could not load the AppArmor profile, so Docker inside projects may not start." >&2
fi
if [ -n "\$2" ] && dpkg --compare-versions "\$2" lt 0.3.0; then
  echo "harness-manager: your projects go on as before. To try the new setup beside them, run as your normal user: hm setup"
elif [ ! -L /etc/systemd/system/multi-user.target.wants/hm-docker.service ]; then
  echo "harness-manager: as your normal user, run 'hm setup', then 'hm init'."
fi
EOT
cat > "$root/DEBIAN/prerm" <<EOT
#!/bin/sh
set -e
if [ "\$1" = upgrade ] && [ -L /etc/systemd/system/multi-user.target.wants/hm-docker.service ] && dpkg --compare-versions "\$2" lt 0.3.0; then
  # The new projects would lose the files they start with, and nobody would notice until the next restart.
  echo "harness-manager: hm \$2 cannot run the new projects. As your normal user, run this first: hm setup --undo" >&2
  exit 1
fi
if [ "\$1" = upgrade ] && dpkg --compare-versions "\$2" lt 0.3.1 && [ -d /run/systemd/system ]; then
  systemctl stop hm-fw.service >/dev/null 2>&1 || true   # 0.3.0 does not have it
fi
if [ "\$1" = remove ]; then
$before_removal
fi
rm -rf $compiled
EOT
cat > "$root/DEBIAN/postrm" <<EOT
#!/bin/sh
set -e
$after_removal
case "\$1" in remove|purge) $forget ;; esac
EOT
chmod 755 "$root" "$root"/DEBIAN/{preinst,postinst,prerm,postrm}

# Fixed names in latest/, so install.sh can always fetch the latest release.
mkdir -p dist/latest
dpkg-deb --root-owner-group --build "$root" "dist/$deb"
cp "$tmp/rpm/RPMS/noarch/$rpm" dist/
cp "dist/$deb" dist/latest/harness-manager.deb
cp "dist/$rpm" dist/latest/harness-manager.rpm
# hm 0.2.2 to 0.2.5 update only if checking this file gives one line, for the .deb. So the
# other files are comments, which sha256sum skips. Whoever needs them removes the "# ".
cd dist
(cd latest && sha256sum harness-manager.deb && sha256sum harness-manager.rpm | sed 's/^/# /') > latest/SHA256SUMS
sha256sum "$deb" "$rpm" | sed 's/^/# /' >> latest/SHA256SUMS
