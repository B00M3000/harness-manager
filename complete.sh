# What to suggest when you press Tab: "hm __complete LINE" prints one word per line,
# or ":dirs" for folders. Sourced by hm. packaging/completion.bash is the shell's side.
# It has to be quick and silent, so nothing here waits long or reports an error.
project_names() {
  { local f; for f in "$conf_dir"/*.env; do [ ! -f "$f" ] || basename "$f" .env; done
    timeout 2 docker ps -a --filter name='^hm-' --filter label=com.docker.compose.service=agent --format '{{.Names}}' 2>/dev/null | sed 's/^hm-//' || true
  } | sort -u
}
tool_names() {   # PROJECT: the tools, and the accounts used so far if it is running
  printf '%s\n' claude qwen agy
  timeout 2 docker exec "hm-$1" bash -c 'cd ~/.accounts && for d in claude/*/ qwen/*/ agy/*/; do [ ! -d "$d" ] || echo "${d%/}"; done' 2>/dev/null \
    | sed -n 's|/default$||; s|/|@|p' || true
}
suggest() {   # WORDS... after hm; the last one is being typed and may be empty
  local n=$# cmd="$1" prev=''
  if [ "$n" = 1 ]; then sed -n '2,/^set -/s/^# hm \([a-z]*\).*/\1/p' "$here/hm" | sort -u; return; fi
  [ "$n" -lt 3 ] || prev="${*: -2:1}"
  case "$cmd:$n" in
    init:*)
      case "$prev" in
        --image) printf '%s\n' node python go rust java ubuntu ;;
        --git-host) printf '%s\n' github gitea forgejo none ;;
        --memory) echo none ;;
        --repo|--name|--packages|--git-url|--git-name|--git-email|--ports) ;;
        *) printf '%s\n' :dirs; sed -n 's/^  \(-y, \)\{0,1\}\(--[a-z-]*\).*/\2/p' "$here/init.sh" ;;
      esac ;;
    up:2) echo :dirs; project_names ;;
    up:3) echo --no-docker ;;
    build:2|down:2|config:2|accounts:2|auth:2|enter:2|shell:2|run:2|acp:2) project_names ;;
    run:3|acp:3) tool_names "$2" ;;
    auth:3) printf '%s\n' github gitea forgejo ;;
    update:2) printf '%s\n' --check --yes --help ;;
  esac
}
complete_line() {   # LINE up to the cursor, starting with hm
  local -a words; local cur
  read -ra words <<<"$1"; [[ "$1" != *[[:space:]] ]] || words+=("")
  [ "${#words[@]}" -ge 2 ] || return 0
  cur="${words[-1]}"
  # Account names come from inside a container, so only plain words are passed on.
  suggest "${words[@]:1}" | grep -E '^(:dirs|[A-Za-z0-9_@.-]+)$' | while IFS= read -r w; do
    case "$w" in :dirs|"$cur"*) printf '%s\n' "$w" ;; esac
  done
}
