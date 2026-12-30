#!/usr/bin/env bash
# Sourced by it.sh for "it.sh move [current] [newest|0.2.X]", after side-by-side.sh. A real project of hm 0.2 moves to the
# new setup and back, with "hm update app" and "hm update --undo app", cut off on the way too. Meanwhile
# another one, called old, keeps working, and everything of it is watched as in the section "side".
APP="$HOME/ws/app" DATA="$HOME/.local/share/harness-manager"
in_app() { docker exec hm-app "$@"; }                    # the old one, whoever hm thinks it is
row() { local i; for i in $(seq 60); do in_app docker exec db psql -U postgres -Atc 'select * from t' 2>/dev/null && return; sleep 1; done; return 1; }
state() { docker inspect -f '{{.Id}} {{.State.Running}}' hm-app hm-app-docker | cut -c1-12,65- | xargs; }
ids() { docker inspect -f '{{.Id}}' hm-app hm-app-docker | xargs; }
running() { docker inspect -f '{{.State.Running}}' hm-app hm-app-docker | xargs; }
sql() { local db="$1"; shift; hm run app -- docker exec "$db" "$@"; }   # in whichever app there is
new_state() { hd ps -a --filter 'name=^hm-app$' --format '{{.State}}' | grep -x running || echo stopped; }
app_volumes() { docker volume ls -q | grep '^hm-app_' | sort | xargs; }
marks='hm-app|-d 127\.0\.0\.1/32 .*--dport 3131 '   # what belongs to app in the lists of side-by-side.sh
unnamed() { docker inspect -f '{{range .Mounts}}{{if eq .Type "volume"}}{{.Name}} {{.Destination}}{{"\n"}}{{end}}{{end}}' hm-app-docker | grep -vE '^(hm-app_|$)'; }
remember_net() {   # its rules come and go with it, and hm down of 0.2 gives it another network and unnamed volume
  local id net place
  while read -r id place; do
    marks="$marks|$id"; same "the unnamed volume of its private Docker is empty: $place" "" docker exec hm-app-docker ls -A "$place"
  done < <(unnamed)
  id="$(docker network inspect -f '{{slice .Id 0 12}}' hm-app_default)"; net="$(docker network inspect -f '{{(index .IPAM.Config 0).Subnet}}' hm-app_default)"
  marks="$marks|br-$id|[^0-9]$(sed -E 's/\.0\.0\/16$/./; s/\.0\/[0-9]+$/./; s/\./\\./g' <<<"$net")"
}
others_untouched() {
  check "$1: all but app is exactly as before" diff <(grep -vE "$marks" "$t/machine") <(machine | grep -vE "$marks")
  check "$1: so are the firewall rules" diff <(grep -vE "$marks" "$t/rules") <(rules other | grep -vE "$marks")
  same "$1: the volumes of app are all there" "$volumes" app_volumes
  asked=$((asked + 1)); check "$1: the editor is still connected to the other project" still_connected
}

