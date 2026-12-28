#!/usr/bin/env bash
# Builds dist/harness-manager_VERSION_all.deb
set -euo pipefail
cd "$(dirname "$0")/.."
version="$(cat VERSION)"
root="$(mktemp -d)"; trap 'rm -rf "$root"' EXIT
chmod 755 "$root"
share="$root/usr/share/harness-manager"

install -d "$root/DEBIAN" "$root/usr/bin" "$share" "$root/usr/share/doc/harness-manager"
install -m 755 hm harness "$share/"
install -m 644 VERSION Dockerfile compose.yaml compose.docker.yaml zed-settings.json "$share/"
install -m 644 README.md "$root/usr/share/doc/harness-manager/"
ln -s ../share/harness-manager/hm "$root/usr/bin/hm"

cat > "$root/DEBIAN/control" <<EOF
Package: harness-manager
Version: $version
Architecture: all
Maintainer: B00M3000 <B00M3000@users.noreply.github.com>
Section: devel
Priority: optional
Depends: bash, curl, ca-certificates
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
  echo "harness-manager: as your normal user, run 'hm setup' (first install only), 'hm build', then 'hm up DIR'."
fi
EOF
chmod 755 "$root/DEBIAN/postinst"

mkdir -p dist
dpkg-deb --root-owner-group --build "$root" "dist/harness-manager_${version}_all.deb"
