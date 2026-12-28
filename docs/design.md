# Design

Goals: run several harnesses and accounts side by side, let agents build Docker
images, and keep agents away from the rest of the machine. "Host" means the machine
where `hm` runs, often a VM.

"Inferred" marks a reason worked out from the code rather than recorded when the
decision was made.

## Overview

```text
host:  hm ── docker exec ──► hm-PROJECT          (dev user; harness, git, gh/gt/fj)
                               │  tcp://docker:2376, TLS
                               ▼
                             hm-PROJECT-docker   (rootless dockerd; optional)

project folder            mounted in both, at its host path
hm-accounts               harness logins, shared by all projects but isolated ones
hm-PROJECT_git-auth       Git identity and logins, one project
hm-PROJECT_docker-certs   TLS client certificates (read-only in the project container)
hm-PROJECT_docker-data    images and containers built by agents
```

## One long-running container per project

`compose.yaml` starts a container that runs `sleep infinity`. Every session is a
`docker exec` into it, so several harnesses share one environment. It has all
capabilities dropped, `no-new-privileges`, an optional memory cap and a limit of 2048
processes.

- **Why:** an agent can edit only the project folder, not the home folder. The
  process limit stops one project from exhausting the machine (inferred).
- **No memory cap by default**, at the maintainer's request. A project can then use all
  memory, so set `HM_MEM` and `DOCKER_MEM` where that matters. `none` is passed to
  Compose as 0.
- **Rejected as the default: Docker Sandboxes (`sbx`).** It needs nested
  virtualization, which many VMs lack, and takes a lot of memory per sandbox.
- **Cost:** a container shares the host kernel, so isolation is weaker than a VM.

`hm init` refuses `/` and the home folder, because agents can edit everything in
the project folder.

## Same path inside and outside

The project is mounted at its host path in both containers.

- **Why:** ACP messages contain absolute file paths, which must mean the same to
  the editor and the harness. `docker run -v "$PWD:/app"` is resolved by the
  sidecar, so the path must exist there too.
- **Rejected:** a fixed path such as `/workspace`, which breaks both.

The mounts use `selinux: z` so that both containers can use the folder on SELinux
systems (inferred; not tested on Fedora).

## Isolated projects

`hm init --isolated` is for code the owner does not fully trust. The code is in the
volume `hm-PROJECT_code`, mounted at `/isolated/PROJECT` in both containers, so nested
bind mounts work as usual. Harness logins are in `hm-PROJECT_accounts`.

- **Why a volume:** no host path is mounted, so there is no folder in which the host's
  git, editor or shell could run something an agent left behind.
- **Why separate logins:** untrusted code could read every login in `hm-accounts`.
- **`PROJECT_DIR` is saved empty** and worked out from the name. A host folder with the
  same path never matches, and an older `hm` refuses the project instead of mounting one.
- **Names are not reused.** A normal project cannot take the name of an isolated one
  while its code volume exists, or the reverse, because the Git settings and Docker images
  left in the other volumes would come along.
- `compose.isolated.yaml` relies on Compose replacing a mount with the same target.
  `init-test.sh` checks that both containers have only volumes.
- The mounts use `nocopy`, and `start_project` gives the volume to `dev` first. Otherwise
  Docker makes a new, empty volume belong to root.
- `dev` always has UID 1000 here, like the sidecar's daemon, so nested containers can
  write to the code. Users with another UID get a separate image for this.
- **Not covered:** outbound network, the privileged sidecar, the shared kernel, and
  whatever the project's Git token can reach.

## Tools stage in `/opt/hm`

The `Dockerfile` installs the harnesses, a Node binary and the Git CLIs in a
`tools` stage, then copies `/opt/hm` onto the project's base image.

- **Why:** a project picks its own base without losing its Node or Python. The
  bundled Node is last in `PATH`, so the project's Node wins. The wrappers for
  `qwen` and `claude-agent-acp` call the bundled Node by full path.
- The stage uses Debian 12, older than the bases on purpose: programs compiled
  there also run on newer systems.
- The base must have `apt-get`. The default is `node:24-trixie`, because `fj` needs
  glibc 2.38 or newer and Debian 13 has it.
- `fj` is optional, because Codeberg outages broke builds. Git works without it.
- Harness self-updates are turned off, so versions change only on `hm build`.

## The `dev` user

The final image creates `dev` with the host user's UID and GID (`HM_UID`,
`HM_GID`). Any existing user with that UID is removed first.

- **Why:** files written in the project keep the right owner, and agents are not
  root. There is no `sudo`; extra packages go in the `HM_PACKAGES` setting.

## Named accounts

`harness claude@work` uses `/home/dev/.accounts/claude/work`. Without `@`, the
account is `default`. Each tool is pointed at that folder in its own way:

| Tool | Variable | Command | ACP command |
|---|---|---|---|
| `claude` | `CLAUDE_CONFIG_DIR` | `claude` | `claude-agent-acp` |
| `qwen` | `QWEN_HOME` | `qwen` | `qwen --acp` |
| `agy` | `HOME` | `agy` | `agy acp` |

- **Why:** two accounts of the same tool can run at once, each with its own login,
  settings and history. Antigravity gets a different `HOME` because no config
  folder variable is used for it here.
