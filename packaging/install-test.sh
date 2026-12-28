#!/usr/bin/env bash
# Tests install.sh, the package, hm setup and hm update without a Docker daemon.
# Runs as root in a clean container with the repo at /repo, after build-deb.sh.
set -euo pipefail
fail() { echo "FAILED: $1"; exit 1; }
apt-get update -qq && apt-get install -y -qq sudo curl ca-certificates >/dev/null
# Ubuntu 26.04 uses sudo-rs as its sudo, and it has fewer options than the classic one.
if [ "$(. /etc/os-release; echo "$ID$VERSION_ID")" = ubuntu26.04 ]; then
  apt-get install -y -qq sudo-rs >/dev/null
  sudo -V 2>&1 | grep -q sudo-rs || fail "sudo is not sudo-rs, so this would not test it"
fi
useradd -m -s /bin/bash dev && echo "dev ALL=(ALL) NOPASSWD:ALL" > /etc/sudoers.d/dev
dev() { su dev -c "$1" </dev/null 2>&1; }
says() { grep -q -- "$1" <<<"$2" || fail "$3: $2"; }

repack() {   # DIR VERSION [SCRIPT]: the local build under another number, with SCRIPT in place of hm
  mkdir -p "$1"; dpkg-deb -R /repo/dist/latest/harness-manager.deb /tmp/pkg
  sed -i "s/^Version: .*/Version: $2/" /tmp/pkg/DEBIAN/control; echo "$2" > /tmp/pkg/usr/share/harness-manager/VERSION
  if [ -n "${3:-}" ]; then printf '%s\n' "$3" > /tmp/pkg/usr/share/harness-manager/hm; fi
  case "$2" in 0.2.*) rm /tmp/pkg/DEBIAN/{preinst,prerm} ;; esac   # those have none, and dpkg would also ask them
  dpkg-deb --root-owner-group -b /tmp/pkg "$1/harness-manager.deb" >/dev/null; rm -r /tmp/pkg
  (cd "$1" && sha256sum harness-manager.deb > SHA256SUMS)
  printf '# Changelog\n\n## Unreleased\n\nnot yet\n\n## %s - 2030-01-01\n\nnew thing \033[31m\n\n## 90.0.0 - 2029-01-01\n\nold thing\n' "$2" > "$1/CHANGELOG.md"
}
# High numbers, so this works before and after the number of a release is raised.
repack /srv/ok 90.0.0; cp -r /srv/ok /srv/bad; echo x >> /srv/bad/harness-manager.deb
run() { dev "cat /repo/install.sh | HM_DOWNLOAD_URL=file://$1 bash"; }

echo "== install"
if out="$(run /srv/bad)"; then fail "damaged download accepted"; fi
says "damaged" "$out" "the wrong error for a damaged download"
if command -v hm; then fail "damaged download installed"; fi
out="$(run /srv/ok)" || fail "install: $out"
says "Next: hm setup" "$out" "no next step after a first install"
[ "$(hm version)" = 90.0.0 ] || fail "hm does not start"
for d in hmlib guest; do diff -r -x __pycache__ "/repo/$d" "/usr/share/harness-manager/$d" || fail "$d is not complete in the package"; done
[ -n "$(find /usr/share/harness-manager/hmlib/__pycache__ -name 'cli.*.pyc')" ] || fail "hm is compiled again at every start"
[ -x /usr/share/harness-manager/guest/boot.sh ] || fail "guest/boot.sh cannot be run"
for f in bash-completion/completions/hm zsh/vendor-completions/_hm fish/vendor_completions.d/hm.fish; do [ -s "/usr/share/$f" ] || fail "no Tab completion: $f"; done
[ "$(dev 'hm __complete "hm wind"')" = window ] || fail "hm does not answer the Tab key"
[ -x /usr/share/harness-manager/hm-fw ] && [ -f /usr/lib/systemd/system/hm-docker.service ] || fail "no Docker service"
v02="$(sed -n 's/^v02=v//p' /repo/packaging/build-deb.sh)"
[ "$(/usr/share/harness-manager/v02/hm version)" = "$v02" ] || fail "the scripts of hm 0.2 are not there"
[ -f /usr/lib/sysctl.d/10-harness-manager.conf ] || fail "no settings for file watchers"
out="$(dev 'hm help migrate')" && says "hm setup --undo" "$out" "no guide for moving"

