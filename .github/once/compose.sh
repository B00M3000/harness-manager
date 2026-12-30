#!/usr/bin/env bash
# TEMPORARY: does hm say before "docker compose up" exactly what Compose then makes again? With several versions of Compose:
# made with one, started with another. Without --no-recreate, so that Compose decides alone.
set -euo pipefail
fail() { echo "FAILED: $*"; exit 1; }
versions=(2.24.6 2.29.1 2.29.7 2.40.3 5.0.0 5.8.1)
real="$(command -v docker)" bin="$(mktemp -d)" bad=0
cat > "$bin/docker" <<X
#!/bin/bash
if [[ "\$*" = "compose "*" config --hash "* ]]; then a=("\${@:1:\$#-3}"); { export -p; declare -p a; } > /tmp/last; fi
exec $real "\$@"
X
chmod +x "$bin/docker"; export PATH="$bin:$PATH"; mkdir -p ~/.docker/cli-plugins /tmp/compose
for v in "${versions[@]}"; do
  curl -fsSL --retry 5 -o "/tmp/compose/docker-compose-linux-x86_64" "https://github.com/docker/compose/releases/download/v$v/docker-compose-linux-x86_64"
  (cd /tmp/compose && curl -fsSL --retry 5 "https://github.com/docker/compose/releases/download/v$v/docker-compose-linux-x86_64.sha256" | sha256sum -c -)
  mv /tmp/compose/docker-compose-linux-x86_64 "/tmp/compose/$v"
done
use() { install -m 755 "/tmp/compose/$1" ~/.docker/cli-plugins/docker-compose; docker compose version --short; }
ids() { docker inspect -f '{{.Name}} {{.Id}} {{.State.StartedAt}}' $(docker ps -aq --filter "label=com.docker.compose.project=hm-$1") | sort; }
replay() { (. /tmp/last; "$real" "${a[@]}" --progress quiet up -d --no-build --remove-orphans); }
both() {   # PROJECT WHAT: what hm says, and what Compose does
  local p="$1" said before after says='' does=''
  before="$(ids "$p")"; said="$(script -qec "hm up $p" /dev/null <<<n)" || fail "$2: $said"
  [ "$(ids "$p")" = "$before" ] || fail "$2: hm up touched $p after a no"
  [[ "$said" != *"Restart $p now?"* ]] || says=agent
  if [[ "$said" = *"Restart the private Docker of"* || "$said" = *"agents and containers"* ]]; then says+=docker; fi
  replay; after="$(ids "$p")"
  [ "$(grep "hm-$p " <<<"$before")" = "$(grep "hm-$p " <<<"$after")" ] || does=agent
  [ "$(grep "hm-$p-docker " <<<"$before")" = "$(grep "hm-$p-docker " <<<"$after")" ] || does+=docker
  echo "RESULT $2, $p: hm says '${says:-nothing}', Compose makes again '${does:-nothing}'"
  [ "$says" = "$does" ] || bad=1
}
mkdir -p ~/ws/with ~/ws/without
hm build
use "${versions[0]}" >/dev/null; hm init ~/ws/with --yes; hm init ~/ws/without --yes --no-docker
for made in "${versions[@]}"; do
  use "$made" >/dev/null; hm down with; hm down without
  for now in "${versions[@]}"; do
    use "$made" >/dev/null; hm up with >/dev/null 2>&1; hm up without >/dev/null 2>&1
    use "$now" >/dev/null; for p in with without; do both "$p" "made with $made, started with $now"; done
  done
done
for now in "${versions[@]}"; do   # reasons that are not in the hash
  docker network connect hm-without_default hm-without 2>/dev/null || true
  use "$now" >/dev/null; hm up without >/dev/null 2>&1; before="$(ids without)"
  docker update --memory 5g --memory-swap 5g --pids-limit 9999 hm-without >/dev/null; both without "$now, after docker update"
  docker network disconnect hm-without_default hm-without; before="$(ids without)"
  hm up without >/dev/null 2>&1; [ "$(ids without)" = "$before" ] || { echo "hm up made it again"; bad=1; }
  replay; [ "$(ids without)" = "$before" ] && echo "RESULT $now, network disconnected: Compose alone changes nothing" || echo "RESULT $now, network disconnected: Compose alone makes it again"
done
[ "$bad" = 0 ] && echo "compose test passed"
