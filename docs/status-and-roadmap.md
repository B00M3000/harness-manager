# Status and roadmap

Written on 2026-12-28, while 0.3.0 was being built. Check the latest CI run and the releases page
for the current state.

## Verified

**The design, by an experiment in CI** (commit a7fd3a6, on Ubuntu 24.04 with Docker 28.0.4 and
Ubuntu 26.04 with Docker 29.4.2). It did not use `hm` itself:

- Docker inside a container that is not privileged, under `userns-remap`: build, Compose with a
  health check, services on `localhost`, nested memory limits
- `sudo apt install`; files by `dev` belong to the owner on the VM; a setuid file by root does not
  belong to root there
- Agents and the Docker inside keep running when Docker on the VM restarts
- Docker, services and installed packages are back after the project restarts

Its test of an escape from a privileged nested container proved nothing, because that container
never started. The break-out tests below replace it.

**0.3.0 itself, on real Docker in CI.** `docs/development.md` lists the jobs:

- A whole life of a project on Ubuntu 24.04 (Docker 28.0.4) and 26.04 (Docker 29.4.2): `hm init`,
  Docker and Compose inside, `sudo apt install`, two accounts at once, ACP with all three tools,
  ports and memory without a restart, a restart of Docker, a container removed by hand, `hm rm`
- Isolated projects: no host mount except `hm`'s guest folder, their own accounts, with and without
  Docker inside
- Git logins with real Gitea and Forgejo servers, for https and SSH addresses, also when `gt` or `fj`
  made the login. On GitHub only the login of `gh` and a clone
- `hm window` with the tmux of `node` and of Debian 12: chooser, splits, two devices, a lost
  connection, a restart, the usage line with made-up numbers. Its look with both: Git, CPU and memory
  under a real cap, the clock in the time zone of the machine, skins, icons on and off, menus, and the
  mouse (click, wheel, copying), also inside another tmux
- All base images in the menu, and Debian 12
- Tab in bash, zsh and fish, and how `hm` looks on several kinds of terminal, without Docker
- `install.sh` on Ubuntu 24.04, Ubuntu 26.04 and Debian 13, in a container without a running Docker
- Agents that work together, with the real tools and a made-up model: Claude Code, Qwen Code and Antigravity
  each give work to all three, in a normal and in an isolated project. Every worker uses its own account's key
  and address, also when the project's `.env` has another key. No tool can make a file without `--approve-all`,
  and each can with it. Conversations go on after a restart and in a new container, also when a worker was
  busy. A problem with Antigravity is only a warning, because it is not pinned
- New models for Qwen Code, with the real Qwen and a stand-in server: from `hm run`, `hm window`, `hm acp`, a
  plain `qwen` in `hm enter`, and as a worker with its own key
- The move from 0.1.0, 0.2.1 and 0.2.4, back with `hm update --undo`, and forward again
- Releases with the scripts that 0.3.0 uses: v0.2.3 and v0.2.4 came out that way. `package.yml` of 0.3.0
  has other test jobs before `release`, and has not published anything yet

**Break-out attempts**, by the optional `packaging/break-out.sh`, on the same two systems. None got out:

- From root in a project, and from containers inside it with all capabilities or `--privileged`, also with
  the project's root folder, network or processes: kernel settings, the disk and a file of the machine
- From root in a project: changing the shared tools or `hm`'s guest files
- From an agent: reaching another project's port helper, or finding another project's home in its own
- An isolated project without Docker: one mount from the machine, no capabilities, no new rights

The same script does get out of a privileged container without a user namespace. With a project's own
options but no user namespace, it changes the machine's kernel settings. So the user namespace is what
holds. The AppArmor profile holds nothing back, it only allows the Docker inside.

These are simple attempts, not a proof. Plain `docker run --privileged` does not start in a project: the
kernel refuses it a new `/sys`. It starts with `-v /sys:/sys`, and the attempts ran that way.

## Not verified

- Real harness logins and prompts, and real numbers in the usage bar. CI has no accounts
- Continuing a real conversation after a restart
- `acpx` with real logins and real models: whether they use the skill by themselves, and what Claude's auto
  mode says to a call with `--approve-all`. A worker's job of more than 10 minutes. The 150 to 400 MB for a worker
  were measured once, outside a container