echo "== hm setup installs Docker"
if out="$(dev 'hm setup')"; then fail "hm setup did not ask"; fi
says "nothing was changed" "$out" "hm setup without a terminal"
if command -v docker; then fail "Docker was installed without asking"; fi
# A container has no systemd to start hm's Docker with, so it ends there.
if out="$(dev 'hm setup --yes')"; then fail "hm setup cannot work without systemd"; fi
says "does not run systemd" "$out" "hm setup --yes"
[ ! -e /etc/hm ] && ! grep -q hm-remap /etc/subuid /etc/passwd || fail "hm setup changed something before it stopped"
docker --version
id -nG dev | grep -qw docker || fail "not in the docker group"

echo "== a session from before the docker group"
# It notes which way hm took: sudo leaves SUDO_USER behind.
cat > /usr/local/bin/docker <<'S'
#!/bin/sh
{ echo "groups: $(id -nG) primary: $(id -gn)"; echo "kept: ${HM_GIT_TOKEN:-} $HOME"
  if [ -n "${SUDO_USER:-}" ]; then echo "route: sudo"; else echo "route: sg"; fi; } >> /tmp/docker.log
[ "$1" = ps ] || { echo "Error: no such object" >&2; exit 1; }
S
chmod +x /usr/local/bin/docker; : > /tmp/docker.log; chmod 666 /tmp/docker.log
old_session() { setpriv --reuid=dev --regid=dev --clear-groups env HOME=/home/dev PATH="$PATH" HM_GIT_TOKEN=dummy "$@" </dev/null 2>&1; }
out="$(old_session hm ls)" || fail "hm ls: $out"
says "No projects yet" "$out" "hm ls"
sort -u /tmp/docker.log
grep -q 'groups: .*docker.* primary: dev' /tmp/docker.log || fail "docker group not picked up"
grep -qx 'kept: dummy /home/dev' /tmp/docker.log || fail "environment lost"
out="$(old_session hm enter "it's a test" || true)"; says "it's a test" "$out" "quotes in an argument"
rm /usr/local/bin/docker

echo "== install again"
out="$(run /srv/ok)" || fail "second install: $out"
says "Next: hm setup" "$out" "no next step after an upgrade"
! grep -q 'another hm' <<<"$out" || fail "false warning about another hm"
# A copy linked by hand hides the package, so the installer has to say so.
ln -s /repo/hm /usr/local/bin/hm
says 'finds another hm first, at /usr/local/bin/hm' "$(run /srv/ok)" "a hidden install was not reported"
rm /usr/local/bin/hm

echo "== hm update"
repack /srv/new 99.0.0; cp -r /srv/new /srv/newbad; echo x >> /srv/newbad/harness-manager.deb
update() { local url="$1" latest="$2"; shift 2; dev "HM_DOWNLOAD_URL=file://$url HM_LATEST=$latest hm update $*"; }
still() { [ "$(hm version)" = 90.0.0 ] || fail "$1, but hm is now $(hm version)"; }
out="$(update /srv/new 99.0.0 --check)" || fail "update --check: $out"
says 'new thing' "$out" "no release notes"
! grep -qE 'old thing|not yet' <<<"$out" || fail "wrong release notes: $out"
! grep -q $'\033' <<<"$out" || fail "escape codes reached the terminal"
still "--check only looks"
if out="$(update /srv/new 99.0.0)"; then fail "updated without asking"; fi
says "nothing was changed" "$out" "hm update without a terminal"; still "it could not ask"
if update /srv/newbad 99.0.0 --yes; then fail "damaged update accepted"; fi; still "the download was damaged"
if update /srv/new 98.0.0 --yes; then fail "wrong version accepted"; fi; still "the version did not match"
if update /srv/missing 99.0.0 --yes; then fail "missing download accepted"; fi; still "the download was missing"
# The new version finds something in the way: its answer is shown and nothing is installed.
repack /srv/blocked 99.0.0 '#!/bin/sh
echo "an agent is running ($*)"; exit 1'
if out="$(update /srv/blocked 99.0.0 --yes)"; then fail "installed although the new version said no"; fi
says "an agent is running (update --plan 90.0.0)" "$out" "its answer was not shown"; still "the new version said no"
out="$(update /srv/new 0.0.1 --yes)" || fail "older release: $out"
says 'nothing to install' "$out" "older release"; still "the release was older"
out="$(update /srv/new 99.0.0 --yes)" || fail "update: $out"
[ "$(hm version)" = 99.0.0 ] || fail "not updated: $out"
says 'need no changes for hm 99.0.0' "$out" "the new version did not finish the update"

