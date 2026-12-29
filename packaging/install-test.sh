#!/usr/bin/env bash
# Tests install.sh, hm update and going back, in a clean container:
#   packaging/install-test.sh IMAGE        such as ubuntu:24.04 or fedora:45
#   packaging/install-test.sh --releases   only make the made-up releases, in dist/test
# Tests the packages in dist/, if they are there. Needs what build-deb.sh needs, and Docker.
set -euo pipefail
have="$(cat "$(dirname "$0")/../VERSION")"
if [ "${1:-}" != --inside ]; then
  [ $# = 1 ] || { sed -n '2,5s/^# *//p' "$0" >&2; exit 1; }
  cd "$(dirname "$0")/.."; rm -rf dist/test; mkdir -p dist/test
  release() {   # NAME VERSION [SED-SCRIPT FILE]: this checkout, with that number and change
    local w; w="$(mktemp -d)"; tar -c --exclude=./.git --exclude=./dist . | tar -x -C "$w"
    echo "$2" > "$w/VERSION"; [ $# -lt 4 ] || sed -i "$3" "$w/$4"
    (cd "$w" && packaging/build-deb.sh >/dev/null); mv "$w/dist/latest" "dist/test/$1"; rm -rf "$w"
    printf '# Changelog\n\n## Unreleased\n\nnot yet\n\n## %s - 2030-01-01\n\nnew thing \033[31m\n\n## %s - 2029-01-01\n\nold thing\n' "$2" "$have" > "dist/test/$1/CHANGELOG.md"
  }
  # The packages in dist/, which CI publishes if they pass. Without them, new ones.
  [ -f "dist/harness-manager_${have}_all.deb" ] || packaging/build-deb.sh >/dev/null
  cp -r dist/latest dist/test/ok
  release new 99.0.0
  # Its answer to "hm update --plan" is no.
  release blocked 99.0.0 '$a hm_update() { echo "an agent is running ($1 $2)"; exit 3; }' update.sh
  # apt and dnf refuse this one.
  release broken 99.0.0 's/bash, curl,/hm-no-such-package, bash, curl,/' packaging/build-deb.sh
  [ "$1" = --releases ] || docker run --rm -v "$PWD:/repo:ro" "$1" bash /repo/packaging/install-test.sh --inside
  exit
fi

fail() { echo "FAILED: $1"; exit 1; }
. /etc/os-release; echo "== $PRETTY_NAME"
if [ "$ID" = fedora ]; then kind=rpm; dnf -y -q install sudo util-linux >/dev/null
else kind=deb; apt-get update -qq && apt-get install -y -qq sudo curl ca-certificates >/dev/null; fi
# Ubuntu 26.04 uses sudo-rs as its sudo, and it has fewer options than the classic one.
if [ "$ID$VERSION_ID" = ubuntu26.04 ]; then
  apt-get install -y -qq sudo-rs >/dev/null
  sudo -V 2>&1 | grep sudo-rs >/dev/null || fail "sudo is not sudo-rs, so this would not test it"
fi
useradd -m dev && echo "dev ALL=(ALL) NOPASSWD:ALL" > /etc/sudoers.d/dev
cp -r /repo/dist/test/* /srv
cp -r /srv/ok /srv/bad; echo x >> "/srv/bad/harness-manager.$kind"
cp -r /srv/ok /srv/nosum; sed -i "/harness-manager[.]$kind\$/d" /srv/nosum/SHA256SUMS
run() { su dev -c "cat /repo/install.sh | HM_DOWNLOAD_URL=file://$1 bash"; }
if run /srv/bad; then fail "damaged download accepted"; fi
if run /srv/nosum; then fail "download without a checksum accepted"; fi
if run /srv/broken; then fail "a package with a missing dependency was installed"; fi
if command -v hm; then fail "a refused download was installed"; fi
run /srv/ok
[ "$(hm version)" = "$have" ] || fail "hm is $(hm version)"
if [ $kind = rpm ]; then [ ! -e /etc/apparmor.d/harness-manager ]; else [ -f /etc/apparmor.d/harness-manager ]; fi || fail "the AppArmor profile belongs in the .deb only"
# The way a shell finds it. bash-completion comes along with the package.
bash -c '. /usr/share/bash-completion/bash_completion; _comp_load hm 2>/dev/null || _completion_loader hm; complete -p hm' || fail "Tab completion"
docker compose version
for f in complete.sh additions additions.sh bring acpx-packages acpx hm-msg claude-worker qwen-models acpx-completion.bash skills/hm-agents/SKILL.md; do   # hm or the image needs them
  [ -r "/usr/share/harness-manager/$f" ] || fail "$f is not in the package"
done
id -nG dev | grep -w docker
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
grep -q 'groups: .*docker.* primary: dev args: .*it.s a test' /tmp/out || fail "docker group not picked up"
grep -qx 'kept: dummy a b /home/dev' /tmp/out || fail "environment lost"
sudo -V 2>&1 | sed -n 1p
# The end of "hm update" looks for running projects, also from such a session, and goes on without Docker.
printf '#!/bin/sh\ncase "$1" in info) id -nG | grep -w docker >/dev/null ;; ps) echo "hm-app|hm-app" ;; esac\n' > /usr/local/bin/docker
finish() { setpriv --reuid=dev --regid=dev --clear-groups env HOME=/home/dev PATH="$PATH" hm update --finish 0.2.2 </dev/null 2>&1; }
out="$(finish)" || fail "the end of hm update without the docker group: $out"
[ "$(grep -c 'need no changes' <<<"$out")" = 1 ] && grep -q 'goes into your running projects now' <<<"$out" || fail "the end of hm update did not pick up the docker group: $out"
printf '#!/bin/sh\nexit 1\n' > /usr/local/bin/docker
out="$(finish)" || fail "the end of hm update without Docker: $out"
[ "$(grep -c 'need no changes' <<<"$out")" = 1 ] && grep -q 'Docker cannot be reached now' <<<"$out" || fail "the end of hm update without Docker said: $out"
rm /usr/local/bin/docker
run /srv/ok            # running it again must be harmless

# A copy linked by hand hides the package, so the installer has to say so. On Fedora,
# /usr/local/sbin can be the same folder as /usr/local/bin.
ln -s /repo/hm /usr/local/bin/hm
run /srv/ok > /tmp/out; grep -qE 'finds another hm first, at /usr/local/s?bin/hm' /tmp/out || fail "a hidden install was not reported: $(cat /tmp/out)"
rm /usr/local/bin/hm
run /srv/ok > /tmp/out; ! grep -q 'another hm' /tmp/out || fail "false warning about another hm"

# hm update, to the made-up newer release
cp -r /srv/new /srv/newbad; echo x >> "/srv/newbad/harness-manager.$kind"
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
if out="$(update /srv/blocked 99.0.0 --yes)"; then fail "installed although the new version said no"; fi
still "the new version said no"; grep -q "an agent is running (--plan $have)" <<<"$out" || fail "its answer was not shown: $out"
if out="$(update /srv/broken 99.0.0 --yes)"; then fail "installed a package with a missing dependency"; fi
still "the install failed"; grep -q "The install failed.*hm is now: $have" <<<"$out" || fail "the failed install was not reported: $out"
out="$(update /srv/new 0.0.1 --yes)"; grep -q 'is the newest version' <<<"$out" || fail "older release"; still "the release was older"
out="$(update /srv/new 99.0.0 --yes)" || fail "update: $out"
[ "$(hm version)" = 99.0.0 ] || fail "not updated: $out"
grep -q 'need no changes for hm 99.0.0' <<<"$out" || fail "the new version did not finish the update"
if [ $kind = deb ]; then
  for old in 0.2.2 0.2.3 0.2.4 0.2.5; do
    echo "== from the published $old, whose hm update knows only the .deb"
    su dev -c "cat /repo/install.sh | HM_INSTALL_VERSION=$old bash"
    [ "$(hm version)" = "$old" ] && grep -q 'dpkg --compare-versions' /usr/share/harness-manager/update.sh || fail "this is not the real $old"
    out="$(update /srv/new 99.0.0 --yes)" || fail "update from $old: $out"
    [ "$(hm version)" = 99.0.0 ] || fail "not updated from $old: $out"
  done
fi
echo "== back to an older version"
out="$(run /srv/ok)" || fail "going back: $out"
still "it should be the older one again"; grep -q 'It was 99.0.0' <<<"$out" || fail "going back was not reported: $out"
echo "install test passed on $PRETTY_NAME"
