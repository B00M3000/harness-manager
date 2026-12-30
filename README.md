# harness-manager

One container per project with Claude Code, Qwen Code and Antigravity CLI
installed. Run the same tool twice on different accounts, build Docker images
inside, and connect editors over ACP.

**[Quick start](docs/quickstart.md)**: from nothing to a working agent.
**[Cheat sheet](docs/cheatsheet.md)**: every command on one page.

## Setup

Supported systems: **Ubuntu** 24.04 and 26.04, and **Fedora** 44 and 45, with SELinux on.
Nothing else is supported, including Fedora's Atomic editions. Debian may work with the
`.deb`, but that is not promised. Run `hm` as your normal user, not with sudo.

```bash
curl -fsSL https://raw.githubusercontent.com/B00M3000/harness-manager/main/install.sh | bash
hm init        # asks a few questions, then builds and starts the project
```

The installer checks the download, installs the `.deb` on Ubuntu or the `.rpm` on Fedora,
and runs `hm setup`. To do it by hand, download the package from the releases page, install
it with `sudo apt install ./FILE` or `sudo dnf install ./FILE`, then run `hm setup`.
To go back to an older version, put `HM_INSTALL_VERSION=1.2.3` before `bash` in the command
above. Releases up to 0.2.5 have no `.rpm`.

`hm setup` runs the script from get.docker.com if Docker is missing, and adds you
to the `docker` group. That group is equivalent to root access on the machine.

On Fedora, leave SELinux on. Docker from get.docker.com does not use it for containers,
and `hm` does not change that. Fedora's own Docker does: before you install `hm`, run
`sudo dnf install moby-engine docker-compose docker-buildx`. Then an agent cannot read a
file that you *moved* into the project, only copied ones. To correct that, run
`chcon -R --reference=. .` in the project folder, or `hm down` and `hm up`. `hm`
refuses your home folder as a project, and here Docker would also change the SELinux label of
everything in it.

### Upgrade

```bash
hm update           # shows what is new, asks, then installs it
hm update --check   # only looks
```

Use `hm update` for every upgrade of the package. Before installing, it asks the new
version what it would change in your projects, and stops if something is in the way. If a
new version stores things differently, this command converts your projects, and says first
what is kept and what is not.

Versions before 0.2.2 do not have it: run the install command once more instead.
Projects, code and logins from 0.1.0 and later work as they are.

At the end, `hm update` puts what is new in `hm` into every running project, also one that 0.2.2 made: `acpx`, `hm-msg`, the
model refresh for Qwen, Git logins made with `gh`, `gt` or `fj`, the higher process limit, and what comes later. **Nothing is restarted.** Agents that are running
go on with what they started with, and new ones get the new things. `hm` checks each of them in the project, and takes out again
what does not work there. A stopped project gets it when you start it, and `hm enter`, `hm run` and `hm acp` look
too. `acpx` is downloaded once, about 13 MB from npm; without network the rest comes and `hm update` tries it again.

What cannot come this way is newer coding tools and a newer base image. They need two more commands:

```bash
hm build            # once, for all projects
hm up PROJECT       # once for each project
```

In a terminal, `hm up` asks first. It then restarts the project and **ends agents that are running in it**. Logins,
code and Docker images inside it are kept. `hm init` can build that image too, because projects with the
same base image and packages share it.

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
- **Git logins:** log in during `hm init`, later with `hm auth PROJECT github` or
  `hm auth PROJECT forgejo URL`, or inside the project with `gh auth login`,
  `gt auth login` or `fj --host URL auth add-token`. After any of these, `git` can clone,
  fetch and push from every harness. SSH addresses work too: Git sends them over HTTPS,
  because the container has no SSH keys. When a server does not accept a login any more, Git says which `hm auth` to run. Logins are stored per project. If a project has its
  own SSH key, undo that inside it with
  `git config --global --remove-section url.https://github.com/`. It stays undone until
  the next `hm auth` for that server.
- **Git tools:** `gh`, `gt` (Gitea 28+) and `fj` (Forgejo) are installed. A build skips `fj`
  if Codeberg is down. `fj` needs Debian 13, Ubuntu 24.04 or newer in your own base image.
- **Tokens:** agents can use whatever login you give the project, so prefer a
  token limited to that repository.
- **Settings** are in `~/.config/harness-manager/PROJECT.env`, outside the project
  so agents cannot edit them. Change them there, then `hm build PROJECT` and
  `hm up PROJECT`. If the project is running, new settings need a restart, which **ends agents that are running in it**.
  `hm up` asks before it does that. Without a terminal it does not ask, but says so.
