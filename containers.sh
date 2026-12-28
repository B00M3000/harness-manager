# Sourced by hm. The project's image and containers: making them, starting them, and
# replacing them without losing what is in them.
build_image() {
  echo "Building $HM_IMAGE from $HM_BASE_IMAGE${HM_PACKAGES:+ plus $HM_PACKAGES}. This takes a few minutes."
  # Cached layers are used for a day at most, so system packages and gh stay current.
  HM_REFRESH="$(date +%F)" docker compose -f "$here/compose.yaml" build --pull ${no_cache:+--no-cache}
}
no_cache=
image_label() { docker image inspect -f "{{index .Config.Labels \"harness-manager.$2\"}}" "$1" 2>/dev/null; }
image_version() { image_label "$HM_IMAGE" version; }
own_image() { echo "harness-manager:project-$PROJECT_NAME"; }   # the saved state of one container
image_id() { docker image inspect -f '{{.Id}}' "$1" 2>/dev/null || true; }

# --- containers
compose_up() {   # [docker compose up options]. Makes the containers from $HM_IMAGE
  local files=(-f "$here/compose.yaml") p
  if [ "$HM_SUDO" = 1 ]; then files+=(-f "$here/compose.sudo.yaml"); fi
  if [ "$HM_DOCKER" = 1 ]; then
    files+=(-f "$here/compose.docker.yaml")
    if [ "$(cat /proc/sys/kernel/apparmor_restrict_unprivileged_userns 2>/dev/null)" = 1 ]; then
      [ -f /etc/apparmor.d/harness-manager ] \
        || die "This system needs the AppArmor profile from the .deb. Install that, or use --no-docker."
      files+=(-f "$here/compose.apparmor.yaml")
    fi
  fi
  if [ -n "$HM_PORTS" ]; then
    mkdir -p "$conf_dir"
    { printf 'services:\n  agent:\n    ports:\n'
      for p in $HM_PORTS; do printf '      - "%s"\n' "$p"; done; } > "$conf_dir/$PROJECT_NAME.ports.yaml"
    files+=(-f "$conf_dir/$PROJECT_NAME.ports.yaml")
  fi
  docker volume create hm-accounts >/dev/null
  docker volume create hm-tools >/dev/null
  # sudo is setuid, which no-new-privileges would stop.
  HM_NO_NEW_PRIVILEGES="$([ "$HM_SUDO" = 1 ] && echo false || echo true)" \
  HM_SCRIPTS="$here/container" HM_CONTAINER_SETTINGS="$(wanted_settings)" \
    docker compose "${files[@]}" up -d --no-build --remove-orphans "$@"
}
start_project() {   # [enter]: "hm enter" never replaces a container
  local old
  [ -d "$PROJECT_DIR" ] || die "$PROJECT_DIR does not exist"
  old="$(inspect '{{.Config.WorkingDir}}' || true)"
  [ -z "$old" ] || [ "$old" = "$PROJECT_DIR" ] || die "hm-$PROJECT_NAME already belongs to $old"
  if [ -z "$old" ]; then create_project; return; fi
  # From here on, the container is kept as it is, however old its image is.
  if ! is_current; then
    if [ "${1:-}" != enter ]; then convert_project; return; fi
    echo "Note: this project's container is from hm 0.2. To bring it up to date: hm up $PROJECT_NAME" >&2
    start_containers; return
  fi
  start_containers
  apply_memory "" "$HM_MEM_LIMIT"
  ! has_sidecar || apply_memory -docker "$DOCKER_MEM_LIMIT"
  [ "$(label settings)" = "$(wanted_settings)" ] \
    || echo "Note: $PROJECT_NAME has other ports, sudo or Docker settings saved than it runs with. To apply them: hm recreate $PROJECT_NAME" >&2
}
create_project() {
  if [ -n "$(image_id "$(own_image)")" ]; then
    echo "The container of $PROJECT_NAME is gone, so this makes one from the state hm saved last."
    HM_IMAGE="$(own_image)"; compose_up
    [ -z "$HM_PACKAGES" ] || [ "$HM_SUDO" = 0 ] || in_packages ensure $HM_PACKAGES
    return
  fi
  # An image from 0.2.x cannot be used for a new container. Any later one can.
  [ "$(image_label "$HM_IMAGE" layout)" = 1 ] || build_image
  compose_up
}
start_containers() {
  local out src
  src="$(inspect '{{range .Mounts}}{{if eq .Destination "/opt/hm-host"}}{{.Source}}{{end}}{{end}}')"
  if [ -n "$src" ] && [ ! -f "$src/lib/common" ] && ! is_running; then
    echo "$src, where this project gets hm's scripts from, is gone. Changing it to $here/container."
    remake_project
  fi
  if has_sidecar && ! is_running -docker; then
    out="$(docker start "hm-$PROJECT_NAME-docker" 2>&1)" || { start_failed "$out"; return; }
    for _ in $(seq 90); do
      [ "$(inspect '{{.State.Health.Status}}' -docker)" != healthy ] || break; sleep 1
    done
  fi
  is_running || out="$(docker start "hm-$PROJECT_NAME" 2>&1)" || start_failed "$out"
}
start_failed() {   # MESSAGE
  case "$1" in
    *network*"not found"*)   # "docker network prune" removes the network of a stopped project
      echo "Docker's network for $PROJECT_NAME is gone, so this makes its container again, with everything in it."
      remake_project; is_running || start_containers ;;
    *) die "$1" ;;
  esac
}
# Docker can change a cap while the container runs, but not remove it. So "none" on a
# container that had a cap becomes one that is far above what any machine has.
apply_memory() {   # [-docker] LIMIT
  local now args=(--memory "$2" --memory-swap "$2")
  now="$(inspect '{{.HostConfig.Memory}}' "$1")"
  if [ "$2" = 0 ]; then
    [ "$now" != 0 ] && [ ${#now} -lt 16 ] || return 0
    args=(--memory 8192t --memory-swap -1)
  fi
  docker update "${args[@]}" "hm-$PROJECT_NAME$1" >/dev/null || echo "Could not change the memory cap of hm-$PROJECT_NAME$1." >&2
}

# --- replacing a container without losing what is in it
save_state() {   # CONTAINER IMAGE
  local path; path="$(docker container inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$1" | sed -n 's/^PATH=//p')"
  case "$path" in /opt/hm-host/bin:*) ;; *)   # from 0.2.x; the same as in the Dockerfile
    path="/opt/hm-host/bin:/opt/hm/bin:/home/dev/.local/bin:/home/dev/.npm-global/bin:/home/dev/.cargo/bin:/home/dev/go/bin:${path#/opt/hm/bin:}" ;;
  esac
  # Compose sets the Docker variables again if the project has a daemon.
  docker commit -c "ENV PATH=\"$path\" DOCKER_HOST= DOCKER_TLS_VERIFY= DOCKER_CERT_PATH=" \
    -c 'USER dev' -c 'ENTRYPOINT []' -c 'CMD ["sleep","infinity"]' -c 'LABEL harness-manager.layout=1' "$1" "$2" >/dev/null
}
# The caller has asked first. Saves the container as an image, and makes a new one
# from that with the current settings. A command runs as root in between.
remake_project() {   # [COMMAND...]
  local c="hm-$PROJECT_NAME" image old was_running=1 tmp="harness-manager-prepare-$PROJECT_NAME"
  image="$(own_image)" old="$(image_id "$(own_image)")"
  is_running || was_running=
  local settings_before docker_before sudo_before ports_before
  settings_before="$(label settings)" docker_before="$(made_with docker)" sudo_before="$(made_with sudo)" ports_before="$(made_with ports)"
  is_current || [ $# -gt 0 ] || set -- /opt/hm-host/lib/setup
  echo "Saving what is in the container of $PROJECT_NAME"
  docker stop "$c" >/dev/null
  if ! {
    save_state "$c" "$image" && if [ $# -gt 0 ]; then
      docker rm -f "$tmp" >/dev/null 2>&1 || true
      docker run --name "$tmp" --user 0 --entrypoint "" -w / -e "PATH=$root_path" \
        -v "$here/container:/opt/hm-host:ro" "$image" "$@" && save_state "$tmp" "$image" && docker rm "$tmp" >/dev/null
    fi
  }; then
    docker rm -f "$tmp" >/dev/null 2>&1 || true
    [ -n "$old" ] && docker tag "$old" "$image" || docker rmi "$image" >/dev/null 2>&1 || true
    [ -z "$was_running" ] || docker start "$c" >/dev/null
    die "That did not work, so $PROJECT_NAME still has its old container."
  fi
  HM_IMAGE="$image"
  if ! replace_containers "$was_running"; then
    [ -n "$settings_before" ] || die "Could not start $PROJECT_NAME. What was in it is safe. To try again: hm up $PROJECT_NAME"
    echo "It does not start that way. Going back to the settings it had." >&2
    HM_DOCKER="$docker_before" HM_SUDO="$sudo_before" HM_PORTS="$ports_before"
    replace_containers "$was_running" || die "Could not start $PROJECT_NAME. What was in it is safe. To try again: hm up $PROJECT_NAME"
    die "$PROJECT_NAME runs again with its old settings, and no new ones were saved."
  fi
  [ -z "$old" ] || docker rmi "$old" >/dev/null 2>&1 || true   # layers still in use stay
}
replace_containers() {   # WAS_RUNNING. A stopped project stays stopped
  if [ -n "$1" ]; then compose_up --force-recreate; else compose_up --force-recreate --no-start; fi
}
root_path=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

convert_project() {   # once, for a container made by 0.2.x
  local file="$conf_dir/$PROJECT_NAME.env"
  confirm_restart "once, to bring it up to date with this version of hm. Later upgrades of hm do not need this"
  # Keep the daemon as it was, even if it was turned off with an option.
  HM_DOCKER="$(made_with docker)"; [ ! -f "$file" ] || save_setting HM_DOCKER HM_SUDO
  echo "Bringing the container of $PROJECT_NAME up to date. This happens once, and keeps what is in it."
  remake_project
  is_running || start_containers
}

need_current() { is_current || die "This project's container is from hm 0.2. First run: hm up $PROJECT_NAME"; }

# --- system packages
in_packages() {   # install|ensure|added|upgrade [PACKAGE...], as root in the container
  # A fixed PATH, because the normal one has folders in it that agents can write to.
  docker exec -u 0 -w / -e "PATH=$root_path" "hm-$PROJECT_NAME" /bin/sh -c \
    'd=/opt/hm-host; [ -x "$d/lib/packages" ] || d=/opt/hm; exec "$d/lib/packages" "$@"' _ "$@" </dev/null
}
# Without sudo the container has no rights to install anything, not even for hm. Then
# it happens in a container made for it, and the project restarts.
change_packages() {   # install|upgrade [PACKAGE...]
  need_current
  if [ "$(made_with sudo)" = 1 ]; then start_containers; in_packages "$@"
  else
    confirm_restart "to change its system packages, because it has sudo turned off"
    remake_project /opt/hm-host/lib/packages "$@"
  fi
}
# What agents and you added with apt, so that a new image gets it too.
save_added_packages() {
  local sign p new= other=
  is_running && is_current || return 0
  while read -r sign p; do
    [[ "$p" =~ ^[A-Za-z0-9][A-Za-z0-9:+.~_-]*$ ]] || continue
    if [ "$sign" = + ] && [[ "$p" =~ ^[a-z0-9][a-z0-9+.-]*$ ]]; then
      case " $HM_PACKAGES " in *" $p "*) ;; *) new+=" $p" ;; esac
    else other+=" $p"; fi
  done < <(in_packages added || true)
  if [ -n "$new" ]; then
    HM_PACKAGES="${HM_PACKAGES:+$HM_PACKAGES }${new# }"; finish_settings; save_setting HM_PACKAGES
    echo "Added to the settings, so that a new image has them too:$new"
  fi
  [ -z "$other" ] || echo "Not in the package sources of $HM_BASE_IMAGE, so a new image will not have them:$other"
}

