#!/bin/sh
# Prepares a new project container, as root: packages, the user "dev", links to the shared tools.
#   docker exec -u 0 -w / CONTAINER /opt/hm/setup.sh
# From the environment, all optional:
#   HM_DEV_UID    user and group ID of dev (1000)
#   HM_SUDO=0     dev gets no sudo
#   HM_PACKAGES   more packages, separated by spaces
# It can run again at any time, also in a project that is in use: it adds what is missing and keeps
# the rest. boot.sh waits until it has made /var/lib/hm/ready.
if [ -z "${BASH_VERSION:-}" ] || [ -o posix ]; then     # this is still "sh", whatever that is here
  unset POSIXLY_CORRECT
  if command -v bash >/dev/null; then exec bash "$0" "$@"; fi
  echo "This image has no Bash, apt-get or dnf. Use an image based on Debian, Ubuntu or Fedora." >&2; exit 1
fi
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"     # the version itself: the link can change while this runs
. "$here/boot.sh"     # only for manual_packages and the paths
etc=/etc bin=/usr/local/bin plugins=/usr/local/libexec/docker/cli-plugins isolated=/isolated
export DEBIAN_FRONTEND=noninteractive
failed=()             # packages that could not be installed

say() { echo "$*" >&2; }
die() { say "$*"; exit 1; }
finished() { [ -e "$state/ready" ]; }

# --- packages

apt_packages=(sudo git git-lfs nano curl jq ripgrep less procps iptables python3 python3-venv
  build-essential openssh-client ca-certificates tmux)
# Fedora's image is smaller, so more is spelled out. libssl is for fj.
dnf_packages=(sudo git git-lfs nano curl jq ripgrep less procps-ng iptables-nft python3
  gcc gcc-c++ make patch openssh-clients ca-certificates tmux 'libssl.so.3()(64bit)'
  shadow-utils util-linux findutils diffutils which tar gzip xz)

