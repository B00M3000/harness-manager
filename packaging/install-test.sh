#!/usr/bin/env bash
# Tests install.sh, the packages, hm setup and hm update without a Docker daemon, in a clean container:
#   packaging/install-test.sh IMAGE        such as ubuntu:24.04 or fedora:45
#   packaging/install-test.sh --releases   only make the made-up releases, in dist/test
# Tests the packages in dist/, if they are there. Needs what build-deb.sh needs, and Docker.
set -euo pipefail
v02_line="$(sed -n 's/^v02=v//p' "$(dirname "$0")/build-deb.sh")"; v02="${v02_line%%=*}"   # 0.2.6, or 0.2.6=COMMIT before its release
if [ "${1:-}" != --inside ]; then
  [ $# = 1 ] || { sed -n '2,5s/^# *//p' "$0" >&2; exit 1; }
  cd "$(dirname "$0")/.."; rm -rf dist/test; mkdir -p dist/test
  [ -f "dist/harness-manager_$(cat VERSION)_all.deb" ] || packaging/build-deb.sh >/dev/null
  GIT_DIR="$(git rev-parse --absolute-git-dir)"; export GIT_DIR   # the copies need it for the scripts of 0.2
  release() {   # NAME VERSION [COMMAND]: this checkout, with that number and what COMMAND changes
    local w; w="$(mktemp -d)"; tar -c --exclude=./.git --exclude=./dist . | tar -x -C "$w"; build "$w" "$@"; }
  release_02() {   # NAME VERSION: the scripts of 0.2 that the package has, as a release of their own
    local w; w="$(mktemp -d)"; case "$v02_line" in *=*) git archive "${v02_line#*=}" ;; *) git archive "refs/tags/v$v02" ;; esac | tar -x -C "$w"; build "$w" "$@"; }
  build() {
    echo "$3" > "$1/VERSION"; (cd "$1"; eval "${4:-}"; packaging/build-deb.sh >/dev/null); mv "$1/dist/latest" "dist/test/$2"; rm -rf "$1"
    printf '# Changelog\n\n## Unreleased\n\nnot yet\n\n## %s - 2030-01-01\n\nnew thing \033[31m\n\n## 90.0.0 - 2029-01-01\n\nold thing\n' "$3" > "dist/test/$2/CHANGELOG.md"
  }
  # High numbers, so this works before and after the number of a release is raised. "ok" is compared with dist/ below.
  release ok 90.0.0; cp -r dist/latest dist/test/dist
  release new 99.0.0
  # Something is in the way of these: their answer to "hm update --plan" is no.
  release blocked 99.0.0 'printf "#!/bin/sh\necho \"an agent is running (\$*)\"; exit 1\n" > hm'
  release no 99.5.0 'printf "#!/bin/sh\necho \"too little disk (\$*)\"; exit 1\n" > hm'
  # apt and dnf refuse this one.
  release broken 99.0.0 'sed -i "s/bash, python3 /hm-no-such-package, bash, python3 /" packaging/build-deb.sh'
  release_02 newer-02 0.2.99; release_02 v02 "$v02"
  # Later versions, for "versions" in it.sh. "again" has the number of "later" and other files.
  if [ "$1" = --releases ]; then
    release later 0.3.99 'packaging/made-up.sh 0.3.99 RESTART'
    release again 0.3.99 'packaging/made-up.sh 0.3.99 "RESTART, security=True" again'
    release between 0.3.98 'packaging/made-up.sh 0.3.98 LIVE'
  fi
  [ "$1" = --releases ] || docker run --rm -v "$PWD:/repo:ro" "$1" bash /repo/packaging/install-test.sh --inside
  exit
fi

