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

echo "== hm ls"
hm ls | tee "$t/ls"
[ "$(grep -c smoke "$t/ls")" = 1 ] || { echo "a project must be one line"; exit 1; }
grep -qE "^smoke +running \(.*\) +ready +$p\$" "$t/ls" || { echo "wrong state or folder"; exit 1; }
if hm run nosuch claude 2> "$t/err"; then exit 1; fi
grep -qx 'There is no project called nosuch. See yours with: hm ls' "$t/err" || { cat "$t/err"; exit 1; }

echo "== Tab completion"
[ -f /usr/share/bash-completion/completions/hm ] || { echo "the completion file is not installed"; exit 1; }
tab() { bash -c '. /usr/share/bash-completion/completions/hm; COMP_LINE="$1" COMP_POINT=${#1} COMP_WORDS=(hm); _hm; printf "%s " "${COMPREPLY[@]}"' _ "$1"; }
[ "$(tab 'hm run smo')" = 'smoke ' ] || { echo "project: $(tab 'hm run smo')"; hm __complete 'hm run smo'; bash -x "$(readlink -f "$(command -v hm)")" __complete 'hm run smo' 2>&1 | tail -20; exit 1; }
in_c harness claude@tabtest --version >/dev/null
[ "$(tab 'hm run smoke claude@tab')" = 'tabtest ' ] || { echo "account: $(tab 'hm run smoke claude@tab')"; exit 1; }

echo "== versions"
in_c harness claude@one --version
in_c harness claude@two --version
in_c harness qwen --version
in_c harness agy --version
in_c gh --version | sed -n 1p; in_c gt --version; in_c fj version || echo "::warning::built without fj"
grep -qx 'claude@two' <<<"$(hm accounts smoke)"   # in a pipe, grep -q can end before hm does: exit code 141

[ "$(in_c sh -c 'echo $CLAUDE_CONFIG_DIR')" = /home/dev/.accounts/claude/default ]

echo "== acpx"
[ "$(in_c acpx --version)" = "$(sed -n 's/^ARG ACPX_VERSION=//p' "$(dirname "$0")/../Dockerfile")" ]
for d in /etc/claude-code/.claude /home/dev/.agents /home/dev/.accounts/agy/default/.agents; do
  in_c grep -q '^name: hm-agents$' "$d/skills/hm-agents/SKILL.md" || { echo "no skill in $d"; exit 1; }
done

echo "== a new image has all that running projects of an older hm get"
share="$(dirname "$(readlink -f "$(command -v hm)")")"; step=(bash -c "$(cat "$share/bring")" bring)
new="$(tar -c -C "$share" additions acpx-packages $(awk '$2 == "file" {print $4} $2 == "skill" {print "skills/" $3}' "$share/additions") | docker exec -i -u 0 -w / hm-smoke "${step[@]}" unpack)"
docker exec -u 0 -w / hm-smoke "${step[@]}" put "$new"
if in_c cat /opt/hm/additions/busy 2>/dev/null; then echo "the image does not have these as the list additions says"; exit 1; fi
before="$(in_c cat /home/dev/.bashrc)"; docker exec -i -w / hm-smoke "${step[@]}" home < "$share/additions"
[ "$(in_c cat /home/dev/.bashrc)" = "$before" ] || { echo "a line in .bashrc is missing in the image"; exit 1; }
[ -z "$(docker exec -i -w / hm-smoke "${step[@]}" check < "$share/additions")" ] || { echo "a check of the list additions fails in a new image"; exit 1; }

echo "== the download of acpx for those, without network and with it"   # curl and sha512sum differ on Ubuntu 26.04
get() { "$@" timeout 100 env "HOME=$t" XDG_CACHE_HOME= bash -c 'here="$1" version=0 acpx_files=(); . "$here/additions.sh"; fetch_acpx ""' _ "$share" 2>&1; }
rc=0; said="$(get sudo unshare -n -- sudo -u "$USER")" || rc=$?
[ "$rc" = 1 ] || { echo "without network it ended with $rc: $said"; exit 1; }
said="$(get env)" && [ -z "$said" ] && [ -s "$t/.cache/harness-manager/npm/acpx-$(in_c acpx --version).tgz" ] || { echo "with network: $said"; exit 1; }

echo "== ACP"
init='{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":1,"clientCapabilities":{}}}'
for h in claude@one qwen agy; do
  out="$( (echo "$init"; sleep 15) | timeout 40 hm acp smoke "$h" 2>/dev/null || true)"
  grep -q '"protocolVersion":1' <<<"$out" || { echo "$h: no ACP reply: $out"; exit 1; }
  echo "$h ok"
done

echo "== new models for Qwen"
docker cp "$(dirname "$0")/qwen-models-test.py" hm-smoke:/tmp/
in_c env QWEN=harness QWEN_MODELS=/opt/hm/libexec/qwen-models python3 -W ignore /tmp/qwen-models-test.py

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