- Changing `HOME` would hide the Git config, so the image sets
  `GIT_CONFIG_GLOBAL`, and wrappers for `gh`, `gt` and `fj` set `HOME` back to
  `/home/dev`. See the known `gh` bug in `status-and-roadmap.md`.
- The `hm-accounts` volume is shared by all projects except isolated ones, so you log in once (inferred).
  The cost is that every such project can read every harness login. Per-project logins
  for normal projects are on the roadmap.
- Accounts are chosen by `harness`. Typing plain `claude` inside `hm enter` skips
  it and stores the login in the container, where `hm down` deletes it. Use
  `harness claude@work` there.

## Git logins

`/home/dev/.config` is a volume per project (`git-auth`). It holds the commit
identity and all Git logins.

- **Why per project:** an agent should reach only the repositories its project
  needs.
- GitHub uses `gh` as Git's credential helper. Gitea and Forgejo use Git's `store`
  helper for that server, so pushes work even if `gt` or `fj` cannot log in.
- Tokens come from `HM_GIT_TOKEN` or a hidden prompt and travel on stdin.
  **Rejected:** token options, which end up in shell history and process lists.
- `hm init` turns SSH repository addresses into HTTPS, because the container has no
  SSH keys. A port in the SSH address is dropped.
- Cloning happens inside the container, so it uses the project's login.

## Private Docker daemon

`compose.docker.yaml` adds `docker:29-dind-rootless`. The project container reaches
it at `tcp://docker:2376` and starts only once it is healthy. Turn it off with
`--no-docker`.

- **Rejected: mounting the host's Docker socket.** Anyone who can use that socket
  can start a container that mounts `/`, so it gives agents root on the host.
- **Rejected: rootful Docker-in-Docker.** It is privileged and its daemon is root,
  so it has the same problem.
- **Rootless** still needs `privileged: true`, which lifts seccomp, AppArmor and
  mount masks, but the daemon is an ordinary user (UID 1000).
- **TLS** is on because an open TCP port would let anything on the network control
  the daemon (inferred). The certificates are shared through a volume.
- Ports published by an agent appear at `docker:PORT` in the project container, not
  on the host. `HM_PORTS` publishes ports of the project container.

## AppArmor profile

Ubuntu 23.10 and later block user namespaces for ordinary processes, which stops
rootless Docker. The `.deb` installs a profile named `harness-manager` that allows
them. `hm up` adds `compose.apparmor.yaml` when the kernel setting
`apparmor_restrict_unprivileged_userns` is 1, and stops with a message if the
profile file is missing.

- **Rejected:** turning the restriction off for the whole system. The profile
  covers only the sidecar, and protection stays on for everything else.

## ACP over `docker exec`

`hm acp PROJECT HARNESS` runs `docker exec -i`, so the editor talks to the harness on
stdin and stdout.

- **Why:** no port, no extra server and no extra login (inferred).
- **No `-t`:** a TTY changes the byte stream and corrupts the JSON.

## Saved settings

`hm init` writes `KEY=value` lines to `~/.config/harness-manager/PROJECT.env`.

- **Outside the project** so agents cannot change their own limits or image.
- **Parsed, never executed:** `read_config` accepts only the names in `settings`.
  Sourcing the file would turn a bad value into code on the host.
- `HM_MEM` and `DOCKER_MEM` in the environment override the file. For the other
  settings the file wins.
- `HM_PORTS` becomes `PROJECT.ports.yaml` beside it, because Compose cannot build a
  list from one variable (inferred).

`hm up DIR` works without saved settings and uses defaults.

## Image tags

The default base with no extra packages is `harness-manager:latest`. Other
combinations are tagged with the first 12 digits of a SHA-256 of base plus packages, plus
the UID for an isolated project whose owner's UID is not 1000.

- **Why:** projects with the same choices share one image, and different choices
  never overwrite each other.
- The tag does not include the UID or version. The version is a label; `hm up` warns
  if it differs from `hm`. Two host users with different UIDs who share a Docker
  daemon would overwrite each other's image.

## `hm enter`

Opens a shell like `distrobox enter`. Without a name it picks the project whose
folder contains the current one; the deepest match wins. It starts the project if
needed, keeps the same subfolder, returns the command's exit code, and uses a TTY
only when there is one.

- **Different from distrobox:** the home folder is not shared, because that would
  give agents the user's keys and files.
- `hm run` and `hm acp` do not start a stopped project.

## Packaging

A `.deb` puts everything in `/usr/share/harness-manager` and links `/usr/bin/hm`.
Images are built on the user's machine because they depend on its UID, base image and
packages. The `.deb` cannot install Docker from `postinst`, since apt holds its lock
then, so `hm setup` does it. `install.sh` checks a SHA-256 file from the same release:
that catches damaged downloads, not a compromised release.

## Docker group without a new login

`hm setup` adds the user to the `docker` group, but a terminal that is already open
does not get it. So `hm` restarts itself with the group, using `sg`, or `sudo` to the
same user where `sg` is missing (Ubuntu 26.04) or drops the group again when the
user's own group is put back (Debian 13). `sudo` clears the environment, so `join_docker_group`
lists the names of the variables to keep; add new ones there. Never pass values that
way, because the token would show in process lists. The plain `docker` command still
needs a new login.