# --- commands
stop_project() {
  has_container || { echo "$PROJECT_NAME has no container, so there is nothing to stop."; return; }
  find_sessions
  [ -z "$harnesses" ] || confirm "This stops $PROJECT_NAME." \
    "Kept: everything, including what is installed in the container." "Lost: whatever is running."
  save_added_packages || true
  docker stop "hm-$PROJECT_NAME" >/dev/null
  ! has_sidecar || docker stop "hm-$PROJECT_NAME-docker" >/dev/null
  echo "Stopped $PROJECT_NAME, with everything in it kept. To start it again: hm up $PROJECT_NAME"
}
# TODO: with --volumes, also delete the saved settings (PROJECT.env, PROJECT.ports.yaml).
remove_project() {
  local v volumes=()
  for v in home git-auth docker-data docker-certs; do
    ! docker volume inspect "hm-${PROJECT_NAME}_$v" >/dev/null 2>&1 || volumes+=("hm-${PROJECT_NAME}_$v")
  done
  if option --volumes; then
    confirm "This removes the container of $PROJECT_NAME and its data." \
      "Kept: the project folder $PROJECT_DIR, its settings, and harness logins, which all projects share." \
      "Lost: what is installed in the container, the home folder in it, its Git logins, and the Docker images and containers made inside."
  else
    has_container || die "$PROJECT_NAME has no container. To remove its data: hm rm $PROJECT_NAME --volumes"
    confirm "This removes the container of $PROJECT_NAME." \
      "Kept: the project folder $PROJECT_DIR, harness logins, its settings, and these volumes: ${volumes[*]:-none}. Add --volumes to remove those too." \
      "Lost: what is installed or changed in the container outside its home folder, such as apt packages that are not in its settings."
  fi
  docker compose -p "hm-$PROJECT_NAME" down --remove-orphans
  docker rmi "$(own_image)" >/dev/null 2>&1 || true
  if option --volumes && [ ${#volumes[@]} -gt 0 ]; then docker volume rm "${volumes[@]}" >/dev/null; fi
  echo "Removed. The project folder is still there: $PROJECT_DIR"
}
rebuild_project() {   # the only command that starts again from a new image
  local was_running=1 before
  if ! has_container; then
    build_image; docker rmi "$(own_image)" >/dev/null 2>&1 || true
    echo "The next hm up $PROJECT_NAME starts from this image."; return
  fi
  is_running || was_running=
  confirm "This builds a new image for $PROJECT_NAME, and then replaces its container with a clean one." \
    "Kept: the project folder, the home folder, logins, Docker images made inside, and packages added with apt, which the new image gets too." \
    "Lost: other changes outside the home folder, and whatever is still running when the build is done."
  is_current || remake_project       # moves the home folder of a 0.2.x container to a volume
  start_containers                   # a stopped one cannot say what was added
  save_added_packages
  build_image; before="$HM_IMAGE"
  save_added_packages                # an agent may have added more during the build
  [ "$HM_IMAGE" = "$before" ] || build_image
  replace_containers "$was_running"
  docker rmi "$(own_image)" >/dev/null 2>&1 || true
  echo "$PROJECT_NAME has a new container${was_running:+, and is running}."
}
check_ports() { local p; for p in $1; do [[ "$p" =~ ^[0-9.:-]+(/(tcp|udp))?$ ]] || die "Bad port '$p'."; done; }
change_setting() {   # NAME VALUE...
  local key="$1" value="${*:2}" on
  case "$value" in on) on=1 ;; off) on=0 ;; *) on= ;; esac
  case "$key" in
    memory|docker-memory)
      [[ "$value" =~ ^([0-9]+[mg]|none)$ ]] || die "Memory must look like 8g or 512m, or be none."
      if [ "$key" = memory ]; then
        HM_MEM="$value"; finish_settings; save_setting HM_MEM
        ! has_container || apply_memory "" "$HM_MEM_LIMIT"
      else
        DOCKER_MEM="$value"; finish_settings; save_setting DOCKER_MEM
        ! has_sidecar || apply_memory -docker "$DOCKER_MEM_LIMIT"
      fi
      echo "The $key cap of $PROJECT_NAME is now: $value. Nothing was restarted."; return ;;
    ports) [ "$value" != none ] || value=; check_ports "$value"; HM_PORTS="$value" ;;
    sudo) [ -n "$on" ] || die "Use: hm set $PROJECT_NAME sudo on|off"; HM_SUDO=$on ;;
    docker) [ -n "$on" ] || die "Use: hm set $PROJECT_NAME docker on|off"; HM_DOCKER=$on ;;
    image|packages) die "Change the image or remove packages in $conf_dir/$PROJECT_NAME.env, then run: hm build $PROJECT_NAME. To add packages: hm add $PROJECT_NAME PACKAGE" ;;
    *) die "hm set can change memory, docker-memory, ports, sudo and docker, not '$key'." ;;
  esac
  finish_settings
  if has_container; then
    need_current
    if [ "$(label settings)" != "$(wanted_settings)" ]; then
      confirm_restart "to change its $key"
      remake_project
    fi
  fi
  save_setting HM_PORTS HM_SUDO HM_DOCKER   # last, so that No or a failure saves nothing
  echo "Done: $key is ${value:-none}."
}
add_packages() {   # PACKAGE...
  local p
  for p in "$@"; do [[ "$p" =~ ^[a-z0-9][a-z0-9+.-]*$ ]] || die "Bad package name '$p'."; done
  if has_container; then
    change_packages install "$@"
    start_containers; save_added_packages
    echo "Installed in $PROJECT_NAME: $*"
  else
    for p in "$@"; do case " $HM_PACKAGES " in *" $p "*) ;; *) HM_PACKAGES+="${HM_PACKAGES:+ }$p" ;; esac; done
    finish_settings; save_setting HM_PACKAGES
    echo "Saved. $PROJECT_NAME gets them when hm up makes its container."
  fi
}
recreate_project() {
  has_container || die "$PROJECT_NAME has no container. To make it: hm up $PROJECT_NAME"
  confirm_restart "to make its container again"
  # The sidecar holds no state of its own, so this is also how it gets updates.
  [ "$HM_DOCKER" = 0 ] || docker pull -q docker:29-dind-rootless >/dev/null || echo "Could not check for a newer Docker daemon."
  remake_project
  echo "$PROJECT_NAME has a new container with everything that was in the old one."
}
