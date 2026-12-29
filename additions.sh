# What is new in hm also reaches projects that are running and were made by an older hm: in the same container,
# without a restart. Sourced by hm. "additions" is the list, and "bring" does the work inside the container.
packages="${XDG_CACHE_HOME:-$HOME/.cache}/harness-manager"   # acpx as npm has it, for the next project too

bring() { (set +e; bring_to "$@") </dev/null >&2 || true; }   # PROJECT [quick]. Never fails, prints nothing on stdout

newer() { [ "$1" != "$version" ] && [ "$(printf '%s\n' "$1" "$version" | sort -V | tail -n 1)" = "$1" ]; }
settled() {   # [quick]: nothing to do, as the record in the container $id says
  local by='' state='' when=''
  read -r by state when < <(timeout 20 docker exec "$id" cat /opt/hm/additions/record 2>/dev/null)
  [ -n "$by" ] || return 1
  ! newer "$by" || return 0
  [ "$by" = "$version" ] || return 1
  case "$state" in   # "hm up" and "hm update" try again what did not work. The others do not, or they would always be slow
    complete) ;;
    offline) [ -n "$1" ] && [ $(($(date +%s) - when)) -lt 600 ] ;;
    *) [ -n "$1" ] ;;
  esac
}
bring_to() {
  local name="$1" quick="${2:-}" facts id='' running='' project='' service='' made='' lock f new
  local without='' state=complete files acpx_files=() step log="$packages/$1.log"
  facts="$(docker inspect -f '{{.Id}} {{.State.Running}} {{index .Config.Labels "com.docker.compose.project"}} {{index .Config.Labels "com.docker.compose.service"}} {{index .Config.Labels "harness-manager.version"}}' "hm-$name" 2>/dev/null)"
  read -r id running project service made <<<"$facts"
  [ "$running $project $service" = "true hm-$name agent" ] || return 0   # stopped, or not one of hm's
  [ "$made" != "$version" ] && ! newer "$made" || return 0
  ! settled "$quick" || return 0
  mkdir -p "$packages" && exec {lock}>"$packages/$name.lock" && flock -w "$([ -n "$quick" ] && echo 60 || echo 300)" "$lock" || return 0
  ! settled "$quick" || return 0   # another hm did it in the meantime

  : > "$log"
  # First, because a project that is at its limit cannot start anything. "hm up" and "hm update" say it if that fails.
  raise_process_limit "$name" '' 2>/dev/null
  step=(bash -c "$(cat "$here/bring")" bring)
  as_root back; as_dev home-back   # what an hm that was killed left half done. Before the next line, which looks for acpx
  f="$(timeout 20 docker exec "$id" sh -c 'cat "$(dirname "$(readlink -f /opt/hm/node/bin/acpx)")/../package.json"' 2>/dev/null | sed -n 's/^  "version": "\(.*\)".*/\1/p')"
  if [ "$f" != "$(sed -n '1s/^# acpx \([^ ]*\) .*/\1/p' "$here/acpx-packages")" ]; then fetch_acpx "$quick" || { without=acpx state=offline acpx_files=(); }; fi
  mapfile -t files < <(awk '$2 == "file" {print $4} $2 == "skill" {print "skills/" $3}' "$here/additions")
  files+=(additions acpx-packages)
  [ ${#acpx_files[@]} = 0 ] || files+=(-C "$packages" "${acpx_files[@]}")
  new="$(tar -c -C "$here" "${files[@]}" | docker exec -i -u 0 -w / "$id" "${step[@]}" unpack 2>>"$log")" && [[ "$new" =~ ^/opt/hm/additions/new[.][A-Za-z0-9]+$ ]] \
    || { ! still_runs || echo "$name stays as it was: hm could not write into it ($log). To try again: hm update"; return 0; }
  # From here on, Ctrl-C or a closed terminal must not stop it halfway. Ignoring the signal is not enough, because
  # the docker command would still end. So this part is a job with a process group of its own.
  trap '' INT TERM HUP QUIT TTOU
  set -m; change & wait $!
}
still_runs() { [ "$(docker inspect -f '{{.State.Running}}' "$id" 2>/dev/null)" = true ]; }

# Files of acpx that are not in $packages/npm, or are damaged there, come from npm's registry. This needs no npm.
fetch_acpx() {   # [quick]
  local path name v cpu sum mine file sums='' urls='' tries='1 2 3' patience=(timeout 200 curl --connect-timeout 10)
  [ -z "$1" ] || tries=1 patience=(timeout 20 curl --connect-timeout 3)
  case "$(uname -m)" in x86_64) mine=x64 ;; aarch64|arm64) mine=arm64 ;; *) return 1 ;; esac
  while read -r path name v cpu sum; do
    case "$cpu" in any|"$mine") ;; *) continue ;; esac
    file="${name//\//_}-$v.tgz"; acpx_files+=("npm/$file"); sums+="$sum  $file"$'\n'
    urls+="url=\"https://registry.npmjs.org/$name/-/${name##*/}-$v.tgz\""$'\n'"output=\"$file\""$'\n'
  done < <(grep -v '^#' "$here/acpx-packages")
  mkdir -p "$packages/npm" || return 1
  # Ubuntu 26.04 has another sha512sum, which prints names in spite of --status. And its curl never ends with
  # --parallel and --retry if there is no network. So hm tries again by itself, and has a time limit around curl.
  ! (cd "$packages/npm" && sha512sum --check --status <<<"${sums%$'\n'}") >/dev/null 2>&1 || return 0
  ( new="$(mktemp -d "$packages/npm.XXXXXX")" && trap 'rm -rf "$new"' EXIT && cd "$new" || exit
    for _ in $tries; do
      "${patience[@]}" -fsS --parallel -K - <<<"$urls" && sha512sum --check --status <<<"${sums%$'\n'}" \
        && mv -f ./*.tgz "$packages/npm/" && exit
    done
    exit 1 ) >/dev/null 2>&1
}

inside() { docker exec -w / -e "WITHOUT=$without" "$@" 2>>"$log"; }
as_root() { inside -u 0 "$id" "${step[@]}" "$@" </dev/null; }
as_dev() { inside -i "$id" "${step[@]}" "$@" < "$here/additions"; }
change() {   # puts it in place, checks it, and takes out again what does not work. Then it says what happened
  local bad taken='' word titles='' end
  while :; do
    bad=
    if as_root put "$new" && as_dev home && bad="$(as_dev check)" && [ -z "$bad" ] && as_root keep "$version" "$state"; then break; fi
    as_root back; as_dev home-back
    # The next round is without it. Something else can need it, and is then found by the next check.
    if [ -z "$bad" ]; then
      without=everything; as_root keep "$version" failed
      ! still_runs || echo "$name stays as it was: hm could not bring what is new in $version ($log). To try again: hm update"
      return
    fi
    without+=" $bad" taken+=" $bad" state=failed
  done
  # As "hm up" does: logins made before git-login was there. In the background, because it asks the Git servers.
  sync_logins "$id" -d
  end="$name has what is new in hm $version now, without a restart."
  for word in $taken; do titles+="${titles:+; }$(sed -n "s/^$word title //p" "$here/additions")"; done
  [ -z "$titles" ] || end+=" But this did not work there, so hm put back what was there before: $titles. Details: $log"
  [[ "$without" != *acpx* || "$taken" = *acpx* ]] || end+=" Only acpx and the instructions for the agents are missing, because acpx could not be downloaded. To try again: hm update"
  echo "$end"
}
