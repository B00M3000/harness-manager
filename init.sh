# Sourced by hm. "hm init" asks for anything not given as an option.
init_help() {
  cat <<'H'
hm init [DIR] [options]
hm init --isolated [options]

Asks step by step. Anything you pass as an option is not asked. With --yes it
asks nothing and uses defaults.

  --isolated          for code you do not fully trust: keep it in a Docker volume,
                      mount nothing from this machine, and share no harness
                      logins with other projects. Takes no DIR
  --repo URL          clone this repository into the project. Without DIR, the
                      folder is ~/ws/REPO
  --name NAME         project name (default: folder name, or repository
                      name with --isolated)
  --image IMAGE       node, python, go, rust, java, ubuntu, or any Debian or
                      Ubuntu based image (default: node)
  --packages "A B"    extra apt packages
  --git-host HOST     github, gitea, forgejo or none
  --git-url URL       server address for gitea or forgejo
  --git-name NAME     commit author name  (default: from your git config)
  --git-email EMAIL   commit author email (default: from your git config)
  --memory SIZE       memory cap, such as 8g, for the project container and
                      again for its Docker daemon; or none (default: none)
  --ports "P P"       ports to open: 3000 (this machine only), or any Docker
                      form such as 0.0.0.0:3000:3000
  --no-docker         no private Docker daemon
  -y, --yes           do not ask anything

Tokens are never options, because those end up in shell history. For --yes,
put the token in the HM_GIT_TOKEN environment variable.

The code of an isolated project is in the volume hm-NAME_code, at /isolated/NAME in
the container. "hm down" keeps it. Deleting the volume deletes unpushed work. The
network stays open, and the private Docker daemon needs a privileged container, so
add --no-docker unless the project needs it.
H
}
preset_image() {
  case "$1" in
    node) echo node:24-trixie ;;
    python) echo python:3.14-trixie ;;
    go) echo golang:1-trixie ;;
    rust) echo rust:1-trixie ;;
    java) echo eclipse-temurin:21-jdk ;;
    ubuntu) echo ubuntu:24.04 ;;
    *) echo "$1" ;;
  esac
}
ask() {      # VAR "Question" [default]
  local reply; read -rp "$2${3:+ [$3]}: " reply || die "Cancelled."
  printf -v "$1" '%s' "${reply:-${3:-}}"
}
yes_no() {   # "Question" y|n
  local reply; read -rp "$1 [$([ "$2" = y ] && echo Y/n || echo y/N)]: " reply || die "Cancelled."
  case "${reply:-$2}" in [Yy]*) return 0 ;; *) return 1 ;; esac
}
menu() {     # VAR "Question" "value|label"...  (first is the default)
  local var="$1" i=1 reply item; echo "$2"; shift 2
  for item in "$@"; do printf '  %d) %s\n' "$i" "${item#*|}"; i=$((i + 1)); done
  while :; do
    read -rp "Choose [1]: " reply || die "Cancelled."
    reply="${reply:-1}"
    [[ "$reply" =~ ^[0-9]+$ ]] && [ "$reply" -ge 1 ] && [ "$reply" -le $# ] && break
    echo "Enter a number from 1 to $#."
  done
  item="${!reply}"; printf -v "$var" '%s' "${item%%|*}"
}
# SSH addresses become HTTPS: the container has no SSH keys, only gh/gitea logins.
https_url() {
  local u="$1"
  if [[ "$u" =~ ^ssh://([^@/]+@)?([^/:]+)(:[0-9]+)?/(.+)$ ]]; then u="https://${BASH_REMATCH[2]}/${BASH_REMATCH[4]}"
  elif [[ "$u" =~ ^[A-Za-z0-9_-]+@([^:/]+):(.+)$ ]]; then u="https://${BASH_REMATCH[1]}/${BASH_REMATCH[2]}"; fi
  echo "$u"
}

hm_init() {
  local dir= repo= name= image= packages= host= server= gname= gemail= mem= ports= docker= yes= isolated=
  local s_repo= s_pack= s_ports=
  while [ $# -gt 0 ]; do
    case "$1" in
      -h|--help) init_help; exit 0 ;;
      -y|--yes) yes=1 ;;
      --no-docker) docker=0 ;;
      --isolated) isolated=1 ;;
      --repo|--name|--image|--packages|--git-host|--git-url|--git-name|--git-email|--memory|--ports)
        [ $# -ge 2 ] || die "$1 needs a value"
        case "$1" in
          --repo) repo="$2"; s_repo=1 ;;      --name) name="$2" ;;
          --image) image="$2" ;;              --packages) packages="$2"; s_pack=1 ;;
          --git-host) host="$2" ;;            --git-url) server="$2" ;;
          --git-name) gname="$2" ;;           --git-email) gemail="$2" ;;
          --memory) mem="$2" ;;               --ports) ports="$2"; s_ports=1 ;;
        esac; shift ;;
      -*) die "Unknown option $1. See: hm init --help" ;;
      *) [ -z "$dir" ] || die "Give only one folder."; dir="$1" ;;
    esac
    shift
  done
  [ -z "$isolated" ] || [ -z "$dir" ] \
    || die "--isolated keeps the code in a Docker volume, not in a folder. Leave out $dir, or leave out --isolated."
  not_root; need_docker
  [ -n "$yes" ] || [ -t 0 ] || die "No terminal to ask questions on. Add --yes and pass options."
  local def_name def_email; def_name="$(git config --global user.name 2>/dev/null || true)"
  def_email="$(git config --global user.email 2>/dev/null || true)"

  # --- questions
  [ -n "$yes" ] || [ -n "$s_repo" ] || ask repo "Repository to clone (blank for none)"
  local clean; clean="$(https_url "$repo")"
  [ "$clean" = "$repo" ] || echo "Using $clean, because the container has no SSH keys."
  repo="$clean"
  [ -z "$repo" ] || [[ "$repo" =~ ^https?://[^@[:space:]]+$ ]] || die "Use an https:// repository address without a login in it."
  if [ -z "$isolated$dir$yes" ] && yes_no "Isolate it from this machine (for code you do not fully trust)?" n; then isolated=1; fi
  if [ -n "$isolated" ]; then
    if [ -z "$name" ]; then
      [ -z "$repo" ] || name="$(slug "$(basename "${repo%/}" .git)")"
      [ -n "$yes" ] || ask name "Project name" "$name"
      [ -n "$name" ] || die "--isolated needs --name or --repo."
    fi
    dir="/isolated/$name"
  else
    if [ -z "$dir" ]; then
      local def="$PWD"; [ -z "$repo" ] || def="$HOME/ws/$(basename "${repo%/}" .git)"
      if [ -n "$yes" ]; then dir="$def"; else ask dir "Project folder" "$def"; fi
    fi
    dir="${dir/#\~/$HOME}"; dir="$(realpath -m "$dir")"
    case "$dir" in /|"$HOME") die "Pick a project folder, not $dir: agents can edit everything in it." ;; esac
    [[ "$dir" != *[$'\n\t:"$\\']* ]] || die "The folder path has a character Docker cannot mount."
    name="${name:-$(slug "$dir")}"
  fi
  [[ "$name" =~ ^[a-z0-9][a-z0-9_-]*$ ]] || die "Bad project name '$name': use a-z, 0-9, - and _ (or pass --name)."
  local had; had="$(sed -n 's/^PROJECT_DIR=//p' "$conf_dir/$name.env" 2>/dev/null || true)"
  if [ -n "$isolated" ]; then
    if grep -qx HM_ISOLATED=1 "$conf_dir/$name.env" 2>/dev/null; then had=
    # A code volume without settings was isolated before, so it can be picked up again.
    elif [ -z "$had" ] && has_volume "hm-${name}_git-auth" && ! has_volume "hm-${name}_code"; then
      die "An earlier project '$name' left its Git login in the volume hm-${name}_git-auth. Pass a different --name."
    fi
  elif grep -qx HM_ISOLATED=1 "$conf_dir/$name.env" 2>/dev/null || has_volume "hm-${name}_code"; then
    die "'$name' is an isolated project. Pass a different --name."
  fi
  [ -z "$had" ] || { [ -z "$isolated" ] && [ "$had" = "$dir" ]; } || die "Project '$name' already exists for $had. Pass a different --name."
  [ -n "$isolated" ] || [ -z "$repo" ] || [ -z "$(ls -A "$dir" 2>/dev/null)" ] || die "$dir is not empty, so $repo cannot be cloned there."

  if [ -z "$image" ] && [ -z "$yes" ]; then
    menu image "Base image:" "node|Node 24" "python|Python 3.14" "go|Go" "rust|Rust" "java|Java 21" \
      "ubuntu|Plain Ubuntu 24.04" "custom|Your own (Debian or Ubuntu based)"
    if [ "$image" = custom ]; then ask image "Image name"; [ -n "$image" ] || die "No image given."; fi
  fi
  image="$(preset_image "${image:-node}")"
  [[ "$image" =~ ^[A-Za-z0-9][A-Za-z0-9._/:@-]*$ ]] || die "Bad image name '$image'."
  [ -n "$yes" ] || [ -n "$s_pack" ] || ask packages "Extra apt packages (blank for none)"
  local p; for p in $packages; do [[ "$p" =~ ^[a-z0-9][a-z0-9+.-]*$ ]] || die "Bad package name '$p'."; done

  if [ -z "$host" ]; then
    case "$repo" in
      https://github.com/*) if [ -n "$yes" ]; then host=none; [ -z "${HM_GIT_TOKEN:-}" ] || host=github
                            elif yes_no "Log in to GitHub?" y; then host=github; else host=none; fi ;;
      *) if [ -n "$yes" ]; then host=none; else
           menu host "Log in to a Git server?" "none|No" "github|GitHub" "gitea|Gitea" "forgejo|Forgejo"; fi ;;
    esac
  fi
  case "$host" in github|gitea|forgejo|none) ;; *) die "--git-host must be github, gitea, forgejo or none." ;; esac
  if [[ "$host" = gitea || "$host" = forgejo ]] && [ -z "$server" ]; then
    local guess=; [[ "$repo" =~ ^(https?://[^/]+)/ ]] && guess="${BASH_REMATCH[1]}"
    if [ -n "$yes" ]; then server="$guess"; else ask server "Server address" "$guess"; fi
    [ -n "$server" ] || die "$host needs --git-url."
  fi
  [ -z "$yes" ] || [ "$host" = none ] || [ -n "${HM_GIT_TOKEN:-}" ] || die "With --yes, put the $host token in HM_GIT_TOKEN."
  if [ -n "$yes" ]; then gname="${gname:-$def_name}"; gemail="${gemail:-$def_email}"; else
    [ -n "$gname" ] || ask gname "Commit author name" "$def_name"
    [ -n "$gemail" ] || ask gemail "Commit author email" "$def_email"
    local q="(private daemon)" d=y
    [ -z "$isolated" ] || { q="(adds a privileged container, so better not for untrusted code)"; d=n; }
    [ -n "$docker" ] || { if yes_no "Let agents build and run Docker images $q?" $d; then docker=1; else docker=0; fi; }
    [ -n "$mem" ] || ask mem "Memory cap, such as 8g (blank for none)"
    [ -n "$s_ports" ] || ask ports "Ports to open, such as 3000 (blank for none)"
  fi
  mem="${mem:-none}"; docker="${docker:-1}"
  [[ "$mem" =~ ^([0-9]+[mg]|none)$ ]] || die "Memory must look like 8g or 512m, or be none."
  local list=; for p in $ports; do
    [[ "$p" =~ ^[0-9.:-]+(/(tcp|udp))?$ ]] || die "Bad port '$p'."
    [[ "$p" == *:* ]] || p="127.0.0.1:$p:$p"
    list="${list:+$list }$p"
  done

  local where="$dir"
  [ -z "$isolated" ] || where="Docker volume hm-${name}_code, at $dir in the container"
  cat <<S

  Project    $name
  $([ -n "$isolated" ] && echo "Code  " || echo Folder)     $where
  Clone      ${repo:-nothing}
  Image      $image${packages:+ plus $packages}
  Git login  $host${server:+ ($server)}
  Commits    ${gname:-not set} <${gemail:-not set}>
  Docker     $([ "$docker" = 1 ] && echo yes || echo no)
  Memory     $([ "$mem" = none ] && echo "no cap" || echo "$mem cap")
  Ports      ${list:-none}

S
  [ -z "$isolated" ] || cat <<S
Isolated: no folder of this machine is mounted, and harness logins are its own.
"hm down" keeps the code. Deleting the volume deletes any work you have not pushed.
The network stays open, including your local network.

S
  [ -n "$yes" ] || yes_no "Create it?" y || die "Nothing was changed."

  # --- actions
  [ -n "$isolated" ] || mkdir -p "$dir"
  PROJECT_NAME="$name" PROJECT_DIR="$dir" HM_BASE_IMAGE="$image" HM_PACKAGES="$packages"
  HM_MEM="$mem" DOCKER_MEM="$mem" HM_DOCKER="$docker" HM_PORTS="$list" HM_ISOLATED="${isolated:-0}"
  finish_settings; save_config "$name"
  [ "$(image_version || true)" = "$version" ] || build_image
  start_project "$name"
  [ -z "$gname" ] || in_project git config --global user.name "$gname"
  [ -z "$gemail" ] || in_project git config --global user.email "$gemail"
  case "$host" in github) auth_github ;; gitea|forgejo) auth_server "$host" "$server" ;; esac
  if [ -n "$repo" ]; then
    [ -z "$isolated" ] || in_project sh -c '[ -z "$(ls -A)" ]' || die "The volume hm-${name}_code already has files, so nothing was cloned."
    in_project git clone "$repo" .
  fi
  cat <<S

$name is ready.
  hm run $name claude          (or qwen, agy; add @work for another account)
  hm enter $name               (a shell, like distrobox)
S
  [ -z "$isolated" ] || echo "The code is only in the volume hm-${name}_code. Push it, or copy it out: docker cp hm-$name:$dir COPY"
}
