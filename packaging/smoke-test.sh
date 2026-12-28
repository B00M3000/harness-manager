#!/usr/bin/env bash
# Builds the real image with the installed hm and checks the main features.
# Does not log in to any account.
set -euo pipefail
t="$(mktemp -d)"; chmod 755 "$t"; p="$t/smoke"; mkdir -p "$p"
finish() { rc=$?; [ $rc = 0 ] || docker logs hm-smoke-docker 2>&1 | tail -40; hm down smoke || true; exit $rc; }
trap finish EXIT
in_c() { docker exec hm-smoke "$@"; }

hm build
hm up "$p"

echo "== versions"
in_c harness claude@one --version
in_c harness claude@two --version
in_c harness qwen --version
in_c harness agy --version
in_c gh --version | sed -n 1p; in_c gt --version; in_c fj version || echo "::warning::built without fj"
hm accounts smoke | grep -qx 'claude@two'

[ "$(in_c sh -c 'echo $CLAUDE_CONFIG_DIR')" = /home/dev/.accounts/claude/default ]

echo "== ACP"
init='{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":1,"clientCapabilities":{}}}'
for h in claude@one qwen agy; do
  out="$( (echo "$init"; sleep 15) | timeout 40 hm acp smoke "$h" 2>/dev/null || true)"
  grep -q '"protocolVersion":1' <<<"$out" || { echo "$h: no ACP reply: $out"; exit 1; }
  echo "$h ok"
done

echo "== Docker inside"
printf 'FROM busybox\nRUN echo built > /ok\nCMD ["cat","/ok"]\n' > "$p/Dockerfile"
in_c docker build -q -t t .
[ "$(in_c docker run --rm t)" = built ]
[ "$(in_c docker run --rm -v "$p:$p" busybox head -1 "$p/Dockerfile")" = "FROM busybox" ]

echo "== memory"
mem() { docker inspect -f '{{.HostConfig.Memory}} {{.HostConfig.MemorySwap}}' hm-smoke hm-smoke-docker | sort -u; }
[ "$(mem)" = "0 0" ] || { echo "capped by default: $(mem)"; exit 1; }
HM_MEM=2g DOCKER_MEM=2g hm up "$p"
[ "$(mem)" = "2147483648 2147483648" ] || { echo "2g cap not applied: $(mem)"; exit 1; }
echo "all passed"
