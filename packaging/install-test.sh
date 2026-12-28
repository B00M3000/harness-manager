#!/usr/bin/env bash
# Tests install.sh against the local build. Runs as root in a clean container
# with the repo at /repo.
set -euo pipefail
apt-get update -qq && apt-get install -y -qq sudo curl ca-certificates >/dev/null
useradd -m dev && echo "dev ALL=(ALL) NOPASSWD:ALL" > /etc/sudoers.d/dev
cp -r /repo/dist/latest /srv/ok; cp -r /srv/ok /srv/bad; echo x >> /srv/bad/harness-manager.deb
run() { su dev -c "cat /repo/install.sh | HM_DOWNLOAD_URL=file://$1 bash"; }
if run /srv/bad; then echo "FAILED: damaged download accepted"; exit 1; fi
if command -v hm; then echo "FAILED: damaged download installed"; exit 1; fi
run /srv/ok
docker compose version
id -nG dev | grep -qw docker
# hm must work from a session that started before the group was added.
apt-get install -y -qq util-linux >/dev/null
cat > /usr/local/bin/docker <<'S'
#!/bin/sh
echo "groups: $(id -nG) primary: $(id -gn) args: $*"
S
chmod +x /usr/local/bin/docker
setpriv --reuid=dev --regid=dev --clear-groups env HOME=/home/dev hm down "it's a test" | tee /tmp/out
grep -q 'groups: .*docker.* primary: dev args: .*it.s a test' /tmp/out || { echo "FAILED: docker group not picked up"; exit 1; }
rm /usr/local/bin/docker
run /srv/ok            # running it again must be harmless
echo "install test passed on $(. /etc/os-release; echo "$PRETTY_NAME")"