- **Memory:** no cap unless you set one, so one project can use all of the machine's
  memory. `--memory 8g` caps the project and its Docker daemon at 8g each. Projects
  made before 0.2.1 keep their saved `8g`: set `HM_MEM=none` and `DOCKER_MEM=none` in
  `PROJECT.env`, then run `hm up PROJECT`. More memory without a restart: see
  [Long work](docs/cheatsheet.md#long-work).

`hm up DIR` still works without `init` and uses the defaults. Neither takes your home folder or
`/` as a project. If you have one there from before 0.2.6, `hm up` says how to move it.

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

**Claude Code deletes conversations that nobody used for 30 days**, in all projects of that account, some minutes
after you start it, and does not say so. To keep them for a year, put `"cleanupPeriodDays": 365` in
`/home/dev/.accounts/claude/NAME/settings.json`, inside any project. The [cheat sheet](docs/cheatsheet.md#long-work) has
more for work that takes days: a restart, an update of Docker, more memory, another account.

Qwen Code asks your own server for its models only when you log in. So `hm` asks again each
time Qwen starts, in the background, and adds new ones to that account. Open `/model`
after a few seconds. Models you set up yourself are never changed. See
[how it works](docs/design.md#new-models-for-qwen-code).

Give agents that work at the same time separate git worktrees, or they will
overwrite each other's edits.

## Agents that work together

Any of the three can give work to any other, under any account. Just say so:

> Ask qwen to review the last commit, then fix what it finds.

The agent uses the `acpx` command inside the project. It keeps the conversation with its
worker, so it can ask follow-up questions, and conversations survive `hm down` and
`hm up`. Workers are named `claude`, `qwen` and `agy`, or `claude-work` for another account.
A name without an account means the `default` one, whoever asks.

- A worker may change files only if the agent that starts it allows that with
  `--approve-all`. You see it in the command. Without it, a worker asks before it changes
  something, and is refused. Commands that an account's own settings always allow stay
  allowed.
- A worker cannot start workers of its own, and a Claude worker has no tools to send messages to your other sessions.
- Each worker uses its own account's login and limits, and 150 to 400 MB of memory. Keys and
  other variables of the agent that asks, or of your shell, do not reach it. It
  ends 5 minutes after its last job and comes back with its memory of the conversation.
- `acpx` cannot run inside a terminal sandbox. If Antigravity's is on, it has to ask you to run
  the command outside it.
- If the repository has an `.acpxrc.json` that starts programs, replaces hm's agents or allows
  everything, `acpx` refuses to work until that is gone.

The [cheat sheet](docs/cheatsheet.md) has the commands, to follow a worker or use `acpx` yourself.

### Messages between running Claude Code sessions

A worker is a new agent. To reach a Claude Code session that is already open in the same project,
also under another account, tell yours:

> Tell the session "api" that the column is now called tenant_id, and ask if that breaks something.

Give a session a name with `/rename api`, or start it with `hm run app claude@work --name api`.

- This is Claude Code's own [messaging](https://code.claude.com/docs/en/cross-session-messaging). By itself it
  finds only sessions of the same account. `hm-msg ls` in the project lists those of all accounts.
- Messages stay in the project. A message is never your approval, and permission questions still come.
- If one of the two sessions skips permission questions and the other does not, the one that gets the message
  asks you before it takes it. That is Claude Code's rule, and `hm` does not change it.
- Qwen Code and Antigravity cannot send or get such messages. Workers of `acpx` are not listed: agents talk to
  them with `acpx`.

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

- All projects share the `hm-accounts` volume, so code in one container can
  read every saved harness login. Do not use this for code you do not trust.
- The Docker sidecar needs `privileged: true`, although its daemon is not root.
- The sidecar runs as UID 1000. With another UID, inner containers may not be
  able to write to the project folder.
- An agent can edit the project's `.git/hooks` and `.git/config`. Running `git`
  on the host afterwards could run what it put there, so use git from
  `hm enter` on projects where agents work unattended.

Contributors and coding agents: start with [AGENTS.md](AGENTS.md).

`hm` is free software under the [MIT license](LICENSE). The tools it installs have their own.

## Release

Versions follow [semantic versioning](https://semver.org).

1. Change the tool versions in `Dockerfile` if needed. Antigravity and `gh` have
   no pinned version; each build takes the latest.
2. List the changes under `## Unreleased` in `CHANGELOG.md` and commit.
3. Run `packaging/release.sh patch`, `minor` or `major`. It pushes your commits and the
   new number to `main` together.

GitHub Actions tests that commit. If every test passes, it publishes the `.deb` and the
`.rpm` it tested and makes the tag. If one fails, there is no tag and no release. Push
nothing else to `main` until it is out: only the newest commit is published. To build
both locally, run `packaging/build-deb.sh`.