client() { echo "$1 -h 127.0.0.1 -uroot -px"; }
db_ready() {   # RUNNER NAME: the first start runs the server twice, and only the second one listens on a port
  check "$2 is ready" retry 120 "$1" docker exec "$2" sh -c "$(client "$2") -e 'select 1'"
  local out; out="$("$1" docker exec "$2" sh -c "$(client "$2") -e 'select 1' 2>&1")" || { echo "$out"; "$1" docker ps -a; "$1" docker logs --tail 30 "$2"; } 2>&1 | sed 's/^/    /'
}
in_new() { hm run app -- "$@"; }
as_mariadb='s/DB/mariadb/; s/MYSQL_ROOT/MARIADB_ROOT/; s/mysqldump/mariadb-dump/; s/ mysql / mariadb /; s/app-mysql/app-mariadb/'
export_all() {   # with the commands of the guide
  check "export Postgres" bash -c "$(declare -f guide); repo='$repo'; guide pg_dumpall s/DB/db/ | grep 'cluster dump complete'"
  check "export a volume" guide /from:ro s/VOLUME/files/g
  [ -n "$more_databases" ] || return
  check "export MySQL" bash -c "$(declare -f guide); repo='$repo'; guide mysqldump s/DB/mysql/ | grep 'Dump completed'"
  check "export MariaDB" bash -c "$(declare -f guide); repo='$repo'; guide mysqldump '$as_mariadb' | grep 'Dump completed'"
}
import_all() {
  local n
  for n in 1 2 3; do hm run app -- docker run -d --name db -v pgdata:/var/lib/postgresql/data -e POSTGRES_PASSWORD=x postgres:17-alpine && break; done >/dev/null
  retry 90 sql db psql -h 127.0.0.1 -U postgres -c 'select 1'
  check "import Postgres" guide '-d postgres' s/DB/db/
  same "its row is there" before sql db psql -U postgres -Atc 'select * from t'
  hm run app -- docker run --rm -v files:/f busybox touch /f/made-at-the-first-start
  check "import a volume" guide :/to s/VOLUME/files/g
  same "it has exactly what the old one had" file hm run app -- docker run --rm -v files:/f busybox ls /f
  [ -n "$more_databases" ] || return
  for n in mysql:8 mariadb:11; do
    hm run app -- docker run -d --name "${n%:*}" -e MYSQL_ROOT_PASSWORD=x -e MARIADB_ROOT_PASSWORD=x "$n" >/dev/null
    db_ready in_new "${n%:*}"
  done
  check "import MySQL" guide "mysql -h 127.0.0.1 -uroot'" s/DB/mysql/
  check "import MariaDB" guide "mysql -h 127.0.0.1 -uroot'" "$as_mariadb"
  for n in mysql mariadb; do same "the row in $n" before sql $n sh -c "$(client $n) -N -e 'select * from d.t' 2>/dev/null"; done
}