echo "== install.sh over an older version"
# It asks the new version first, as hm update does.
repack /srv/no 99.5.0 '#!/bin/sh
echo "too little disk ($*)"; exit 1'
if out="$(run /srv/no)"; then fail "installed although the new version said no"; fi
says "too little disk (update --plan 99.0.0)" "$out" "its answer was not shown"
[ "$(hm version)" = 99.0.0 ] || fail "something was installed"
# Versions before 0.3 do not have the files that the new projects start with.
repack /srv/old 0.2.9 '#!/bin/sh
echo 0.2.9'
ready=/etc/systemd/system/multi-user.target.wants/hm-docker.service
mkdir -p "${ready%/*}"; ln -s /usr/lib/systemd/system/hm-docker.service "$ready"
if out="$(run /srv/old)"; then fail "went back to 0.2 with new projects"; fi
says "hm setup --undo" "$out" "how to go back was not shown"
if out="$(apt-get install -y --allow-downgrades /srv/old/harness-manager.deb 2>&1)"; then fail "apt went back to 0.2 with new projects"; fi
says "hm setup --undo" "$out" "apt did not show how to go back"
[ "$(hm version)" = 99.0.0 ] || fail "0.2 was installed"
rm "$ready"
run /srv/old >/dev/null || fail "0.2 after hm setup --undo"
[ "$(hm version)" = 0.2.9 ] || fail "0.2 was not installed"
# It is newer than the scripts of 0.2 in this package, so its projects would go back to older ones.
if out="$(run /srv/new)"; then fail "replaced a newer 0.2"; fi
says "hm 99.0.0 brings the commands of $v02" "$out" "no reason why a newer 0.2 is not replaced"
if out="$(apt-get install -y /srv/new/harness-manager.deb 2>&1)"; then fail "apt replaced a newer 0.2"; fi
says "a step back" "$out" "apt did not say why"
[ "$(hm version)" = 0.2.9 ] || fail "the newer 0.2 is gone"
repack /srv/older "$v02" "#!/bin/sh
echo $v02"
run /srv/older >/dev/null || fail "$v02 over 0.2.9"
[ "$(hm version)" = "$v02" ] || fail "$v02 was not installed"

echo "== projects of 0.2"
dev 'mkdir -p ~/ws/old ~/.config/harness-manager && printf "PROJECT_DIR=%s\nHM_BASE_IMAGE=node:24-trixie\n" ~/ws/old > ~/.config/harness-manager/old.env'
sum="$(sha256sum /home/dev/.config/harness-manager/old.env)"
out="$(run /srv/new)" || fail "0.3 over 0.2: $out"
says "Your 0.2 projects go on as before" "$out" "no word about the old projects"
out="$(dev 'hm ls')" || fail "hm ls with an old project: $out"
says "Old setup (0.2)" "$out" "the old project is not in the list"
says "HM_BASE_IMAGE=node:24-trixie" "$(dev 'hm config old')" "hm config did not go to the old scripts"
says "go on as before, with the same commands: old" "$(update /srv/new 99.0.0)" "hm update with an old project"
apt-get remove -y -qq harness-manager >/dev/null
[ ! -e /usr/share/harness-manager ] || fail "the package left files behind: $(find /usr/share/harness-manager | head)"
says "Next: hm setup" "$(run /srv/new)" "a new install after a removal"
[ "$(sha256sum /home/dev/.config/harness-manager/old.env)" = "$sum" ] || fail "the settings of the old project changed"
echo "install test passed on $(. /etc/os-release; echo "$PRETTY_NAME")"
