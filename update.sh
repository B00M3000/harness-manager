# Sourced by hm. "hm update" and "hm versions".
all_tools=(claude qwen agy gh gt fj)

# The volume is read-only in projects: whoever can write to it decides what every
# project runs. So it is only filled here, in a container that has nothing else.
update_tools() {   # uses args and the options --rollback and --reset
  local action=update t old image=node:24-bookworm name=harness-manager-update rc=0
  ! option --rollback || action=rollback
  ! option --reset || action=reset
  for t in "${args[@]}"; do
    [[ "$t" =~ ^(claude|qwen|agy|gh|gt|fj)(@[A-Za-z0-9][A-Za-z0-9._+-]*)?$ ]] \
      || die "Unknown tool '$t'. hm updates: ${all_tools[*]}. With a version: hm update claude@2.1.350"
    [ "$action" = update ] || [[ "$t" != *@* ]] || die "Leave out the version with --$action."
  done
  if [ ${#args[@]} = 0 ]; then
    [ "$action" != rollback ] || die "Say which tool, such as: hm update --rollback claude"
    args=("${all_tools[@]}")
  fi
  # The container's name is the lock: Docker allows it once, whoever runs hm.
  case "$(update_state)" in created) sleep 3 ;; esac   # about to start, or left by a crash
  case "$(update_state)" in
    "") ;;
    running|paused) die "Another hm update is running. Nothing was changed." ;;
    *) docker rm "$name" >/dev/null ;;
  esac
  docker volume create hm-tools >/dev/null
  if [ "$action" = update ]; then docker pull -q "$image" >/dev/null || echo "Could not check for a newer Node image." >&2; fi
  docker run --rm --init --name "$name" --cap-drop ALL --cap-add CHOWN --cap-add DAC_OVERRIDE --cap-add FOWNER \
    --security-opt no-new-privileges -v hm-tools:/opt/hm-tools "$image" \
    bash -c "$(cat "$here/update-tools.sh")" hm-update "$action" "${args[@]}" || rc=$?
  [ "$rc" != 125 ] || die "Could not start the update. Is another hm update running?"
  echo "New sessions use these versions, in every project. Open sessions keep theirs until you restart them."
  old="$(projects_from_0_2)"
  [ -z "$old" ] || echo "Not in these, which are from hm 0.2, until you run hm up for each once: $old"
  return "$rc"
}
update_state() { docker container inspect -f '{{.State.Status}}' harness-manager-update 2>/dev/null || true; }
projects_from_0_2() {
  local PROJECT_NAME list=
  while read -r PROJECT_NAME; do
    PROJECT_NAME="${PROJECT_NAME#hm-}"
    is_current || list+="${list:+, }$PROJECT_NAME"
  done < <(docker ps -a --filter label=com.docker.compose.service=agent --filter name='^hm-' --format '{{.Names}}')
  echo "$list"
}

newest() {   # TOOL: the newest version its maker offers, or nothing
  local npm=https://registry.npmjs.org/-/package get=(curl -fsS --max-time 15) v=
  case "$1" in
    claude) v="$("${get[@]}" "$npm/@anthropic-ai%2fclaude-code/dist-tags" | json_text latest)" ;;
    claude-agent-acp) v="$("${get[@]}" "$npm/@agentclientprotocol%2fclaude-agent-acp/dist-tags" | json_text latest)" ;;
    qwen) v="$("${get[@]}" "$npm/@qwen-code%2fqwen-code/dist-tags" | json_text latest)" ;;
    gh) v="$("${get[@]}" -o /dev/null -w '%{redirect_url}' https://github.com/cli/cli/releases/latest)"; v="${v##*/v}" ;;
    gt) v="$("${get[@]}" https://gitea.com/api/v1/repos/gitea/cli/releases/latest | json_text tag_name)" ;;
    fj) v="$("${get[@]}" https://codeberg.org/api/v1/repos/forgejo-contrib/forgejo-cli/releases/latest | json_text tag_name)" ;;
  esac 2>/dev/null
  v="${v#v}"; [[ ! "$v" =~ ^[0-9][A-Za-z0-9.+-]*$ ]] || echo "$v"
}
json_text() { grep -o "\"$1\": *\"[^\"]*\"" | sed -n '1s/.*"\([^"]*\)"$/\1/p' || true; }   # KEY. The host may have no jq

show_versions() {   # for the project that is loaded, or for the newest image
  local image status t b c p pin u todo= found
  if [ -n "${PROJECT_NAME:-}" ] && is_running && is_current; then
    status="$(docker exec "hm-$PROJECT_NAME" sh -c 'd=/opt/hm-host; [ -x "$d/lib/status" ] || d=/opt/hm; exec "$d/lib/status"')"
  else
    if [ -n "${PROJECT_NAME:-}" ]; then image="$(inspect '{{.Image}}' || true)"; image="${image:-$HM_IMAGE}"
    else image="$(docker images -q --filter label=harness-manager.layout=1 | sed -n 1p)"; fi
    [ -n "$image" ] && [ "$(image_label "$image" layout)" = 1 ] \
      || die "hm has no image to look in yet. Run hm init, or hm up once for a project from hm 0.2."
    docker volume create hm-tools >/dev/null
    status="$(docker run --rm --network none --entrypoint "" -v hm-tools:/opt/hm-tools:ro \
      -v "$here/container:/opt/hm-host:ro" "$image" /opt/hm-host/lib/status)"
  fi
  # All at once, because each can take a few seconds.
  found="$(for t in claude claude-agent-acp qwen gh gt fj; do { echo "$t $(newest $t || true)"; } & done; wait)"
  printf '%-17s %-12s %-12s %-12s %s\n' TOOL IMAGE UPDATED "IN USE" NEWEST
  while read -r t b c p pin u; do
    [[ "$t$b$c$p$pin$u" =~ ^[A-Za-z0-9._+-]+$ ]] || continue   # can come from inside a project
    if [ "$t" = claude ]; then
      show_version claude "${b%%_*}" "${c%%_*}" "${u%%_*}" "$pin"
      show_version claude-agent-acp "${b#*_}" "${c#*_}" "${u#*_}" "$pin"
    else show_version "$t" "$b" "$c" "$u" "$pin"; fi
  done <<<"$status"
  [ -z "$todo" ] || printf '\nTo get newer ones, without a restart: hm update\n'
}
show_version() {   # TOOL IMAGE UPDATED USED PINNED; uses found and todo from show_versions
  local new note=; new="$(sed -n "s/^$1 //p" <<<"$found")"
  if [ -n "$new" ] && [ "$4" != "$new" ] && [ "$(printf '%s\n%s\n' "$4" "$new" | sort -V | tail -n 1)" = "$new" ]; then
    note="  <- newer"; todo=1
  fi
  [ "$5" != pinned ] || note+="  (in use because you asked for it)"
  [ "$1" != agy ] || new="known after hm update agy"
  printf '%-17s %-12s %-12s %-12s %s\n' "$1" "$2" "$3" "$4" "${new:-could not check}$note"
}