- New models for Qwen Code from a real LiteLLM, vLLM or other server, and an answer over https
- Break-out attempts from an isolated project with Docker inside, and through holes in the kernel
- `gh` login in the browser, and pushes to GitHub
- Git with a browser login of `fj` or `gt` (OAuth). `fj auth login` needs a browser that can reach port
  26218 inside the container, so use `fj --host URL auth add-token`
- Zed, or any other real editor
- `hm window` from a phone, or over a bad connection. `escape-time` is 0, the maintainer's setting: there,
  tmux 3.3a to 3.5a can take an arrow key for Esc. If that happens, 20 to 50 ms helps
- The icons of `hm window` in a real terminal with a Nerd Font
- A reboot of the machine. CI restarts Docker and the project only
- `hm setup` on Debian 13 with a running Docker. CI tests only the install there
- Fedora as the host, with SELinux. It is planned as the second supported system next to Ubuntu;
  now it is only tested as a base image
- arm64
- Larger Docker upgrades while projects run

First manual test: log in to two accounts of one tool, send a prompt in each from `hm window`, close
the terminal, reconnect, reboot, and continue both. Then try Zed.

## Known bugs

None known. 0.3.0 has not been used yet.

Limits of Git logins made with `fj` itself; `hm git` has neither: `git` cannot use them for a server under a
path, such as `https://example.com/git`, or for an `http://` server if the login was made before 0.2.3. With
any login, an SSH address with a port works only if the login could see a repository when it was made,
and only if its host is the website's host or below it.

Not as in 0.2.4: `hm ls` does not say whether a project's Docker is ready, or since when the project runs.

Limits of `acpx`: prompts that wait in the queue are lost when the project stops; a
cancelled job also ends with exit code 0; if a tool cannot load an old conversation, acpx starts
a new one without saying so; Antigravity cannot ask the coordinator multiple-choice questions.

## Known security limits

Do not use a normal project for code you do not trust. An isolated project avoids the first two
limits below, but not the others.

- **Shared accounts.** Every normal project can read and change all of them, and so run code in every
  other normal project, for example with a hook in Claude's settings.
- **Git on the host can run agent code.** Agents can edit `.git/hooks` and `.git/config`. Use git
  inside `hm enter` for projects where agents work unattended.
- **Logins are plain text**, in the accounts folder, the saved Git logins and Docker volumes. Only
  your user and root can read them.
- **The kernel is shared.** Root in a project has more ways to reach a kernel bug than in a default
  container: all capabilities in its own user namespace, and a wider seccomp profile.
- **An escape from a normal project's `dev` user lands as you.** From root, or from an isolated
  project, it lands as an unused user.
- **No outbound firewall.** An agent can send anything it can read to any server, and reach services
  on the VM and your local network.
- **The `docker` group equals root** on the VM, and `hm setup` adds you to it.
- **Tools are not pinned**, so `hm update tools` trusts whatever is current.

## Roadmap, in order

### 1. Protect `.git/hooks`

Goal: git on the host does not run hooks written by an agent.

- A read-only mount does not help, because root in a project can undo it.
- `.git/config` can also set `core.hooksPath`, `core.fsmonitor` and other commands. Consider a
  warning in `hm` when such keys or new hooks appear.

### 2. Worktrees in one command

Goal: agents working at the same time do not overwrite each other.

- Keep worktrees inside the project folder, such as `.worktrees/NAME`, so they are mounted and
  Git's absolute paths work on both sides. Exclude them with `.git/info/exclude`.
- Include `hm window`, `hm acp`, a list, and a remove that refuses to drop uncommitted work.

### 3. Outbound allowlist

Goal: an agent reaches only the servers the project needs. Most useful for isolated projects.

- It has to be enforced outside the project, because root inside can change its own network.
- Needs a default list: model APIs and login pages, the Git server, package registries. Off at
  first. Check that each harness respects `HTTPS_PROXY`.

### 4. Shared MCP servers and AGENTS.md

Goal: configure MCP servers and personal instructions once for every tool and account.

- Each tool has its own format and file name. Merge with existing settings, never overwrite them.
- MCP entries often hold secrets. Decide where those live first.

### 5. Setup command after cloning

Goal: `hm init` can run something like `npm ci` once the clone is done.

- If it fails, keep the project and say how to try again.
- Take the command from the user only. Do not run one found in the repository without asking.

### Deferred: automatic updates

The maintainer put this off. If it is picked up later, use a signed apt repository with
unattended-upgrades. Never restart projects automatically: that cuts off running agents.
