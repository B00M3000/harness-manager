#!/usr/bin/env bash
# TEMPORARY. Real Docker, hm's own compose files, but tiny images, so that a start takes a second.
set -uo pipefail
part="$1"
fail() { echo "FAILED: $*"; exit 1; }
v="$(cat VERSION)"; b="$(mktemp -d)"
printf 'FROM alpine:3\nLABEL harness-manager.version=%s\nRUN apk add -q bash\nCMD ["sleep","infinity"]\n' "$v" > "$b/Dockerfile"
docker build -q -t harness-manager:latest "$b"
printf 'FROM alpine:3\nRUN printf "#!/bin/sh\\nexit 0\\n" > /usr/bin/docker && chmod +x /usr/bin/docker\nCMD ["sleep","infinity"]\n' > "$b/Dockerfile"
docker build -q -t docker:29-dind-rootless "$b"
sudo cp packaging/apparmor-profile /etc/apparmor.d/harness-manager; sudo apparmor_parser -r /etc/apparmor.d/harness-manager
mkdir -p ~/.docker/cli-plugins /tmp/compose ~/ws/with ~/ws/without ~/.config/harness-manager
for p in with without; do printf 'PROJECT_DIR=%s\nHM_BASE_IMAGE=node:24-trixie\nHM_PACKAGES=\nHM_MEM=none\nDOCKER_MEM=none\nHM_DOCKER=%s\nHM_PORTS=\n' "$HOME/ws/$p" "$([ $p = with ] && echo 1 || echo 0)" > ~/.config/harness-manager/$p.env; done
get() { [ -s "/tmp/compose/$1" ] || curl -fsSL --retry 5 -o "/tmp/compose/$1" "https://github.com/docker/compose/releases/download/v$1/docker-compose-linux-x86_64"; }
use() { get "$1"; install -m 755 "/tmp/compose/$1" ~/.docker/cli-plugins/docker-compose; }
hash_of() { docker "$1" inspect -f "{{with .Config}}{{index .Labels \"com.docker.compose.config-hash\"}}{{end}}" "$2" 2>/dev/null; }
lab() { docker "$1" inspect -f '{{index .Labels "com.docker.compose.config-hash"}}' "$2" 2>/dev/null | cut -c1-10; }
ids() { docker inspect -f '{{.Name}} {{.Id}} {{.State.StartedAt}}' $(docker ps -aq --filter "label=com.docker.compose.project=hm-$1") | sort; }
answer() { script -qec "$2" /dev/null <<<"$1"; }
all=(2.24.6 2.24.7 2.25.0 2.26.1 2.27.3 2.28.1 2.29.1 2.29.7 2.30.3 2.31.0 2.32.4 2.33.1 2.34.0 2.35.1 2.36.2 2.37.3 2.38.2 2.39.4 2.40.0 2.40.3 5.0.0 5.0.2 5.1.4 5.2.0 5.3.1 5.4.0 5.5.1 5.6.1 5.7.2 5.8.0 5.8.1)
case "$part" in
network)   # a network that another Compose made, with another hash: does hm up end what runs, without a question?
  bad=0; for c in 2.29.7 2.34.0 2.38.2 2.40.3 5.0.0 5.8.1; do
    use "$c"
    docker network create --label com.docker.compose.project=hm-without --label com.docker.compose.network=default --label com.docker.compose.config-hash=other hm-without_default >/dev/null
    docker compose --version >/dev/null; id="$(docker create --name tmp alpine:3)"; docker rm tmp >/dev/null
    # the first start would repair the network at once, so the label is made wrong by using a network from before
    PROJECT_NAME=without PROJECT_DIR=$HOME/ws/without HM_MEM_LIMIT=0 HM_IMAGE=harness-manager:latest docker compose -f compose.yaml create --no-build >/tmp/o 2>&1 || cat /tmp/o
    n1="$(docker network inspect -f '{{index .Labels "com.docker.compose.config-hash"}}' hm-without_default)"
    ./hm up without >/tmp/o 2>&1; docker rm -f hm-without >/dev/null 2>&1; docker network rm hm-without_default >/dev/null
    # now by hand: the container is made on the wrong network under Compose's labels
    ./hm up without >/tmp/o 2>&1 || cat /tmp/o
    docker network disconnect hm-without_default hm-without; docker network rm hm-without_default >/dev/null
    docker network create --label com.docker.compose.project=hm-without --label com.docker.compose.network=default --label com.docker.compose.config-hash=other hm-without_default >/dev/null
    docker network connect --alias agent --alias hm-without hm-without_default hm-without
    before="$(ids without)"; said="$(answer n './hm up without')"; after="$(ids without)"
    [ "$before" = "$after" ] && r=stays || r="ENDS IT, without a question" bad=1
    echo "NETWORK $c (compose left the label: $n1): hm up $r; hm said: $(tr -d '\r' <<<"$said" | tr '\n' '/')"
    docker compose -p hm-without down -v >/dev/null 2>&1; docker network rm hm-without_default >/dev/null 2>&1
  done ;;
