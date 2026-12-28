#!/usr/bin/env bash
# Upgrades from a released version to the local build, with real containers:
#   packaging/upgrade-test.sh 0.1.0
# Nothing may be lost, and a running project must not be touched.
set -euo pipefail
cd "$(dirname "$0")/.."
from="$1" P="$HOME/ws/old" conf="$HOME/.config/harness-manager/old.env"
fail() { echo "FAILED: $1" >&2; exit 1; }
inside() { docker exec -w "$P" hm-old bash -c "$1"; }

# Built from its tag, because v0.1.0 was published without files. Needs the tags in the clone.
old="$(mktemp -d)"; git archive "v$from" | tar -x -C "$old"; (cd "$old" && packaging/build-deb.sh)
HM_DOWNLOAD_URL="file://$old/dist/latest" HM_SKIP_SETUP=1 bash install.sh
[ "$(hm version)" = "$from" ] || fail "$from is not installed"
mkdir -p "$P" "$(dirname "$conf")"; echo code > "$P/file"
printf '%s\n' "PROJECT_DIR=$P" HM_BASE_IMAGE=node:24-trixie HM_PACKAGES= HM_MEM=3g DOCKER_MEM=3g HM_DOCKER=1 HM_PORTS=3000 > "$conf"
cp "$conf" /tmp/before.env
hm build old; hm up old
inside 'mkdir -p ~/.accounts/claude/work && echo login > ~/.accounts/claude/work/stand-in && echo token > ~/.config/stand-in && docker volume create keep'
running="$(docker inspect -f '{{.Id}} {{.State.StartedAt}}' hm-old hm-old-docker)"

check() {   # WHEN
  cmp /tmp/before.env "$conf" || fail "settings changed $1"
  [ "$(cat "$P/file")" = code ] || fail "code is gone $1"
  [ "$(inside 'cat ~/.accounts/claude/work/stand-in')" = login ] || fail "the tool login is gone $1"
  [ "$(inside 'cat ~/.config/stand-in')" = token ] || fail "the Git login is gone $1"
  inside 'docker volume inspect keep >/dev/null' || fail "the project's Docker data is gone $1"
  [[ "$(hm accounts old)" = *claude@work* ]] || fail "the account is not listed $1"
  inside 'harness claude@work --version' || fail "Claude does not start $1"
}
new="$(cat VERSION)" latest="$PWD/dist/latest"
if [ "$new" = "$from" ]; then   # between releases, the local build still has the last number, so give it a newer one
  new=99.0.0 latest="$(mktemp -d)"; dpkg-deb -R dist/latest/harness-manager.deb "$latest/pkg"
  sed -i "s/^Version: .*/Version: $new/" "$latest/pkg/DEBIAN/control"; echo "$new" > "$latest/pkg/usr/share/harness-manager/VERSION"
  dpkg-deb --root-owner-group -b "$latest/pkg" "$latest/harness-manager.deb" >/dev/null
  (cd "$latest" && sha256sum harness-manager.deb > SHA256SUMS)
fi
if [ -e "$old/update.sh" ]; then HM_DOWNLOAD_URL="file://$latest" HM_LATEST="$new" hm update --yes
else HM_DOWNLOAD_URL="file://$latest" bash install.sh; fi
[ "$(hm version)" = "$new" ] || fail "the local build is not installed"
[ "$(docker inspect -f '{{.Id}} {{.State.StartedAt}}' hm-old hm-old-docker)" = "$running" ] || fail "the upgrade touched a running project"
check "after the upgrade"
# hm auth also works in a container that the new version did not build.
said="$(HM_GIT_TOKEN=stand-in hm auth old gitea http://127.0.0.1:9 2>&1)" && fail "hm auth logged in to nothing"
[[ "$said" = *"could not reach http://127.0.0.1:9"* ]] || fail "hm auth in the old container: $said"
hm build old; hm up old
[ "$(docker inspect -f '{{.Id}}' hm-old)" != "${running%% *}" ] || fail "hm up did not use the new image"
check "after hm build and hm up"
[[ "$(inside 'acpx config show')" = *'"claude-work"'* ]] || fail "acpx does not know the account that was already there"
inside 'test -x /opt/hm/libexec/qwen-models' || fail "Qwen would not get new models"
hm down old; hm up old
check "after hm down and hm up"
echo "upgrade test passed: $from to $(hm version)"
