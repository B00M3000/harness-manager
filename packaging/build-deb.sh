#!/usr/bin/env bash
# Builds dist/harness-manager_VERSION_all.deb
set -euo pipefail
cd "$(dirname "$0")/.."
version="$(cat VERSION)"
[[ "$version" =~ ^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ ]] || { echo "VERSION must be MAJOR.MINOR.PATCH, not $version" >&2; exit 1; }
root="$(mktemp -d)"; trap 'rm -rf "$root"' EXIT
chmod 755 "$root"
share="$root/usr/share/harness-manager"

install -d "$root/DEBIAN" "$root/usr/bin" "$share" "$root/usr/share/doc/harness-manager"
install -m 755 hm harness git-login claude-worker acpx "$share/"
install -m 644 VERSION acpx-completion.bash init.sh update.sh complete.sh Dockerfile compose.yaml compose.docker.yaml compose.apparmor.yaml zed-settings.json "$share/"
install -D -m 644 skills/hm-agents/SKILL.md "$share/skills/hm-agents/SKILL.md"
install -m 644 README.md "$root/usr/share/doc/harness-manager/"
install -m 755 qwen-models "$share/"
install -D -m 644 packaging/completion.bash "$root/usr/share/bash-completion/completions/hm"
install -D -m 644 packaging/apparmor-profile "$root/etc/apparmor.d/harness-manager"
echo /etc/apparmor.d/harness-manager > "$root/DEBIAN/conffiles"
ln -s ../share/harness-manager/hm "$root/usr/bin/hm"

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
Homepage: https://github.com/B00M3000/harness-manager
Description: Run coding harnesses in one container per project
 Claude Code, Qwen Code and Antigravity CLI in a per-project container, with
 several accounts per tool, a private rootless Docker daemon and ACP support.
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
chmod 755 "$root/DEBIAN/postinst"

mkdir -p dist
dpkg-deb --root-owner-group --build "$root" "dist/harness-manager_${version}_all.deb"
# Fixed names, so install.sh can always fetch the latest release.
mkdir -p dist/latest
cp "dist/harness-manager_${version}_all.deb" dist/latest/harness-manager.deb
(cd dist/latest && sha256sum harness-manager.deb > SHA256SUMS)
