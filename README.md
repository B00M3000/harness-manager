# harness-manager

One container per project with Claude Code, Qwen Code and Antigravity CLI
installed. Run the same tool twice on different accounts, build Docker images
inside, and connect editors over ACP.

## Setup

Needs Debian or Ubuntu. Run `hm` as your normal user, not with sudo.

```bash
curl -fsSL https://raw.githubusercontent.com/B00M3000/harness-manager/main/install.sh | bash
hm init        # asks a few questions, then builds and starts the project
```

The installer checks the download, installs the `.deb` and runs `hm setup`. To do
it by hand, download the `.deb` from the releases page and `sudo apt install` it.

`hm setup` runs the script from get.docker.com if Docker is missing, and adds you
to the `docker` group. That group is equivalent to root access on the machine.

On other distros, clone the repo and link the script instead:
`sudo ln -sf "$PWD/hm" /usr/local/bin/hm`

### Upgrade

Run the install command again, then `hm build`, and `hm up PROJECT` for each
project. Logins, code and Docker images inside projects are kept. `hm up` tells
you if the image is out of date.

## Set up a project

`hm init` asks for a repository to clone, a folder, a base image, extra packages,
a Git login, commit name and email, Docker access, a memory cap and ports. It
shows a summary before changing anything. Clones go to `~/ws/REPO` unless you pick
another folder. Every question is also an option:

```bash
HM_GIT_TOKEN=... hm init ~/ws/app --yes \
  --repo https://git.example.com/me/app --git-host forgejo \
  --image python --packages "ffmpeg" --ports 8000
```

- **Base images:** `node`, `python`, `go`, `rust`, `java`, `ubuntu`, or any
  Debian or Ubuntu based image. The harnesses bring their own Node, so they do
  not replace the one in your image. Projects with the same choices share an image.
- **Git logins:** `gh`, `gt` (Gitea 28+) and `fj` (Forgejo) are installed. A build skips `fj`
  if Codeberg is down. Logins
  are stored per project, and `git push` works from every harness. `fj` needs
  Debian 13, Ubuntu 24.04 or newer in your own base image. Add or change
  one later with `hm auth PROJECT github`, or `hm auth PROJECT forgejo URL`.
- **Tokens:** agents can use whatever login you give the project, so prefer a
  token limited to that repository.
- **Settings** are in `~/.config/harness-manager/PROJECT.env`, outside the project
  so agents cannot edit them. Change them there, then `hm build PROJECT` and
  `hm up PROJECT`.
- **Memory:** no cap unless you set one, so one project can use all of the machine's
  memory. `--memory 8g` caps the project and its Docker daemon at 8g each. Projects
  made before 0.2.1 keep their saved `8g`: set `HM_MEM=none` and `DOCKER_MEM=none` in
  `PROJECT.env`, then run `hm up PROJECT`.

`hm up DIR` still works without `init` and uses the defaults.

### Isolated projects

For code you do not fully trust, keep it off this machine's folders:

```bash
hm init --isolated --no-docker --repo https://github.com/someone/something
```

The code lives in the Docker volume `hm-NAME_code`, at `/isolated/NAME` in the
container. Nothing from this machine's filesystem is mounted, and the project has
its own harness logins, so you log in again there. `hm init` also asks about this
if you give no folder. All other commands work by name, such as `hm enter NAME`.

- **Edit:** use `hm enter NAME`, or attach an editor to the container `hm-NAME`
  (not tested). VS Code shares your Git logins and SSH agent with containers it
  attaches to, which defeats the purpose. ACP entries in an editor that opens
  folders on this machine do not fit, because the code is not there.
- **Get changes out:** push with git from inside, or copy with
  `docker cp hm-NAME:/isolated/NAME COPY` while the container exists. The copy is still
  untrusted: do not run its code, or `git` in it, on this machine.
- **Keep or delete:** `hm down` keeps the code. Deleting the volume deletes unpushed
  work, and so does `docker volume prune -a` while the project is down. To remove
  everything, run `hm down NAME`, delete the volumes that `docker volume ls` lists as
  `hm-NAME_...`, and delete the settings file.

This lowers the risk; it does not remove it:

- The network is open. The code can reach the internet, your local network, and
  services on this machine that listen on the network.
- It can use the Git login you give the project and everything that token can reach,
  and any harness login you make there. Use a token for one repository, or none.
- There is no memory cap by default. Add `--memory 8g` or similar.
- The Docker sidecar is still a privileged container, so use `--no-docker` unless the
  project needs Docker. Even without it, containers share this machine's kernel. For
  code you expect to be hostile, use a separate VM.

## Use

```bash
hm run myproject claude@personal
hm run myproject claude@work
hm run myproject qwen
hm run myproject agy
hm accounts myproject     # accounts used so far
hm enter myproject        # a shell inside, like distrobox enter
hm down myproject         # remove containers; code, logins and images stay
```

Inside a project folder, plain `hm enter` finds the project, starts it if needed
and keeps you in the same subfolder. Run one command with
`hm enter -- npm test`. Unlike distrobox, your home folder is not shared: only the
project folder is.

The name after `@` is up to you. Each account keeps its own login, settings and
history, and asks you to log in the first time.

Give agents that work at the same time separate git worktrees, or they will
overwrite each other's edits.

## Docker inside

`hm up` also starts a private rootless Docker daemon for the project. The
VM's own Docker socket is never mounted. Ports published by an agent are
reachable from the project container at `docker:PORT`. Skip the daemon with
`hm up DIR --no-docker`.

## Editors

`zed-settings.json` has example ACP entries for Zed. Replace `myproject`.

## Settings

| Variable | Default | Effect |
|---|---|---|
| `HM_MEM` | `none` | Memory cap for the agent container, such as `8g` |
| `DOCKER_MEM` | `none` | Memory cap for the Docker daemon and its containers |

## Limits

- All projects except [isolated ones](#isolated-projects) share the `hm-accounts`
  volume, so code in one container can read every saved harness login. Do not use a
  normal project for code you do not trust.
- The Docker sidecar needs `privileged: true`, although its daemon is not root.
- The sidecar runs as UID 1000. With another UID, inner containers may not be
  able to write to the project folder.
- An agent can edit the project's `.git/hooks` and `.git/config`. Running `git`
  on the host afterwards could run what it put there, so use git from
  `hm enter` on projects where agents work unattended.

Contributors and coding agents: start with [AGENTS.md](AGENTS.md).

## Release

Versions follow [semantic versioning](https://semver.org).

1. Change the tool versions in `Dockerfile` if needed. Antigravity and `gh` have
   no pinned version; each build takes the latest.
2. List the changes under `## Unreleased` in `CHANGELOG.md`, commit and push.
3. Run `packaging/release.sh patch`, `minor` or `major`.

GitHub Actions builds the image, tests it, and publishes the `.deb`. To build the
package locally, run `packaging/build-deb.sh`.
