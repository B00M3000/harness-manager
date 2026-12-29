#!/usr/bin/env bash
# Builds the real image with the installed hm. In it, every tool gives work to every other through acpx,
# and the conversations go on after a restart. The model is made up, so it needs no login.
# It writes made-up accounts into hm-accounts: use a throwaway machine.
set -euo pipefail
cd "$(dirname "$0")"
t="$(mktemp -d)"; chmod 755 "$t"; p="$t/agents"; mkdir -p "$p"
trap 'rc=$?; hm down agents || true; exit $rc' EXIT
inside() { docker exec -w "$p" hm-agents "$@"; }
copy() { docker cp -q acpx-model.py hm-agents:/tmp/; docker cp -q acpx-directions.sh hm-agents:/tmp/; }

hm build
hm up "$p" --no-docker; copy
echo "== every direction"
inside /tmp/acpx-directions.sh nine
echo "== Tab completion"
[ "$(inside bash -ic 'COMP_WORDS=(acpx claude-w) COMP_CWORD=1; _acpx acpx claude-w; echo "${COMPREPLY[*]}"' 2>/dev/null)" = claude-work ]
echo "== a restart, with workers alive"
inside /tmp/acpx-directions.sh busy
docker restart hm-agents >/dev/null
inside /tmp/acpx-directions.sh again restarted
echo "== a new container, with workers alive"
inside /tmp/acpx-directions.sh busy
hm down agents; hm up "$p" --no-docker; copy
inside /tmp/acpx-directions.sh again recreated
echo "acpx image test passed"
./hm-msg-image-test.sh