half)   # only the private Docker differs, and the agent has lost its network
  bad=0; for c in 2.24.6 2.29.7 2.40.3 5.0.0 5.8.1; do
    use "$c"
    for how in running stopped; do
      ./hm up with >/tmp/o 2>&1 || cat /tmp/o
      docker network disconnect hm-with_default hm-with
      [ $how = running ] || docker stop -t 1 hm-with-docker >/dev/null
      sed -i 's/^DOCKER_MEM=.*/DOCKER_MEM=1g/' ~/.config/harness-manager/with.env
      before="$(ids with | grep 'hm-with ')"; said="$(answer y './hm up with')"; after="$(ids with | grep 'hm-with ')"
      [ "$before" = "$after" ] && r=stays || r="ENDS THE AGENT" bad=1
      echo "HALF $c, private Docker $how: hm up $r; hm said: $(tr -d '\r' <<<"$said" | tr '\n' '/')"
      sed -i 's/^DOCKER_MEM=.*/DOCKER_MEM=none/' ~/.config/harness-manager/with.env
      docker compose -p hm-with down -v >/dev/null 2>&1
    done
    # the agent is stopped, its private Docker runs and lost its network
    ./hm up with >/tmp/o 2>&1; docker stop -t 1 hm-with >/dev/null; docker network disconnect hm-with_default hm-with-docker
    before="$(ids with | grep 'hm-with-docker ')"; said="$(answer n './hm up with')"; after="$(ids with | grep 'hm-with-docker ')"
    [ "$before" = "$after" ] && r=stays || r="restarts the private Docker"
    echo "HALF $c, agent stopped: hm up $r; hm said: $(tr -d '\r' <<<"$said" | tr '\n' '/')"
    docker compose -p hm-with down -v >/dev/null 2>&1
  done ;;

each)   # does hm say beforehand exactly what Compose alone would make again?
  vs=(2.24.6 2.29.7 2.40.3 5.0.0 5.8.1); bad=0
  real="$(command -v docker)"; w="$(mktemp -d)"
  printf '#!/bin/bash\nif [[ "$*" = "compose "*" config --hash "* ]]; then a=("${@:1:$#-3}"); { export -p; declare -p a; } > /tmp/last; fi\nexec %s "$@"\n' "$real" > "$w/docker"; chmod +x "$w/docker"; PATH="$w:$PATH"
  replay() { (. /tmp/last; "$real" "${a[@]}" --progress quiet up -d --no-build --remove-orphans); }
  for made in "${vs[@]}"; do for now in "${vs[@]}"; do for p in with without; do
    use "$made"; ./hm down $p >/dev/null 2>&1; ./hm up $p >/tmp/o 2>&1 || cat /tmp/o
    use "$now"; before="$(ids $p)"; said="$(answer n "./hm up $p")" || { echo "$said"; bad=1; }
    [ "$(ids $p)" = "$before" ] || { echo "hm up touched $p after a no"; bad=1; }
    says='' does=''
    [[ "$said" != *"Restart $p now?"* ]] || says=agent
    [[ "$said" != *"Restart the private Docker of"* && "$said" != *"agents and containers"* ]] || says+=docker
    replay; after="$(ids $p)"
    [ "$(grep "hm-$p " <<<"$before")" = "$(grep "hm-$p " <<<"$after")" ] || does=agent
    [ "$(grep "hm-$p-docker " <<<"$before")" = "$(grep "hm-$p-docker " <<<"$after")" ] || does+=docker
    [ "$says" = "$does" ] && r=same || { r=DIFFERENT; bad=1; }
    echo "EACH $r: $p, made with $made, started with $now: hm says '${says:-nothing}', Compose makes again '${does:-nothing}'"
  done; done; done; [ $bad = 0 ] || fail "differences" ;;