quietly() {   # COMMAND...: shows its output only if it fails
  local out
  out="$("$@" 2>&1 </dev/null)" || { tail -n 15 <<<"$out" >&2; return 1; }
}
have() {
  case $manager in
    apt) dpkg-query -W -f '${db:Status-Status}\n' "$1" 2>/dev/null | grep -x installed >/dev/null ;;
    dnf) rpm -q --whatprovides "$1" >/dev/null 2>&1 ;;
  esac
}
get() {
  case $manager in
    apt) quietly apt-get install -y -qq --no-install-recommends -o Acquire::Retries=3 \
           -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold "$@" ;;
    dnf) quietly dnf install -y -q --setopt=install_weak_deps=False "$@" ;;
  esac
}
install_packages() {   # PACKAGE...
  local p missing=()
  for p in "$@"; do have "$p" || missing+=("$p"); done
  [ ${#missing[@]} -gt 0 ] || return 0
  say "Installing ${#missing[@]} packages: ${missing[*]}"
  if [ "$manager" = apt ]; then
    quietly apt-get update -qq -o Acquire::Retries=3 || say "Could not refresh all package lists. Trying with what is there."
  fi
  if get "${missing[@]}"; then return 0; fi
  # One bad name makes the whole list fail, and must not cost the project the others.
  say "That did not work for all of them together, so one at a time:"
  for p in "${missing[@]}"; do get "$p" || failed+=("$p"); done
}

base_packages() {
  local c
  if command -v apt-get >/dev/null; then manager=apt; install_packages "${apt_packages[@]}"
  elif command -v dnf >/dev/null; then manager=dnf; install_packages "${dnf_packages[@]}"
  else die "This image has neither apt-get nor dnf. Use an image based on Debian, Ubuntu or Fedora."; fi
  for c in /usr/bin/python3 git sudo useradd setpriv; do
    command -v "$c" >/dev/null || die "Could not install $c, which hm needs. Check the network, then try again."
  done
  # So that boot.sh can tell what was added later. Before HM_PACKAGES, and never again.
  [ -e "$state/packages.base" ] || { manual_packages > "$state/packages.new"; mv "$state/packages.new" "$state/packages.base"; }
}

more_packages() {
  local packages; read -ra packages <<<"${HM_PACKAGES:-}"
  failed=()
  [ ${#packages[@]} = 0 ] || install_packages "${packages[@]}"
  rm -f "$state/packages.missing"
  [ ${#failed[@]} = 0 ] || printf '%s\n' "${failed[@]}" > "$state/packages.missing"
  if [ "$manager" = apt ]; then apt-get clean; else dnf clean packages >/dev/null 2>&1 || true; fi
}

# --- the user

make_user() {
  local uid="${HM_DEV_UID:-1000}" old
  [[ "$uid" =~ ^[1-9][0-9]*$ ]] || die "HM_DEV_UID must be a number."
  # Never in a finished project: tools are running as dev, and own all the files.
  if ! finished && [ "$(id -u dev 2>/dev/null)" != "$uid" ]; then
    # Many images come with a user that has this ID, such as "node" or "ubuntu".
    while old="$(getent passwd "$uid" | cut -d: -f1 | head -n 1)" && [ -n "$old" ]; do
      userdel "$old" || die "Could not remove the image's user '$old', which has the ID hm needs."
    done
    old="$(getent group "$uid" | cut -d: -f1 | head -n 1)" || true
    [ -z "$old" ] || [ "$old" = dev ] || groupdel "$old" || true     # -o below copes if it stays
    if getent group dev >/dev/null; then groupmod -o -g "$uid" dev; else groupadd -o -g "$uid" dev; fi
    if id dev >/dev/null 2>&1; then usermod -o -u "$uid" -g dev -d "$home" -s /bin/bash dev
    else useradd -o -u "$uid" -g dev -M -d "$home" -s /bin/bash dev; fi
  fi
  getent group docker >/dev/null || groupadd -r docker
  id -nG dev | tr ' ' '\n' | grep -x docker >/dev/null || usermod -aG docker dev

  if [ "${HM_SUDO:-}" = 0 ]; then rm -f "$etc/sudoers.d/hm"
  elif ! finished; then
    mkdir -p "$etc/sudoers.d"
    echo 'dev ALL=(ALL:ALL) NOPASSWD: ALL' > "$etc/sudoers.d/hm"; chmod 440 "$etc/sudoers.d/hm"
  fi
}

# New volumes belong to root. Never with -R: a home folder is large, and holds other mounts.
give_dev() { [ -L "$1" ] || [ "$(stat -c %u "$1")" != 0 ] || chown dev:dev "$1"; }

make_home() {
  local d
  mkdir -p "$home"; give_dev "$home"
  # As dev, because a container that is made again gets the old home folder. An agent can have put
  # links in it, and root must not follow those.
  as_dev bash -c "set -e; $(declare -f fill_home); fill_home \"\$@\"" bash "$home" "$etc/skel"
  # Volumes of an isolated project: its accounts and its code.
  for d in "$home/.accounts" "$isolated"/*/; do [ ! -d "$d" ] || give_dev "${d%/}"; done
}
fill_home() {   # HOME SKEL
  local f
  cd "$1"
  for f in "$2"/.[!.]*; do
    if [ -e "$f" ] && [ ! -e "${f##*/}" ]; then cp -r "$f" .; fi
  done
  mkdir -p .hm/notes/claude .local/bin .config/git
  [ -d .accounts ] || mkdir -m 700 .accounts
  # How to give other agents work, for Qwen. The others: agent_skills below, and launch.
  [ -e .agents/skills/hm-agents ] || { mkdir -p .agents/skills && ln -sfn /opt/hm/skills/hm-agents .agents/skills/hm-agents; }
  # git writes to this file when it exists. Antigravity has another HOME and is pointed to it.
  [ -e .gitconfig ] || [ -e .config/git/config ] || : > .config/git/config
  # One line that never has to change. At the end, so that the prompt is not replaced.
  grep -q /etc/profile.d/hm.sh .bashrc 2>/dev/null \
    || echo '[ ! -r /etc/profile.d/hm.sh ] || . /etc/profile.d/hm.sh   # from hm: PATH and prompt' >> .bashrc
}

# --- shells and tools

write_profile() {
  local d list=()
  mkdir -p "$etc/profile.d"
  # A login shell drops the image's own PATH, such as /usr/local/go/bin. Put it back.
  IFS=: read -ra list <<<"$PATH"
  {
    echo '# Written by setup.sh of hm, which replaces it when it runs again.'
    echo 'for hm_dir in \'
    for ((d = ${#list[@]} - 1; d >= 0; d--)); do
      if [[ "${list[d]}" =~ ^/[A-Za-z0-9._/+-]+$ ]]; then echo "  ${list[d]} \\"; fi
    done
    cat <<'P'
  /home/dev/go/bin /home/dev/.cargo/bin /home/dev/.local/bin
do
  case ":$PATH:" in *":$hm_dir:"*) ;; *) PATH="$hm_dir:$PATH" ;; esac
done
unset hm_dir
export PATH
# The host name is the project's name.
if [ -n "${BASH_VERSION:-}" ] && [ -n "${PS1:-}" ]; then
  PS1='\[\e[1;36m\][\h]\[\e[0m\] \w \$ '
  [ ! -r /opt/hm/acpx-completion.bash ] || . /opt/hm/acpx-completion.bash
fi
P
  } > "$etc/profile.d/hm.sh"
}

link() {   # NAME TARGET. A program of the image's own wins.
  local now; now="$(type -P "$1")" || true
  [ -z "$now" ] || [[ "$(readlink "$now")" == /opt/hm* ]] || return 0
  ln -sfn "$2" "$bin/$1"
}
new_glibc() {   # glibc 2.39 or newer
  local v; v="$(getconf GNU_LIBC_VERSION 2>/dev/null)" || return 0
  [ "$(printf '%s\n' 2.39 "${v##* }" | sort -V | sed -n 1p)" = 2.39 ]
}
link_tools() {
  local t
  for t in claude qwen agy gh gt; do link "$t" /opt/hm/launch; done
  link acpx /opt/hm/acpx
  link hm-msg /opt/hm/hm-msg
  # Without the link, what looks for fj does not find one that cannot start.
  if new_glibc; then link fj /opt/hm/launch
  else say "fj is left out: it needs glibc 2.39 or newer, as in Debian 13 or Ubuntu 24.04. Git works without it."; fi
  link docker "$tools/docker/current/bin/docker"
  [ -e "$plugins" ] || [ -L "$plugins" ] || { mkdir -p "${plugins%/*}"; ln -s "$tools/docker/current/cli-plugins" "$plugins"; }
  # npm and npx start whatever is called "node", so that comes along.
  for t in node npm npx; do link "$t" "$tools/node/current/bin/$t"; done
}

git_helper() {   # git also finds logins that were made with gh, gt or fj themselves
  git config --system --get-all credential.helper | grep -xF /opt/hm/git-login >/dev/null \
    || git config --system --add credential.helper /opt/hm/git-login
}

claude_settings() {   # one folder for what Claude remembers about the project, whatever the account
  mkdir -p "$etc/claude-code"
  /usr/bin/python3 -I - "$etc/claude-code/managed-settings.json" <<'P'
import json, os, sys
path = sys.argv[1]
try:
    with open(path) as f:
        settings = json.load(f)
except FileNotFoundError:
    settings = {}
except ValueError:
    print(f"{path} from the image is not valid JSON, so it stays as it is.", file=sys.stderr)
    sys.exit()
if "autoMemoryDirectory" not in settings:
    settings["autoMemoryDirectory"] = "/home/dev/.hm/notes/claude"
    with open(path + ".new", "w") as f:
        json.dump(settings, f, indent=2)
    os.chmod(path + ".new", 0o644)
    os.replace(path + ".new", path)
P
}

agent_skills() {   # where Claude looks, whatever the account
  local d="$etc/claude-code/.claude/skills"
  mkdir -p "$d"
  [ -e "$d/hm-agents" ] || ln -sfn /opt/hm/skills/hm-agents "$d/hm-agents"
}

setup() {
  [ "$(id -u)" = 0 ] || die "setup.sh has to run as root."
  mkdir -p "$state"
  base_packages
  make_user
  make_home
  write_profile
  link_tools
  git_helper
  claude_settings
  agent_skills
  [ ${#failed[@]} = 0 ] || say "Not installed: ${failed[*]}. The project works without them."
  more_packages
  [ ${#failed[@]} = 0 ] || say "Not installed: ${failed[*]}. The project works without them. To try again inside it: sudo $manager install NAME"
  : > "$state/ready"
}

[ "${BASH_SOURCE[0]}" != "$0" ] || setup
