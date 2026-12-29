#!/usr/bin/env bash
# Builds the .deb for Ubuntu and the .rpm for Fedora from one list of files, into dist/.
# Needs dpkg-deb and rpmbuild: "apt install rpm" on Ubuntu, "dnf install rpm-build dpkg" on Fedora.
set -euo pipefail
cd "$(dirname "$0")/.."
version="$(cat VERSION)"
[[ "$version" =~ ^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ ]] || { echo "VERSION must be MAJOR.MINOR.PATCH, not $version" >&2; exit 1; }
deb="harness-manager_${version}_all.deb" rpm="harness-manager-$version-1.noarch.rpm"
tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
root="$tmp/root"; share="$root/usr/share/harness-manager"

# What both packages contain.
install -d "$root/usr/bin" "$share" "$root/usr/share/doc/harness-manager"
install -m 755 hm harness git-login claude-worker acpx qwen-models hm-msg bring "$share/"
install -m 644 VERSION additions additions.sh acpx-packages acpx-completion.bash init.sh update.sh complete.sh Dockerfile compose.yaml compose.docker.yaml compose.apparmor.yaml zed-settings.json "$share/"
install -D -m 644 skills/hm-agents/SKILL.md "$share/skills/hm-agents/SKILL.md"
install -m 644 README.md LICENSE "$root/usr/share/doc/harness-manager/"
install -D -m 644 packaging/completion.bash "$root/usr/share/bash-completion/completions/hm"
ln -s ../share/harness-manager/hm "$root/usr/bin/hm"
url=https://github.com/B00M3000/harness-manager summary="Run coding harnesses in one container per project"
about="Claude Code, Qwen Code and Antigravity CLI in a per-project container, with
several accounts per tool, a private rootless Docker daemon and ACP support."

# The .rpm: exactly that. cpio is for "hm update", which looks into the next .rpm.
# bash-completion is required, because dnf can leave out what is only recommended.
# The macros keep the files as they are and the name of this machine out of the package.
cat > "$tmp/spec" <<EOF
Name: harness-manager
Version: $version
Release: 1
Summary: $summary
License: MIT
URL: $url
BuildArch: noarch
AutoReqProv: no
Requires: bash, curl, ca-certificates, bash-completion, cpio, findutils, gawk, tar, util-linux-core
%description
$about
%install
cp -a "$root/." "%{buildroot}/"
%files
%defattr(-,root,root)
$(cd "$root" && find usr/share/harness-manager usr/share/doc/harness-manager -type d -printf '%%dir /%p\n')
$(find "$root" \( -type f -o -type l \) -printf '/%P\n')
EOF
rpmbuild -bb --quiet --define "_topdir $tmp/rpm" --define '_buildhost localhost' --define '__os_install_post %{nil}' "$tmp/spec"

# The .deb: the same, and the AppArmor profile, which Ubuntu needs. Fedora has SELinux instead.
install -d "$root/DEBIAN"
install -D -m 644 packaging/apparmor-profile "$root/etc/apparmor.d/harness-manager"
echo /etc/apparmor.d/harness-manager > "$root/DEBIAN/conffiles"
cat > "$root/DEBIAN/control" <<EOF
Package: harness-manager
Version: $version
Architecture: all
Maintainer: B00M3000 <B00M3000@users.noreply.github.com>
Section: devel
Priority: optional
Depends: bash, curl, ca-certificates
Recommends: bash-completion
Suggests: docker-ce, docker-compose-plugin
Homepage: $url
License: MIT
Description: $summary
$(sed 's/^/ /' <<<"$about")
EOF
cat > "$root/DEBIAN/postinst" <<'EOF'
#!/bin/sh
set -e
if [ "$1" = configure ]; then
  if [ -f /proc/sys/kernel/apparmor_restrict_unprivileged_userns ] && command -v apparmor_parser >/dev/null; then
    apparmor_parser -r -T -W /etc/apparmor.d/harness-manager \
      || echo "harness-manager: could not load the AppArmor profile; Docker inside projects may not start." >&2
  fi
  echo "harness-manager: as your normal user, run 'hm setup' (first install only), then 'hm init'. Upgrade later with 'hm update'."
fi
EOF
chmod 755 "$root" "$root/DEBIAN/postinst"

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