fail() { echo "FAILED: $1"; exit 1; }
. /etc/os-release; echo "== $PRETTY_NAME"
if [ "$ID" = fedora ]; then kind=rpm; dnf -y -q install sudo util-linux cpio diffutils >/dev/null
else kind=deb; apt-get update -qq && apt-get install -y -qq sudo curl ca-certificates >/dev/null; fi
# Ubuntu 26.04 uses sudo-rs as its sudo, and it has fewer options than the classic one.
if [ "$ID$VERSION_ID" = ubuntu26.04 ]; then
  apt-get install -y -qq sudo-rs >/dev/null
  sudo -V 2>&1 | grep sudo-rs >/dev/null || fail "sudo is not sudo-rs, so this would not test it"
fi
useradd -m -s /bin/bash dev && echo "dev ALL=(ALL) NOPASSWD:ALL" > /etc/sudoers.d/dev
dev() { su dev -c "$1" </dev/null 2>&1; }
says() { grep -q -- "$1" <<<"$2" || fail "$3: $2"; }
install_alone() {   # DIR: without install.sh
  if [ $kind = rpm ]; then dnf install -y "$1/harness-manager.rpm"; else apt-get install -y --allow-downgrades "$1/harness-manager.deb"; fi 2>&1; }
remove() { if [ $kind = rpm ]; then dnf remove -y -q harness-manager; else apt-get remove -y -qq harness-manager; fi >/dev/null; }

