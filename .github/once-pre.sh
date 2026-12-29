#!/usr/bin/env bash
# TEMPORARY. With the pre-release v0.3.0 on GitHub, install.sh and hm update must give the newest 0.2.x.
#   once-pre.sh make    in the checkout: the releases 0.2.2 to 0.2.7 and the pre-release 0.3.0, in www/
#   once-pre.sh test    in a clean container, with the checkout in /repo
set -euo pipefail
fail() { echo "FAILED: $*"; [ ! -s /tmp/out ] || sed 's/^/  | /' /tmp/out; exit 1; }
if [ "$1" = make ]; then
  mkdir -p www/releases www/raw/main; here="$PWD"
  for v in 0.2.2 0.2.3 0.2.4; do   # as published
    d="www/releases/v$v"; mkdir -p "$d" "www/raw/v$v"
    for f in harness-manager.deb SHA256SUMS; do curl -fsSL --retry 5 -o "$d/$f" "https://github.com/B00M3000/harness-manager/releases/download/v$v/$f"; done
    for f in install.sh CHANGELOG.md; do git show "v$v:$f" > "www/raw/v$v/$f"; done
  done
  make() {   # VERSION COMMIT NOTE
    local w; w="$(mktemp -d)"; git archive "$2" | tar -x -C "$w"; cd "$w"; echo "$1" > VERSION
    if ! grep -q "^## $1 " CHANGELOG.md; then sed -i "s/^## Unreleased\$/## Unreleased\n\n## $1 - 2030-01-01\n\n- $3/" CHANGELOG.md; fi
    packaging/build-deb.sh >/dev/null; mkdir -p "$here/www/releases/v$1" "$here/www/raw/v$1"
    cp dist/latest/* "$here/www/releases/v$1/"; cp install.sh CHANGELOG.md "$here/www/raw/v$1/"; cd "$here"; rm -rf "$w"
  }
  make 0.2.5 "$READY_025" "note of 0.2.5"; make 0.2.6 HEAD "note of 0.2.6"; make 0.2.7 HEAD "note of 0.2.7"; make 0.3.0 HEAD "note of the trial"
  touch www/releases/v0.3.0/pre; cp install.sh www/raw/main/; ls -l www/releases/*
  exit
fi

. /etc/os-release; echo "== $PRETTY_NAME"
if [ "$ID" = fedora ]; then dnf -y -q install sudo util-linux openssl python3 >/dev/null; starts="0.2.6"
else apt-get update -qq; apt-get install -y -qq sudo curl ca-certificates openssl python3 >/dev/null; starts="0.2.2 0.2.3 0.2.4 0.2.5 0.2.6"; fi
useradd -m -s /bin/bash dev; echo "dev ALL=(ALL) NOPASSWD:ALL" > /etc/sudoers.d/dev
cp -r /repo/www /srv/www; chmod -R a+rX /srv/www; mkdir /tmp/tls; cd /tmp/tls
openssl req -x509 -newkey rsa:2048 -nodes -days 2 -keyout key -out cert -subj /CN=github.com -addext 'subjectAltName=DNS:github.com,DNS:raw.githubusercontent.com' 2>/dev/null
chmod a+r cert; echo "127.0.0.1 github.com raw.githubusercontent.com" >> /etc/hosts
python3 -I /repo/.github/once-github.py /srv/www cert key & server=$!; trap 'kill $server' EXIT
export CURL_CA_BUNDLE=/tmp/tls/cert HM_SKIP_SETUP=1
raw=https://raw.githubusercontent.com/B00M3000/harness-manager
for _ in {1..50}; do ! curl -fsS -o /dev/null "$raw/main/install.sh" 2>/dev/null || break; sleep 0.2; done
as() { su dev -c "$1" </dev/null > /tmp/out 2>&1; }
installer() { as "set -o pipefail; curl -fsSL $raw/$1/install.sh | ${2:-} bash" || fail "install.sh of $1 with '${2:-}'"; }   # REF [SETTING]
is() { [ "$(hm version)" = "$1" ] || fail "$2: hm is $(hm version), not $1"; }
says() { grep -qF -- "$1" /tmp/out || fail "did not say: $1"; }
never() { ! grep -qE -- "$1" /tmp/out || fail "said: $1"; }

[ "$(curl -fsSL -o /dev/null -w '%{url_effective}' https://github.com/B00M3000/harness-manager/releases/latest)" = https://github.com/B00M3000/harness-manager/releases/tag/v0.2.7 ] || fail "the stand-in"
installer main; is 0.2.7 "the normal install command"; echo "ok: install.sh gives 0.2.7"
if [ "$ID" = fedora ]; then
  if as "curl -fsSL $raw/main/install.sh | HM_INSTALL_VERSION=0.2.5 bash"; then fail "0.2.5 has no .rpm"; fi; says "Is there a release with harness-manager.rpm"; is 0.2.7 "after that"
fi
for old in $starts; do
  installer main "HM_INSTALL_VERSION=$old"; is "$old" "HM_INSTALL_VERSION"
  as "hm update --check" || fail "update --check in $old"; says "hm 0.2.7 is available. You have $old."; says "note of 0.2.7"; never '0\.3\.0|the trial'; is "$old" "--check only looks"
  as "hm update --yes" || fail "update from $old"; is 0.2.7 "hm update from $old"; never '0\.3\.0|the trial'
  as "hm update --yes" || fail "update again"; says "hm 0.2.7 is the newest version."; is 0.2.7 "a second update"
  echo "ok: hm update in $old gives 0.2.7"
done
for ref in $(for v in $starts; do echo "v$v"; done) v0.2.7; do   # the last one is also what the release job does
  [ "$ID" != fedora ] || [ "$ref" != v0.2.5 ] || continue
  installer "$ref"; is 0.2.7 "install.sh of $ref"
done; echo "ok: the install.sh of every version gives 0.2.7"
# Only who asks for its number gets the trial, and the normal command goes back.
for n in 0.3.0 v0.3.0; do
  installer main "HM_INSTALL_VERSION=$n"; is 0.3.0 "HM_INSTALL_VERSION=$n"
  as "hm update --yes" || fail "update in the trial"; says "is the newest version"; is 0.3.0 "hm update in the trial"
  installer main; is 0.2.7 "back from the trial"
done; echo "ok: HM_INSTALL_VERSION=0.3.0 gives the trial, hm update leaves it, install.sh goes back"
# The test can fail: as a normal release, 0.3.0 is offered.
rm /srv/www/releases/v0.3.0/pre; as "hm update --check" || fail "--check"; says "hm 0.3.0 is available"; says "note of the trial"
echo "pre-release test passed on $PRETTY_NAME"
