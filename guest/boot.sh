#!/bin/sh
# The main process of a project container, as root. Docker's small init is PID 1 and this is its
# only child, so the container runs as long as this does. Nobody needs to wait for it: hm starts
# everything else with docker exec.
# Until setup.sh is done, only Bash and coreutils can be expected here.
if [ -z "${BASH_VERSION:-}" ] || [ -o posix ]; then     # this is still "sh", whatever that is here
  unset POSIXLY_CORRECT
  if command -v bash >/dev/null; then exec bash "$0" "$@"; fi
  exec sleep 2147483647                                 # so that setup.sh can say what is wrong
fi
set -uo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"         # as it was called, by the link: what starts again is then of the version that the project has
state=/var/lib/hm tools=/opt/hm-tools home=/home/dev cgroup=/sys/fs/cgroup run=/run first=/proc/1
dockerd='' portd='' timer='' saver=''

say() { echo "hm: $*"; }                                       # seen with: docker logs
running() { [ -n "$1" ] && kill -0 "$1" 2>/dev/null; }
nap() { sleep "$1" & wait $!; }                                # unlike a plain sleep, a signal ends it

# --- cgroups

# With cgroup v2, a group that hands its controllers on to child groups may not hold processes
# itself. So all processes move to a child group first; then Docker inside can limit its containers.
# A "docker exec" can put a new process in the top group at any moment before the switch, so this
# tries again until it works. After the switch, Docker sees that and uses this process's group.
nest_cgroups() {
  local all pids pid c i
  [ -f "$cgroup/cgroup.controllers" ] || return 0              # cgroup v1 does not need this
  read -r all < "$cgroup/cgroup.controllers" && [ -n "$all" ] || return 0
  mkdir -p "$cgroup/init" || return 1
  for ((i = 0; i < 100; i++)); do
    # Only Bash in this loop: every program it started would be one more process to move.
    mapfile -t pids < "$cgroup/cgroup.procs"
    for pid in "${pids[@]}"; do echo "$pid" > "$cgroup/init/cgroup.procs"; done   # it may be gone
    echo "+${all// / +}" > "$cgroup/cgroup.subtree_control" && return 0
    sleep 0.05
  done 2>/dev/null
  # One controller that is refused makes all of them fail. Better some limits than none.
  for c in $all; do
    echo "+$c" > "$cgroup/cgroup.subtree_control" || say "containers inside cannot use the limit '$c'"
  done 2>/dev/null
}

# --- Docker inside

start_docker() {
  local dir; dir="$(readlink -f "$tools/docker/current")"
  if [ ! -x "$dir/bin/dockerd" ]; then
    say "Docker for projects is not installed yet. On the machine that runs hm: hm update tools docker"
    return 1
  fi
  # From the daemon that died just now, or from before an unclean stop. Its number can belong to
  # another process by now, and then dockerd would refuse to start.
  rm -f "$run/docker.pid"
  (
    # The open lock keeps "hm update tools" from deleting this version while it runs.
    exec 9< "$dir/.lock" && flock -s -n 9
    export container=docker PATH="$dir/bin:$PATH"              # "container" is for its AppArmor check
    # Its own range: with Docker's usual one, 172.17.0.1 would be this Docker and not the machine's, and
    # the project could not reach a server there.
    exec dockerd --host="unix://$run/docker.sock" --group docker --default-address-pool base=10.212.0.0/16,size=24
  ) &
  dockerd=$!
}

# hm allows 30 seconds for a stop, but a plain "docker stop" kills everything here after 10. The
# Docker inside gives each of its own containers 10 seconds as well, and would be killed before it
# could write down what happened. So slow containers end after 7, which leaves it time to finish.
stop_docker() {
  local since=$SECONDS killed=''
  running "$dockerd" || return 0
  kill "$dockerd"                                              # once: the third signal means "stop now"
  while [ $((SECONDS - since)) -lt 9 ]; do
    running "$dockerd" || return 0
    if [ -z "$killed" ] && [ $((SECONDS - since)) -ge 7 ]; then
      killed=1; echo 1 > "$cgroup/docker/cgroup.kill"
    fi
    sleep 0.1
  done 2>/dev/null
  say "Docker did not stop in time"
}

# --- installed packages

manual_packages() {   # setup.sh uses this too
  if command -v apt-mark >/dev/null; then apt-mark showmanual
  else dnf -q repoquery --userinstalled --qf '%{name}\n' </dev/null; fi | sed '/^$/d' | LC_ALL=C sort -u
}

# Notes what was installed on top of the image and setup.sh. If the container is ever removed by
# hand, hm makes it again and installs these.
save_packages() {
  local list file="$home/.hm/packages"
  [ -f "$state/packages.base" ] || return 0
  list="$(manual_packages | LC_ALL=C comm -13 "$state/packages.base" -)" || return 0
  # Those that could not be installed again stay on the list, or one bad day would forget them.
  if [ -s "$state/packages.missing" ]; then
    list="$(printf '%s\n' "$list" "$(cat "$state/packages.missing")" | sed '/^$/d' | LC_ALL=C sort -u)"
  fi
  [ "$list" != "$(cat "$file" 2>/dev/null)" ] || return 0
  # As dev: agents can put a link in that folder, and root must not write where it points.
  printf '%s\n' "$list" | as_dev sh -c 'cat > "$1.new" && mv "$1.new" "$1"' sh "$file"
}
as_dev() { setpriv --reuid dev --regid dev --init-groups "$@"; }

# ---

stop() {
  local since=$SECONDS
  trap '' TERM INT
  save_packages & saver=$!
  stop_docker
  while running "$saver" && [ $((SECONDS - since)) -lt 9 ]; do sleep 0.1; done
  exit 0
}

main() {
  local id started pause=1
  trap stop TERM INT
  # Another ID for every start, so the window manager can tell which conversations were cut off.
  read -r id < /proc/sys/kernel/random/uuid && echo "$id" > "$run/hm-boot-id"

  # Agents may not read this from Docker's init, which belongs to root. acpx gives it to the agents that it
  # starts, in place of the variables of the one who called it.
  cat "$first/environ" 2>/dev/null > "$run/hm-environ.new" && chmod 644 "$run/hm-environ.new" && mv "$run/hm-environ.new" "$run/hm-environ"

  [ -e "$state/ready" ] || say "waiting for setup.sh"
  until [ -e "$state/ready" ]; do nap 0.5; done

  if [ "${HM_DOCKER:-0}" = 1 ]; then
    nest_cgroups || say "could not prepare cgroups, so Docker inside may not start"
    # A real machine starts with an empty /run. Here it still has what the last run left.
    rm -rf "$run/docker" "$run/containerd" "$run/docker.sock"
  fi

  while :; do
    started=$SECONDS
    if [ "${HM_DOCKER:-0}" = 1 ] && ! running "$dockerd"; then start_docker || { sleep 60 & }; fi
    running "$portd" || { /usr/bin/python3 -I "$here/portd.py" & portd=$!; }
    running "$timer" || { save_packages & sleep 300 & timer=$!; }
    wait -n                                                    # until any of them ends
    # What keeps failing gets a longer pause every time, up to a minute.
    if [ $((SECONDS - started)) -gt 20 ]; then pause=1; elif [ $pause -lt 60 ]; then pause=$((pause * 2)); fi
    nap $pause
  done
}

[ "${BASH_SOURCE[0]}" != "$0" ] || main
