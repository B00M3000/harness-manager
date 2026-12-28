#!/usr/bin/env bash
# Tests install.sh against the local build. Runs as root in a clean container
# with the repo at /repo.
set -euo pipefail
apt-get update -qq && apt-get install -y -qq sudo curl ca-certificates >/dev/null
# Ubuntu 26.04 uses sudo-rs as its sudo, and it has fewer options than the classic one.
if [ "$(. /etc/os-release; echo "$ID$VERSION_ID")" = ubuntu26.04 ]; then
  apt-get install -y -qq sudo-rs >/dev/null
  sudo -V 2>&1 | grep -q sudo-rs || { echo "FAILED: sudo is not sudo-rs, so this would not test it"; exit 1; }
fi
useradd -m dev && echo "dev ALL=(ALL) NOPASSWD:ALL" > /etc/sudoers.d/dev
cp -r /repo/dist/latest /srv/ok; cp -r /srv/ok /srv/bad; echo x >> /srv/bad/harness-manager.deb
run() { su dev -c "cat /repo/install.sh | HM_DOWNLOAD_URL=file://$1 bash"; }
if run /srv/bad; then echo "FAILED: damaged download accepted"; exit 1; fi
if command -v hm; then echo "FAILED: damaged download installed"; exit 1; fi
run /srv/ok
docker compose version
for f in complete.sh acpx claude-worker qwen-models acpx-completion.bash skills/hm-agents/SKILL.md; do   # hm or the image needs them
  [ -r "/usr/share/harness-manager/$f" ] || { echo "FAILED: $f is not in the package"; exit 1; }
done
id -nG dev | grep -qw docker
# hm must work from a session that started before the group was added.
# Record which way it took: sudo leaves SUDO_USER behind.
command -v sg || echo "no sg here"
cat > /usr/local/bin/docker <<'S'
#!/bin/sh
echo "groups: $(id -nG) primary: $(id -gn) args: $*"
echo "kept: ${HM_GIT_TOKEN:-} ${HM_PACKAGES:-} $HOME"
if [ -n "${SUDO_USER:-}" ]; then echo "docker group route: sudo"; else echo "docker group route: sg"; fi
S
chmod +x /usr/local/bin/docker
setpriv --reuid=dev --regid=dev --clear-groups env HOME=/home/dev PATH="$PATH" \
  HM_GIT_TOKEN=dummy HM_PACKAGES="a b" hm down "it's a test" | tee /tmp/out
grep -q 'groups: .*docker.* primary: dev args: .*it.s a test' /tmp/out || { echo "FAILED: docker group not picked up"; exit 1; }
grep -qx 'kept: dummy a b /home/dev' /tmp/out || { echo "FAILED: environment lost"; exit 1; }
sudo -V 2>&1 | sed -n 1p
rm /usr/local/bin/docker
run /srv/ok            # running it again must be harmless

fail() { echo "FAILED: $1"; exit 1; }
# A copy linked by hand hides the package, so the installer has to say so.
ln -s /repo/hm /usr/local/bin/hm
run /srv/ok > /tmp/out; grep -q 'finds another hm first, at /usr/local/bin/hm' /tmp/out || fail "a hidden install was not reported"
rm /usr/local/bin/hm
run /srv/ok > /tmp/out; ! grep -q 'another hm' /tmp/out || fail "false warning about another hm"

# hm update, with a made-up newer release
have="$(hm version)"
repack() {   # DIR VERSION: the same package under another number
  mkdir -p "$1"; dpkg-deb -R /srv/ok/harness-manager.deb /tmp/pkg
  sed -i "s/^Version: .*/Version: $2/" /tmp/pkg/DEBIAN/control; echo "$2" > /tmp/pkg/usr/share/harness-manager/VERSION
  dpkg-deb --root-owner-group -b /tmp/pkg "$1/harness-manager.deb" >/dev/null; rm -r /tmp/pkg
  (cd "$1" && sha256sum harness-manager.deb > SHA256SUMS)
  printf '# Changelog\n\n## Unreleased\n\nnot yet\n\n## %s - 2030-01-01\n\nnew thing \033[31m\n\n## %s - 2029-01-01\n\nold thing\n' "$2" "$have" > "$1/CHANGELOG.md"
}
repack /srv/new 99.0.0; cp -r /srv/new /srv/newbad; echo x >> /srv/newbad/harness-manager.deb
update() { local url="$1" latest="$2"; shift 2; su dev -c "HM_DOWNLOAD_URL=file://$url HM_LATEST=$latest hm update $*" </dev/null 2>&1; }
still() { [ "$(hm version)" = "$have" ] || fail "$1, but hm is now $(hm version)"; }
out="$(update /srv/new 99.0.0 --check)" || fail "update --check: $out"
grep -q 'new thing' <<<"$out" || fail "no release notes"
! grep -qE 'old thing|not yet' <<<"$out" || fail "wrong release notes"
! grep -q $'\033' <<<"$out" || fail "escape codes reached the terminal"
still "--check only looks"
if update /srv/new 99.0.0; then fail "updated without asking"; fi; still "it could not ask"
if update /srv/newbad 99.0.0 --yes; then fail "damaged update accepted"; fi; still "the download was damaged"
if update /srv/new 98.0.0 --yes; then fail "wrong version accepted"; fi; still "the version did not match"
if update /srv/missing 99.0.0 --yes; then fail "missing download accepted"; fi; still "the download was missing"
# The new version finds something in the way: its answer is shown and nothing is installed.
dpkg-deb -R /srv/new/harness-manager.deb /tmp/pkg
echo 'hm_update() { echo "an agent is running ($1 $2)"; exit 3; }' > /tmp/pkg/usr/share/harness-manager/update.sh
mkdir /srv/blocked; cp /srv/new/CHANGELOG.md /srv/blocked/
dpkg-deb --root-owner-group -b /tmp/pkg /srv/blocked/harness-manager.deb >/dev/null; rm -r /tmp/pkg
(cd /srv/blocked && sha256sum harness-manager.deb > SHA256SUMS)
if out="$(update /srv/blocked 99.0.0 --yes)"; then fail "installed although the new version said no"; fi
still "the new version said no"; grep -q "an agent is running (--plan $have)" <<<"$out" || fail "its answer was not shown: $out"
out="$(update /srv/new 0.0.1 --yes)"; grep -q 'is the newest version' <<<"$out" || fail "older release"; still "the release was older"
out="$(update /srv/new 99.0.0 --yes)" || fail "update: $out"
[ "$(hm version)" = 99.0.0 ] || fail "not updated: $out"
grep -q 'need no changes for hm 99.0.0' <<<"$out" || fail "the new version did not finish the update"
echo "install test passed on $(. /etc/os-release; echo "$PRETTY_NAME")"