old_app() {   # with something of everything that a move is about
  local slug n i; slug="$(sed 's/[^A-Za-z0-9]/-/g' <<<"$APP")"
  mkdir -p "$APP"; chmod 777 "$APP"; cp "$repo/packaging/side-by-side.py" "$APP/w.py"; echo code > "$APP/code.txt"
  check "the project that moves" hm init "$APP" --yes --name app --packages file --memory 2g --ports "3131 0.0.0.0:8125:8125" --git-name App --git-email app@example.com
  retry 60 in_app docker version
  own_logins; workers
  in_app sh -c 'git config --global credential.https://git.example.com.helper "store --file=/home/dev/.config/git/credentials"
    git config --global credential.https://github.com.helper "!/opt/hm/bin/gh auth git-credential"
    printf "protocol=https\nhost=git.example.com\nusername=me\npassword=made-up\n\n" | git credential approve'
  talk="claude/default/projects/$slug/1.jsonl"; its_accounts
  for n in 1 2 3; do in_app docker run -d --name db --restart unless-stopped -v pgdata:/var/lib/postgresql/data -e POSTGRES_PASSWORD=x postgres:17-alpine && break; done >/dev/null
  retry 90 in_app docker exec db psql -h 127.0.0.1 -U postgres -c 'create table t (x text)'
  check "a database in its private Docker" in_app docker exec db psql -U postgres -c "insert into t values ('before')"
  in_app docker run --rm -v files:/f busybox sh -c 'echo kept > /f/file'
  if [ -n "$more_databases" ]; then
    for n in mysql:8 mariadb:11; do
      for i in 1 2 3; do in_app docker run -d --name "${n%:*}" -e MYSQL_ROOT_PASSWORD=x -e MARIADB_ROOT_PASSWORD=x "$n" && break; done >/dev/null
      check "a database in ${n%:*}" retry 120 in_app docker exec "${n%:*}" sh -c "$(client "${n%:*}") -e 'create database d; create table d.t (x text); insert into d.t values (\"before\")'"
    done
  fi
  check "a file of another user in its folder" in_app docker run --rm -v "$APP:/w" busybox sh -c 'mkdir /w/pgdata && chown 70 /w/pgdata'
  # The other old project writes to the shared accounts all the time.
  docker exec -d hm-old sh -c 'while :; do echo "{\"line\": 1}" >> ~/.accounts/claude/default/projects/x/growing.jsonl; sleep 0.01; done'
}
its_accounts() {   # sign-ins, settings and conversations of every tool
  in_app sh -c 'cd ~/.accounts; mkdir -p claude/work claude/default/projects/x "claude/default/projects/$1/memory" qwen/default agy/default/.gemini/antigravity-cli
    for f in claude/default/.credentials.json claude/work/.credentials.json qwen/default/oauth_creds.json agy/default/.gemini/antigravity-cli/antigravity-oauth-token; do
      echo "{\"accessToken\": \"SIGN-IN\"}" > "$f"; done
    echo "{\"theme\": \"dark\", \"made-up\": \"127.0.0.1:18765\"}" > claude/default/settings.json; echo KEY=k > qwen/default/.env; echo old > claude/default/history.jsonl
    echo one > "claude/default/projects/$1/1.jsonl"; echo remember > "claude/default/projects/$1/memory/MEMORY.md"' sh "$(basename "$(dirname "$talk")")"
}
own_logins() {   # a login made with gt itself works for git since 0.2.3. The server is only there for that
  gt_host=; if older "$old_tag" 0.2.3; then return; fi
  local url ssh tok ip; bridge_ip; server gitea gitea/gitea:latest gitea 3101; gt_host="$ip:3101" gt_token="$tok"
  check "a login made with gt itself" bash -c "echo '$tok' | docker exec -i hm-app gt auth login --host '$url' --with-token"
  check "git uses it" docker exec -e GIT_TERMINAL_PROMPT=0 hm-app git ls-remote -q "$url/tester/demo.git"
  docker rm -fv srv-gitea >/dev/null
}
workers() {   # [brought]: acpx is in hm since 0.2.5. An older project gets it later, from the new hm
  if older "$old_tag" 0.2.5 && [ "${1:-}" != brought ]; then return; fi
  bring app
  check "conversations with workers of acpx" docker exec -w "$APP" hm-app /tmp/acpx-directions.sh busy
  docker exec hm-app pkill -f acpx
}
workers_go_on() {   # WORD: with what the old ones knew
  local DOCKER_HOST=unix:///run/hm-docker.sock; export DOCKER_HOST
  bring app; told "conversations with workers of acpx go on" app again "$1"
  root_in app pkill -f acpx
}
same_containers() {   # the project's own one always. That of the private Docker cannot start twice with an old Docker on Ubuntu
  same "$1: the project's container is the same" "${app_ids%% *}" docker inspect -f '{{.Id}}' hm-app
  if [ "$(ids)" = "$app_ids" ]; then return; fi
  note "$1" "the container of the private Docker was made again"; remember_net; app_ids="$(ids)"
}
started() { docker inspect -f '{{.Id}} {{.State.StartedAt}}' hm-app hm-app-docker | xargs; }
up_again() {   # hm made the private Docker again, or started both: hm up of 0.2 must not take that for other settings
  local before part; before="$(started)"
  check "$1: hm up finds the settings that it was made with" bash -c "hm up app > '$t/up' 2>&1; rc=\$?; cat '$t/up'; [ \$rc = 0 ] && ! grep 'settings are not the ones' '$t/up'"
  same "$1: hm up restarts nothing" "$before" started
  # Known, in 0.2.8 and 0.2.9: with Compose 5.5 or newer and the image store of a new Docker 29, hm up says that the image is another one. Compose
  # labels a container with the digest for this system, and 0.2 compares that with the ID of the whole image.
  if grep -E 'image was built again|another image' "$t/up"; then
    for part in hm-app hm-app-docker; do
      note "$1: hm up says that the image is new, $part" "$(docker inspect -f 'label {{index .Config.Labels "com.docker.compose.image"}}, container {{.Image}}' $part), image $(docker image inspect -f '{{.Id}}' "$(docker inspect -f '{{.Config.Image}}' $part)"), Compose $(docker compose version --short)"
    done
  fi
}
old_app_works() {
  check "$1: hm run app" hm run app -- true
  check "$1: it has what is new in $scripts_of" has_new app
  up_again "$1"
  check "$1: its private Docker answers" retry 60 in_app docker version
  in_app docker version >/dev/null 2>&1 || { docker inspect -f '{{json .State}}' hm-app-docker; docker logs --tail 40 hm-app-docker; } 2>&1 | cut -c1-600 | sed 's/^/    /'
  same "$1: its database is as it was" before row
  docker exec -d hm-app python3 "$APP/w.py" serve 8125
  same "$1: its port is open to the network" old in_lan curl -fsS --retry 10 --retry-all-errors --retry-delay 1 -m 3 10.98.7.1:8125
  same "$1: the new one does not run" stopped new_state
  same "$1: it is an old project" old side_of app
}
side_of() { hm ls 2>/dev/null | awk -v p="$1" '/^Old setup/ {old=1} $1 == p {print old ? "old" : "new"}'; }
new_app_works() {
  same "$1: the old containers are the same, and stopped" "$app_ids false false" bash -c "$(declare -f ids); echo \"\$(ids) \$(docker inspect -f '{{.State.Running}}' hm-app hm-app-docker | xargs)\""
  same "$1: it is a new project" new side_of app
  same "$1: it has the version of this hm, and hm ls says so" "$(cat /usr/share/harness-manager/ID) none" bash -c "hm ls app --json | jq -r '\"\(.build) \(.needs // \"none\")\"'"
  same "$1: in the same folder" "$APP" bash -c "cd '$APP' && hm run -- pwd"
  check "$1: Docker in it" retry 90 hm run app -- docker version
  hd exec -d -u dev -w "$APP" hm-app python3 -m http.server 8125
  hd exec -d -u dev -w "$APP" hm-app python3 -m http.server 3131 --bind 127.0.0.1
  same "$1: its port is open to the network" code in_lan curl -fsS --retry 10 --retry-all-errors --retry-delay 1 -m 3 10.98.7.1:8125/code.txt
  same "$1: its other port only here" code web 127.0.0.1:3131/code.txt
  same "$1: nothing of a sign-in is on the new side" "" bash -c "grep -rl SIGN-IN '$DATA'; find '$DATA' -name '.import-*' -o -name '*.tar' -o -name '*.unfinished'"
}
cut_at() {   # TEXT: hm dies as soon as it says this. What it started goes on, as after a real kill
  local pid i
  hm update app --yes --stop-running > "$t/cut" 2>&1 </dev/null & pid=$!
  for i in $(seq 1200); do grep -q "$1" "$t/cut" && break; kill -0 $pid 2>/dev/null || break; sleep 0.1; done
  check "cut off at: $1" kill -KILL $pid; wait $pid 2>/dev/null
}
move_app() { local began=$SECONDS; hm update app --yes "$@" > "$t/moved" 2>&1; local rc=$?; cat "$t/moved"; echo "it took $((SECONDS - began)) seconds"; return $rc; }