ask)
  c="$2"; [ "$c" = own ] || use "$c"; docker compose version; conf=~/.config/harness-manager/with.env
  set_to() { sed -i "s/^$1=.*/$1=$2/" "$conf"; }
  one() { local o; o="$(docker inspect -f '{{.Id}} {{.State.StartedAt}} {{.State.Running}}' "$1" 2>/dev/null)" || o=none; echo "$o"; }
  check() { [ "$2" = "$3" ] && echo "ASK ok: $1" || { echo "ASK WRONG: $1"; echo "$said"; bad=1; }; }
  says() { [[ "$said" = *"$2"* ]] && echo "ASK ok: $1" || { echo "ASK WRONG: $1: $said"; bad=1; }; }
  silent() { [[ "$said" != *"[y/N]"* && "$said" != *"goes on as"* ]] && echo "ASK ok: $1" || { echo "ASK WRONG: $1: $said"; bad=1; }; }
  bad=0; said="$(./hm up with 2>&1)"; a="$(one hm-with)" d="$(one hm-with-docker)"; [ "${a##* }${d##* }" = truetrue ] || fail "first start: $said"
  said="$(answer n "./hm up with")"; silent "nothing changed: no question"; check "nothing changed" "$(one hm-with) $(one hm-with-docker)" "$a $d"
  set_to HM_MEM 1g
  for how in ctrl-c ctrl-d hangup; do
    said="$(python3 -I .github/once/press.py $how ./hm up with 2>&1)"; says "$how at the question: it was asked" "Restart with now?"
    check "$how at the question" "$(one hm-with) $(one hm-with-docker)" "$a $d"
  done
  said="$(answer n "./hm up with")"; says "a no" "with goes on as it is."; check "a no" "$(one hm-with) $(one hm-with-docker)" "$a $d"
  docker network disconnect hm-with_default hm-with-docker
  said="$(answer y "./hm up with")"; [ "$(one hm-with)" != "$a" ] && echo "ASK ok: a yes" || check "a yes" a b
  [ "$(one hm-with-docker)" = "$d" ] && echo "ASK note: its private Docker, without a network, stays as it is" || echo "ASK note: its private Docker, without a network, is restarted too"
  [ "$(docker inspect -f '{{.HostConfig.Memory}}' hm-with)" = 1073741824 ] || { echo "ASK WRONG: no new memory"; bad=1; }
  docker network connect --alias docker hm-with_default hm-with-docker 2>/dev/null; a="$(one hm-with)" d="$(one hm-with-docker)"
  for wrong in "HM_PORTS 3000x" "HM_MEM abc"; do
    before="$(cat $conf)"; set_to $wrong; said="$(answer y "./hm up with")"; says "$wrong" "Docker does not accept the settings of with; see above. Nothing was changed."; check "$wrong" "$(one hm-with) $(one hm-with-docker)" "$a $d"; echo "$said"; echo "$before" > $conf
  done
  docker stop -t 1 hm-with-docker >/dev/null; said="$(answer n "./hm up with")"; silent "its private Docker is stopped: no question"; check "its private Docker is stopped: the agent goes on" "$(one hm-with)" "$a"; d="$(one hm-with-docker)"; check "its private Docker is started" "${d##* }" true
  docker rm -f hm-with-docker >/dev/null; said="$(answer n "./hm up with")"; silent "its private Docker is gone: no question"; check "its private Docker is gone: the agent goes on" "$(one hm-with)" "$a"; d="$(one hm-with-docker)"; check "its private Docker is there again" "${d##* }" true
  docker rm -f hm-with >/dev/null; said="$(answer n "./hm up with")"; silent "its container is gone: no question"; check "its container is gone: the private Docker goes on" "$(one hm-with-docker)" "$d"; a="$(one hm-with)"; check "its container is there again" "${a##* }" true
  docker stop -t 1 hm-with hm-with-docker >/dev/null; said="$(answer n "./hm up with")"; silent "all is stopped"; check "all is started, and nothing is made again" "$(one hm-with | cut -d' ' -f1,3) $(one hm-with-docker | cut -d' ' -f1,3)" "${a%% *} true ${d%% *} true"
  a="$(one hm-with)" d="$(one hm-with-docker)"
  set_to HM_MEM 2g; docker stop -t 1 hm-with-docker >/dev/null; said="$(answer n "./hm up with")"; says "other settings and a stopped private Docker: it asks" "Restart with now?"; check "other settings and a stopped private Docker, no" "$(one hm-with)" "$a"
  said="$(answer y "./hm up with")"; [ "$(one hm-with)" != "$a" ] && [ "$(one hm-with-docker | cut -d' ' -f3)" = true ] && echo "ASK ok: then yes, both run" || { echo "ASK WRONG: then yes: $said"; bad=1; }
  a="$(one hm-with)" d="$(one hm-with-docker)"
  docker stop -t 1 hm-with >/dev/null; set_to DOCKER_MEM 2g; said="$(answer n "./hm enter with")"; says "hm enter, only the private Docker runs and differs" "with was not started."; check "hm enter and a no" "$(one hm-with-docker)" "$d"
  said="$(answer y "./hm enter with -- true")"; [ "$(one hm-with | cut -d' ' -f3)" = true ] && [ "$(one hm-with-docker)" != "$d" ] && echo "ASK ok: hm enter and a yes" || { echo "ASK WRONG: hm enter and a yes: $said"; bad=1; }
  a="$(one hm-with)" d="$(one hm-with-docker)"; set_to HM_DOCKER 0; said="$(answer n "./hm up with")"; says "without private Docker" "agents and containers running in it end"; check "without private Docker, no" "$(one hm-with) $(one hm-with-docker)" "$a $d"
  said="$(answer y "./hm up with")"; check "without private Docker, yes" "$(one hm-with-docker)" none; a="$(one hm-with)"; check "and the project runs" "${a##* }" true
  said="$(answer n "./hm up with")"; silent "then nothing more"; check "then nothing more" "$(one hm-with)" "$a"
  # a second container that a cut-off start left behind
  set_to HM_DOCKER 1; said="$(./hm up with 2>&1)"; says "without a terminal it says so" "hm cannot ask you here"; a="$(one hm-with)" d="$(one hm-with-docker)"
  docker create --name 123_hm-with $(docker inspect -f '{{range $k, $v := .Config.Labels}}--label {{$k}}={{$v}} {{end}}' hm-with | tr ' ' '\n' | grep -vE 'config-hash|^--label$|depends_on' | grep com.docker.compose | sed 's/^/--label /' | tr '\n' ' ') --label com.docker.compose.config-hash=old harness-manager:latest >/dev/null
  said="$(answer n "./hm up with")"; echo "leftover: $said"; check "a stopped container that a cut-off start left behind" "$(one hm-with) $(one hm-with-docker)" "$a $d"; docker ps -a --format '{{.Names}} {{.Status}}'
  [ $bad = 0 ] || fail "see above" ;;
esac
[ "${bad:-0}" = 0 ] || fail "$part"
echo "probe $part done"