cp -r /repo/dist/test/* /srv
cp -r /srv/ok /srv/bad; echo x >> "/srv/bad/harness-manager.$kind"
cp -r /srv/ok /srv/nosum; sed -i "/harness-manager[.]$kind\$/d" /srv/nosum/SHA256SUMS
echo "== the package that is tested here is the one in dist/, but for its number"
for n in dist ok; do
  mkdir -p "/tmp/look/$n"
  if [ $kind = rpm ]; then
    (cd "/tmp/look/$n" && rpm2cpio "/srv/$n/harness-manager.rpm" | cpio -idm --quiet)
    rpm -qp --scripts --requires "/srv/$n/harness-manager.rpm" > "/tmp/look/$n/around"
  else dpkg-deb -R "/srv/$n/harness-manager.deb" "/tmp/look/$n"; sed -i '/^Version: /d' "/tmp/look/$n/DEBIAN/control"; fi
  rm "/tmp/look/$n/usr/share/harness-manager/"{VERSION,ID}
done
diff -r /tmp/look/dist /tmp/look/ok || fail "they differ"
run() { dev "cat /repo/install.sh | HM_DOWNLOAD_URL=file://$1 bash"; }

echo "== install"
if out="$(run /srv/bad)"; then fail "damaged download accepted"; fi
says "damaged" "$out" "the wrong error for a damaged download"
if run /srv/nosum; then fail "download without a checksum accepted"; fi
if run /srv/broken; then fail "a package with a missing dependency was installed"; fi
if command -v hm; then fail "a refused download was installed"; fi
out="$(run /srv/ok)" || fail "install: $out"
says "Next: hm setup" "$out" "no next step after a first install"
[ "$(hm version)" = 90.0.0 ] || fail "hm does not start"
kept=/var/lib/harness-manager/versions share=/usr/share/harness-manager   # every version that was installed, for the projects that have it
copied() {   # IDS: these are there, complete, and belong to root alone
  [ "$(ls -A $kept)" = "$(sort <<<"$1")" ] || fail "the copies are $(ls -A $kept | xargs), not $(xargs <<<"$1")"
  [ -z "$(find $kept \( ! -user root -o ! -group root -o -perm /022 \) -print)" ] || fail "somebody else could change a copy"; }
first="$(cat $share/ID)"; copied "$first"
for f in hm hmlib guest docs VERSION ID; do diff -r -x __pycache__ $share/$f "$kept/$first/$f" || fail "$f is not complete in the copy"; done
[ "$("$kept/$first/hm" version)" = 90.0.0 ] && [ -n "$(find "$kept/$first/hmlib/__pycache__" -name 'cli.*.pyc')" ] || fail "the hm in the copy does not start"
inodes() { find "$kept/$first" -printf '%p %i %m %T@\n' | sort; }; inodes > /tmp/inodes
for d in hmlib guest; do diff -r -x __pycache__ "/repo/$d" "/usr/share/harness-manager/$d" || fail "$d is not complete in the package"; done
[ -n "$(find /usr/share/harness-manager/hmlib/__pycache__ -name 'cli.*.pyc')" ] || fail "hm is compiled again at every start"
[ -x /usr/share/harness-manager/guest/boot.sh ] || fail "guest/boot.sh cannot be run"
if [ $kind = rpm ]; then zsh=site-functions; else zsh=vendor-completions; fi
for f in bash-completion/completions/hm "zsh/$zsh/_hm" fish/vendor_completions.d/hm.fish; do [ -s "/usr/share/$f" ] || fail "no Tab completion: $f"; done
# The way a shell finds it. bash-completion comes along with the package.
bash -c '. /usr/share/bash-completion/bash_completion; _comp_load hm 2>/dev/null || _completion_loader hm; complete -p hm' || fail "Tab completion in bash"
if [ $kind = rpm ]; then [ ! -e /etc/apparmor.d/harness-manager ]; else [ -f /etc/apparmor.d/harness-manager ]; fi || fail "the AppArmor profile belongs in the .deb only"
[ "$(dev 'hm __complete "hm wind"')" = window ] || fail "hm does not answer the Tab key"
dropin=/usr/lib/systemd/system/hm-docker.service.d/fedora.conf
[ -x /usr/share/harness-manager/hm-fw ] && [ -f /usr/lib/systemd/system/hm-docker.service ] && [ -f /usr/lib/systemd/system/hm-fw.service ] || fail "no Docker service"
if [ $kind = rpm ]; then [ -f $dropin ]; else [ ! -e $dropin ]; fi || fail "what hides firewalld from hm's Docker belongs in the .rpm only"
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
id -nG dev | grep -w docker >/dev/null || fail "not in the docker group"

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
says 'finds another hm first, at /usr/local/s\?bin/hm' "$(run /srv/ok)" "a hidden install was not reported"   # on Fedora these can be one folder
rm /usr/local/bin/hm

echo "== hm update"
cp -r /srv/new /srv/newbad; echo x >> "/srv/newbad/harness-manager.$kind"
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
if out="$(update /srv/blocked 99.0.0 --yes)"; then fail "installed although the new version said no"; fi
says "an agent is running (update --plan 90.0.0)" "$out" "its answer was not shown"; still "the new version said no"
if out="$(update /srv/broken 99.0.0 --yes)"; then fail "installed a package with a missing dependency"; fi
says "The install failed.*hm is now: 90.0.0" "$out" "the failed install was not reported"; still "the install failed"
out="$(update /srv/new 0.0.1 --yes)" || fail "older release: $out"
says 'nothing to install' "$out" "older release"; still "the release was older"
out="$(update /srv/new 99.0.0 --yes)" || fail "update: $out"
[ "$(hm version)" = 99.0.0 ] || fail "not updated: $out"
second="$(cat $share/ID)"; copied "$first
$second"; inodes | diff /tmp/inodes - || fail "hm update changed the copy of the version before"
says 'need no changes for hm 99.0.0' "$out" "the new version did not finish the update"

echo "== install.sh over an older version"
# It asks the new version first, as hm update does.
if out="$(run /srv/no)"; then fail "installed although the new version said no"; fi
says "too little disk (update --plan 99.0.0)" "$out" "its answer was not shown"
[ "$(hm version)" = 99.0.0 ] || fail "something was installed"
# Versions before 0.3 do not have the files that the new projects start with.
ready=/etc/systemd/system/multi-user.target.wants/hm-docker.service
mkdir -p "${ready%/*}"; ln -s /usr/lib/systemd/system/hm-docker.service "$ready"
if out="$(run /srv/newer-02)"; then fail "went back to 0.2 with new projects"; fi
says "hm setup --undo" "$out" "how to go back was not shown"
if out="$(install_alone /srv/newer-02)"; then fail "the package manager went back to 0.2 with new projects: $out"; fi
says "hm setup --undo" "$out" "the package did not show how to go back"
[ "$(hm version)" = 99.0.0 ] || fail "0.2 was installed"
rm "$ready"
out="$(run /srv/newer-02)" || fail "0.2 after hm setup --undo: $out"
says "It was 99.0.0" "$out" "going back was not reported"
[ "$(hm version)" = 0.2.99 ] || fail "0.2 was not installed"
# It is newer than the scripts of 0.2 in this package, so its projects would go back to older ones.
if out="$(run /srv/new)"; then fail "replaced a newer 0.2"; fi
says "hm 99.0.0 brings the commands of $v02" "$out" "no reason why a newer 0.2 is not replaced"
if out="$(install_alone /srv/new)"; then fail "the package replaced a newer 0.2"; fi
says "a step back" "$out" "the package did not say why"
[ "$(hm version)" = 0.2.99 ] || fail "the newer 0.2 is gone"
run /srv/v02 >/dev/null || fail "$v02 over 0.2.99"
[ "$(hm version)" = "$v02" ] || fail "$v02 was not installed"

echo "== projects of 0.2"
dev 'mkdir -p ~/ws/old ~/.config/harness-manager && printf "PROJECT_DIR=%s\nHM_BASE_IMAGE=node:24-trixie\n" ~/ws/old > ~/.config/harness-manager/old.env'
sum="$(sha256sum /home/dev/.config/harness-manager/old.env)"
out="$(update /srv/new 99.0.0 --yes)" || fail "hm update of $v02: $out"   # that is the update.sh of 0.2
says "go on as before, with the same commands: old" "$out" "$v02 did not show what 0.3 says"
[ "$(hm version)" = 99.0.0 ] || fail "$v02 did not install it: $out"
if [ $kind = deb ]; then
  for v in 0.2.2 0.2.3 0.2.4 0.2.5; do
    echo "== from the published $v, whose hm update knows only the .deb"
    out="$(dev "cat /repo/install.sh | HM_INSTALL_VERSION=$v bash")" && [ "$(hm version)" = $v ] || fail "$v was not installed: $out"
    out="$(update /srv/new 99.0.0 --yes)" && [ "$(hm version)" = 99.0.0 ] || fail "hm update of $v: $out"
  done
fi
run /srv/v02 >/dev/null || fail "$v02 once more"
out="$(run /srv/new)" || fail "0.3 over 0.2: $out"
says "Your 0.2 projects go on as before" "$out" "no word about the old projects"
out="$(dev 'hm ls')" || fail "hm ls with an old project: $out"
says "Old setup (0.2)" "$out" "the old project is not in the list"
says "HM_BASE_IMAGE=node:24-trixie" "$(dev 'hm config old')" "hm config did not go to the old scripts"
says "go on as before, with the same commands: old" "$(update /srv/new 99.0.0)" "hm update with an old project"
inodes | diff /tmp/inodes - || fail "something changed the copy of the first version"
# Without the new setup nobody needs the copies. With it they stay, for the projects that are still there.
mkdir -p /var/lib/hm-docker; remove; [ -d "$kept/$first/guest" ] && [ -d "$kept/$second/guest" ] || fail "the versions of the projects are gone"
rmdir /var/lib/hm-docker; run /srv/new >/dev/null || fail "install after that"
remove
[ ! -e /var/lib/harness-manager ] || fail "the package left copies behind"
[ ! -e /usr/share/harness-manager ] || fail "the package left files behind: $(find /usr/share/harness-manager | head)"
says "Next: hm setup" "$(run /srv/new)" "a new install after a removal"
[ "$(sha256sum /home/dev/.config/harness-manager/old.env)" = "$sum" ] || fail "the settings of the old project changed"
echo "install test passed on $PRETTY_NAME"