move() {
  local n variant more_databases=
  unset DOCKER_HOST
  choose "$@"; case " $* " in *" current "*) more_databases=1 ;; esac
  old_side; new_package; old_app
  watch_old; editor; sleep 5
  remember_net; volumes="$(app_volumes)"; app_ids="$(ids)"
  machine > "$t/machine"; rules other > "$t/rules"

  phase install
  check "hm update of $old_tag installs it" new_update
  check "hm setup" hm setup --yes
  hm update tools > "$t/log" 2>&1 || { tail -n 30 "$t/log"; echo "::warning::not every shared tool could be installed, see above"; }
  check "a new project beside them" hm init "$HOME/ws/try" --yes --name try --no-docker
  hm run try -- sh -c 'mkdir -p ~/.accounts/claude/default; echo new > ~/.accounts/claude/default/history.jsonl'

  if older "$old_tag" 0.2.5; then
    refuses "without a command, the project still has no acpx" "not found" in_app acpx --version
    check "hm up app brings it" hm up app
    workers brought; its_accounts   # the workers wrote settings of their own
  fi
  same_containers "with what is new in $scripts_of"

  phase ask
  refuses "hm update app asks" "nothing was changed" hm update app
  refuses "it says what does not come along" "volumes: files, pgdata" hm update app
  refuses "and which files nobody can open" "made them: .*pgdata" hm update app
  docker exec -d hm-app bash -c 'exec -a claude sleep 3000'
  refuses "it does not cut off a tool" "claude.*--stop-running. Nothing was changed" hm update app --yes
  # The other old project is called tools, and that is a word of hm update.
  check "hm update tools is about the tools, and says so" bash -c "hm update tools claude 2>&1 | tee /dev/stderr | grep 'Your project tools stays in your old setup'"
  same "that project works as before" up hm run tools -- echo up
  untouched "after asking"

  phase cut-off
  cut_at "Copying settings"
  check "hm up brings the old one back" hm up app
  same_containers "after the first cut"; old_app_works "after the first cut"; others_untouched "after the first cut"
  cut_at "Setting up app"
  same "the new one runs already" running new_state
  same "but it is still an old project" old side_of app
  check "hm up brings the old one back" hm up app
  same_containers "after the second cut"; old_app_works "after the second cut"
  # Nobody runs hm after these three: it has to bring the old one back by itself.
  check "the connection is lost while hm copies" bash -c "python3 '$repo/packaging/side-by-side.py' terminal hangup 'Copying settings' -- hm update app --yes --stop-running; rc=\$?; echo \"exit code \$rc\"; [ \$rc != 0 ]"
  same "the old one runs again" "true true" running
  same "and nothing is left to do" "" ls "$DATA/moving"
  same "also no container that read a volume" "" docker ps -aq --filter label=harness-manager.looks-for
  same_containers "after a lost connection"; old_app_works "after a lost connection"
  py terminal ctrl-c "Stopping the old app" "Going back to the old app" -- hm update app --yes --stop-running > "$t/ctrl-c" 2>&1
  check "Ctrl-C while the old one stops" grep "The old one runs again, as before" "$t/ctrl-c"
  grep -q "The old one runs again, as before" "$t/ctrl-c" || { cat "$t/ctrl-c"; docker ps -a; docker inspect -f '{{json .State}}' hm-app hm-app-docker; docker logs --tail 40 hm-app-docker 2>&1; }
  check "and again while hm goes back" grep "Please wait" "$t/ctrl-c"
  same "the old one runs again" "true true" running
  sleep 15; same "and goes on" "true true" running
  same "nothing is left to do" "" ls "$DATA/moving"
  same_containers "after Ctrl-C"; old_app_works "after Ctrl-C"; others_untouched "after Ctrl-C"
  if [ -n "$more_databases" ]; then in_app docker start mysql mariadb; for n in mysql mariadb; do db_ready in_app $n; done; fi
  export_all
  cut_at "Setting up app"

  phase move
  check "running it again finishes the move" move_app; cat "$t/moved"
  new_app_works "moved"
  check "it says where to sign in, not for Qwen with its API key" grep -E 'hm run app agy, hm run app claude, hm run app claude@work$' "$t/moved"
  check "it says that the new Docker is empty, and what comes first" grep -E "private Docker is empty.*start only the database.*step 4" "$t/moved"
  same "settings came along" '{"theme": "dark", "made-up": "127.0.0.1:18765"}' cat "$DATA/accounts/claude/default/settings.json"
  same "API keys too" KEY=k cat "$DATA/accounts/qwen/default/.env"
  same "conversations too" one cat "$DATA/accounts/$talk"
  check "also one that grows all the time" grep line "$DATA/accounts/claude/default/projects/x/growing.jsonl"
  same "what the new side has was not replaced" new cat "$DATA/accounts/claude/default/history.jsonl"
  same "and the old one is kept beside it" old cat "$DATA/from-0.2/claude/default/history.jsonl"
  same "Claude's notes came along" remember hm run app -- cat /home/dev/.hm/notes/claude/MEMORY.md
  same "the Git login works" password=made-up hm run app -- sh -c 'printf "protocol=https\nhost=git.example.com\n\n" | git credential fill | grep password'
  if [ -n "$gt_host" ]; then
    same "so does the one made with gt itself" "password=$gt_token" hm run app -- sh -c "printf 'protocol=http\nhost=$gt_host\n\n' | GIT_TERMINAL_PROMPT=0 git credential fill | grep password"; fi
  check "the package that you chose is there" hm run app -- file --version
  same "both memory caps add up" 4294967296 hd inspect -f '{{.HostConfig.Memory}}' hm-app
  same "commits have your name" app@example.com hm run app -- git config --global user.email
  same "gh is found where it is now" '!gh auth git-credential' hm run app -- git config --global credential.https://github.com.helper
  same "the old accounts were only read" SIGN-IN docker exec hm-old sh -c 'grep -o SIGN-IN ~/.accounts/claude/default/.credentials.json'
  check "hm run app claude" bash -c "hm run app claude --version | grep '[0-9]'"
  check "ACP in it" acp app claude
  import_all
  workers_go_on moved
  check "a container in it writes a file as root" hm run app -- docker run --rm -v "$APP:/w" busybox touch /w/by-root
  check "that file is not yours" bash -c "stat -c %u '$APP/by-root'; [ \"\$(stat -c %u '$APP/by-root')\" -ge 1000000 ]"
  refuses "hm update --undo names it" "made them: by-root" hm update --undo app
  check "sudo chown in the project" hm run app -- sudo chown dev: "$APP/by-root"
  same "makes it yours" "$(id -u)" stat -c %u "$APP/by-root"
  check "moving it again changes nothing" hm update app --yes
  others_untouched "moved"

  phase by-hand
  check "hm stop" hm stop app --yes
  docker start hm-app >/dev/null
  refuses "with the old one started by hand, the new one does not start" "runs in your old setup" hm run app -- true
  same "really" stopped new_state
  refuses "hm update asks before it stops that one" "nothing was changed" hm update app
  check "hm update stops it and starts the new one" hm update app --yes
  new_app_works "after that"; others_untouched "after that"

  phase back
  hm run app -- sh -c 'echo changed > code.txt; echo keep > ~/marker'
  refuses "hm update --undo asks" "nothing was changed" hm update --undo app
  refuses "it has looked for the old databases and logins" "starts with the databases, logins and settings" hm update --undo app
  check "hm update --undo app, with a Ctrl-C while the old one starts" py terminal ctrl-c "Starting the old app" -- hm update --undo app --yes
  same_containers "back"
  old_app_works "back"
  same "changes to the code stay" changed cat "$APP/code.txt"
  in_app sh -c 'echo two >> ~/.accounts/"$1"' sh "$talk"
  others_untouched "back"

  phase again
  check "hm update app again" move_app
  same "the new home folder is as you left it" keep hm run app -- sh -c 'cat ~/marker'
  same "what was said meanwhile came along" "one two" xargs -a "$DATA/accounts/$talk"
  echo code > "$APP/code.txt"; new_app_works "again"; others_untouched "again"

  phase broken-docker
  printf '#!/bin/sh\nexec sleep 1000\n' > "$t/entry"; chmod 755 "$t/entry"
  check "its private Docker cannot start any more" docker cp "$t/entry" hm-app-docker:/usr/local/bin/dockerd-entrypoint.sh
  before="${app_ids#* }"
  check "hm update --undo makes that container again" bash -c "hm update --undo app --yes 2>&1 | tee '$t/undone'; exit \${PIPESTATUS[0]}"
  check "and says so" grep "makes its container again" "$t/undone"
  check "really" [ "$(docker inspect -f '{{.Id}}' hm-app-docker)" != "$before" ]
  same_containers "repaired"; old_app_works "repaired"; others_untouched "repaired"

  phase no-network
  check "hm update app" move_app
  check "something like docker network prune" docker network rm hm-app_default
  refuses "hm update --undo says what helps" "hm down app, then hm up app. Its databases, images and logins stay" hm update --undo app --yes
  refuses "hm up says it too" "hm down app, then hm up app" hm up app
  same "and neither of them runs" "false false stopped" bash -c "$(declare -f running new_state hd); echo \"\$(running) \$(new_state)\""
  check "hm down" hm down app; check "hm up" hm up app
  remember_net; app_ids="$(ids)"; old_app_works "with a new network"; others_untouched "with a new network"

  phase rm
  check "hm update app" move_app
  refuses "hm rm says that the old one is still there" "hm up app" bash -c "hm rm app --yes; exit 1"
  same "it is an old project again" old side_of app
  hm up app || { note "hm up" "0.2 needs hm down first"; hm down app; }
  check "hm up" hm up app
  remember_net; app_ids="$(ids)"; old_app_works "after hm rm"; others_untouched "after hm rm"
  check "it can move again" move_app
  same "Claude's notes came along" remember hm run app -- cat /home/dev/.hm/notes/claude/MEMORY.md
  new_app_works "after hm rm"; others_untouched "at the end"

  phase end; sleep 5
  cp "$OLD"/*.probe "$t/w/"
  py summary "$t/w" > "$t/summary"; n=$?; cat "$t/summary"
  check "nothing of the other project failed at any moment" bash -c "tail -n 1 '$t/summary'; exit $n"
  check "all of it was watched" bash -c "head -n 1 '$t/summary'; [ \$(head -n 1 '$t/summary' | wc -w) = 10 ]"
  exec 9>&-

  echo "== the machine's Docker restarts, which ends old projects"
  sudo systemctl restart docker; retry 60 docker version
  new_app_works "after a restart of Docker"
  echo "== hm's Docker is broken, and turned off like that"
  sudo mkdir -p /run/systemd/system/hm-docker.service.d
  printf '[Service]\nExecStartPre=/bin/false\n' | sudo tee /run/systemd/system/hm-docker.service.d/broken.conf >/dev/null
  sudo systemctl daemon-reload; sudo systemctl stop hm-docker
  check "hm setup --undo" bash -c "hm setup --undo --yes 2>&1 | grep 'hm update --undo app'"
  check "the new one goes on" pgrep -f 'containerd-shim-runc-v2 -namespace hm '
  refuses "so the old one does not start" "something in it still runs" hm update --undo app --yes
  sudo rm -r /run/systemd/system/hm-docker.service.d
  check "hm setup" hm setup --yes
  check "going back still works" hm update --undo app --yes
  old_app_works "after a restart of Docker"
  echo "== back to $old_tag"
  check "hm setup --undo" hm setup --undo --yes
  check "install $old_tag" env HM_DOWNLOAD_URL="file://$t/old" bash "$repo/install.sh"
  same "it is $old_tag" "$old_tag" hm version
  check "it leaves the project running" hm up app
  same "with its database" before row
}
