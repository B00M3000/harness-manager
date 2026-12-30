# Status and roadmap

Written on 2026-12-28 and changed on 2026-12-29, while 0.3.0 was being built. Check the latest CI run and the releases page
for the current state.

## Verified

**The design, by two experiments in CI** (Ubuntu 24.04 with Docker 28 and Ubuntu 26.04 with Docker 29). They did
not use `hm` itself:

- Docker inside a container that is not privileged, under `userns-remap`: build, Compose with a
  health check, services on `localhost`, nested memory limits
- `sudo apt install`; files by `dev` belong to the owner on the VM; a setuid file by root does not
  belong to root there
- Agents and the Docker inside keep running when Docker on the VM restarts
- Two Docker daemons beside each other, with the firewall rules of only one

Its test of an escape from a privileged nested container proved nothing, because that container
never started. The break-out tests below replace it.

**Beside a real project of 0.2.2, 0.2.4, 0.2.8 or 0.2.9, in the CI job `side-by-side`** (Ubuntu 24.04 with
and without ufw, and 26.04, both also with Docker 29.10.2 from the start). While
0.3 was installed, set up, used, restarted, stopped, undone and removed:

- No probe of the old project failed: its port from this machine and from another one, its private Docker, the
  internet from it and from a container in it, and three connections that stayed open all the time
- An `hm acp` session with it kept answering
- Its containers, volumes, networks and settings file, the machine's Docker process, and all firewall rules that are not
  `hm`'s were the same after every step
- A failed `hm setup` left nothing behind
- After a change of its memory in `app.env`, `up` of 0.2.9 asked on a terminal before a restart, also through this `hm`. After a no, everything went on
- The install and `hm setup` changed no file of `hm` in the old projects, and not their process limit. The next command for one from 0.2.2 or 0.2.4, or `hm update`,
  brought what is new in 0.2.8 (`acpx`, `hm-msg`, the instructions for the agents) and raised the limit from 2048 to 16384, in the same containers:
  3000 threads fit then. All of it stayed after going back to the older version
- A project of 0.2.2 or 0.2.4 in the home folder kept its Git login when it moved to another folder with the commands that `hm` names
- With `hm`'s firewall rules removed, they came back by themselves within half a minute, exactly as before, and `hm ls` said so once. Nothing restarted, and
  no probe of the old project failed. The same in `core` after `iptables -F` for the whole machine, and there the new project had internet again
- With the service `hm-fw` stopped, on a machine that forwards packets by default, new projects without the rules reached each other. `hm setup --check` said so, the next
  project that started warned, and `hm setup` put the rules back while everything went on
- A service of the machine that listens on every address: without ufw, new projects and the network reached it. With ufw, neither did
- Both kinds of project are back after the machine's Docker restarts, after an update of its packages, and after a
  start of the machine, which the test imitates in both orders

**Moving a real project of 0.2.2, 0.2.4, 0.2.8 or 0.2.9, and taking it back, in the CI job `move`**
(Ubuntu 24.04 with Docker 28.0.4 and 29.10.2, and 26.04 with 29.10.2):

- Its database, Git login, settings, API keys, conversations and ports were right after each step. No sign-in was copied
- Conversations with workers of `acpx` went on, also those of a project from 0.2.2 or 0.2.4, which got `acpx` in its running container first. From 0.2.4 on,
  a login made with `gt` itself was there too. After `down` and `up` of 0.2, what is new was brought again
- Killed three times on the way: using the old project brought it back, and `hm update` finished the move
- After a lost connection, and after hundreds of Ctrl-C, the old project ran again without another command
- Postgres, MySQL, MariaDB and a volume came along with the commands of the guide
- With Docker 28.0.4 the private Docker of 0.2 could not start again, and `hm` repaired it each time
- No probe of another old project failed meanwhile, and its editor session kept answering

**The rest of 0.3.0, in `hm`'s own Docker service, on real Docker in CI.** `docs/development.md` lists the jobs:

- A whole life of a project on Ubuntu 24.04 and 26.04: `hm init`,
  Docker and Compose inside, `sudo apt install`, two accounts at once, ACP with all three tools,
  ports and memory without a restart, a restart of Docker, a container removed by hand, `hm rm`
- Its limit of 16384 processes and threads: processes of a container in it count, and at the limit none start there either
- Every project keeps its version of `hm`'s scripts when a later one is installed, and `hm ls` shows it. With made-up later versions, also: a running
  project gets another version and goes back without a restart, and the complete older `hm` works from its copy
- Isolated projects: no host mount except `hm`'s scripts, their own accounts, with and without
  Docker inside
- Git logins with real Gitea and Forgejo servers, for https and SSH addresses, also when `gt` or `fj`
  made the login. On GitHub only the login of `gh` and a clone
- `hm window` with the tmux of `node` and of Debian 12: chooser, splits, two devices, a lost
  connection, a restart, the usage line with made-up numbers. Its look with both: Git, CPU and memory
  under a real cap, the clock in the time zone of the machine, skins, icons on and off, menus, and the
  mouse (click, wheel, copying), also inside another tmux
- All base images in the menu, and Debian 12
- Tab in bash, zsh and fish, and how `hm` looks on several kinds of terminal, without Docker
- `install.sh` and `hm update` with both packages, in containers of Ubuntu 24.04 and 26.04, Debian 13, Fedora 44 and 45 without a
  running Docker: refused downloads, a package that cannot be installed, from 0.2.8 to 0.3 and back,
  and (not on Fedora) from the published 0.2.2 to 0.2.5
- Agents that work together, with the real tools and a made-up model: Claude Code, Qwen Code and Antigravity
  each give work to all three, in a normal and in an isolated project. Every worker uses its own account's key
  and address, also when the project's `.env` has another key. No tool can make a file without `--approve-all`,
  and each can with it. Without it, a Claude worker cannot have another session make one either. Conversations go on after a restart and in a new container, also when a worker was
  busy. A problem with Antigravity is only a warning, because it is not pinned
- Messages between Claude Code sessions, with the real Claude Code and a made-up model, in normal and in isolated projects: two accounts, idle and busy,
  with the answer; to an editor's session; a session that skips permission questions holds the message; workers of `acpx` get no list. A session of another
  project with the same process ID, and so the same address, was not listed and got nothing
- New models for Qwen Code, with the real Qwen and a stand-in server: from `hm run`, `hm window`, `hm acp`, a
  plain `qwen` in `hm enter`, and as a worker with its own key
- Releases with most of the scripts that 0.3.0 uses: v0.2.3 to v0.2.7 came out that way. `next.yml` of 0.3.0
  has other test jobs before `release`, and has not published anything yet. No trial version came out yet.
  `release-test.sh` plays the first trial with a stand-in for GitHub: after 0.2.6, with normal releases going on

**After 0.3.0, on real Docker in CI:**

- On Ubuntu 24.04 and 26.04, and Fedora 44 and 45: the ways that `hm` names after a project folder was renamed, put behind a link or replaced while it ran, and
  after a lost settings file, each keep a volume in the project's Docker. `hm stop` names a job in `hm window` and what runs in the Docker inside. The next
  command waits for a setup that was cut off. `hm update tools` removes an old image only if nothing uses it
- On Ubuntu 24.04, and Fedora 44 and 45: the commands of "Backup, and another machine" save a normal project with a small Postgres database and an isolated one,
  and bring them back after everything of them was removed
- On Ubuntu 24.04: with a Git token that was removed on real Gitea and Forgejo servers, Git names the command, also the second time. When the kernel stops a program
  at a project's memory cap, `hm window` names the cap
- Going back after a move finds the volumes of a real 0.2
- Only with stand-ins: a conversation that Claude deleted, one that ended with an error, a machine without memory, and old volumes that are gone

**On Fedora, in the CI job `fedora`:** Fedora 44 and 45, each with Fedora's own `moby-engine` and with Docker from
get.docker.com, in virtual machines with SELinux enforcing and firewalld on. A project of 0.2.8 ran
all the time, and the firewall had a zone, saved rules and an unsaved rule of the owner:

- `hm setup`, a normal and an isolated project, and `hm setup --undo` changed nothing in the old project, in the machine's
  Docker or in the owner's rules, and did not reload firewalld. After the undo nothing of `hm` was left in firewalld's files
- The new projects reached the internet, also from containers inside, and could not reach each other or the old project. This held
  after `firewall-cmd --reload` and `--complete-reload`, a restart of firewalld, of each Docker, and a real reboot
- A port that is open to the network answered from outside only after `firewall-cmd --add-port`
- The SELinux labels of the project folder stayed, and files that were moved into it could be read. In these tests SELinux denied
  nothing to new projects or to `hm-docker`
- With a direct rule added after `hm setup`, a reload removed `hm`'s rules. They came back by themselves, and with the service `hm-fw` stopped, `hm setup`
  put them back once the direct rule was gone. Nothing else changed
- A service of the machine that firewalld hides from the network: a project of 0.2 reached it, a normal and an isolated new project did not, before and
  after each of these reloads and restarts. The command in the README opened that port for new projects, and no other one, and not for the network
- `hm setup` refused direct rules, and `dnf` could not put 0.2 back while `hm-docker` was on
- The sections `core`, `isolated`, `side newest` and `move newest` of `it.sh`, on 44 with `moby-engine` and on 45 with Docker's

**Break-out attempts**, by the optional `packaging/break-out.sh`, against projects in `hm`'s own Docker service, on the
same two Ubuntu systems, each with the Docker that the test machine has and with 29.10.2, and on Fedora 44 and 45. None got out:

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
- Continuing a real conversation after a restart, or after a move from 0.2. For Antigravity that may not work
- The commands for databases in `docs/migrating.md` with large databases, other versions, or an app on top. CI runs them
  with one small table each
- After `hm rm` of a project that moved, with Docker 28.0.4: the old one has to be taken down with the commands
  of 0.2 before it starts, see [migrating](migrating.md). That loses
  programs that were installed by hand in its container
- `acpx` with real logins and real models: whether they use the skill by themselves, and what Claude's auto
  mode says to a call with `--approve-all`. A worker's job of more than 10 minutes. The 150 to 400 MB for a worker
  were measured once, outside a container
- Messages between Claude Code sessions with real models: whether they find `hm-msg ls` by themselves. Agents that ran before an old project got
  `hm-msg` can get messages and answer them, but do not know the new instructions
- What is new in 0.2 coming into an old project next to agents with real logins that are at work, and a real power cut in the middle of it.
  0.2.8 tests this with made-up ones: a killed `hm`, no network, almost no memory left
- New models for Qwen Code from a real LiteLLM, vLLM or other server, and an answer over https
- Break-out attempts from an isolated project with Docker inside, and through holes in the kernel. Break-out attempts
  from a new project against the old ones, other than reaching their ports
- `gh` login in the browser, and pushes to GitHub. A GitHub login that has expired: only with a stand-in for `gh`
- Signing in without a browser, with real accounts, and `agy login --no-browser`
- A backup that really goes to another machine: the test removes everything and brings it back on the same one
- Git with a browser login of `fj` or `gt` (OAuth). `fj auth login` needs a browser that can reach port
  26218 inside the container, so use `fj --host URL auth add-token`
- Zed, or any other real editor
- `hm window` from a phone, or over a bad connection. `escape-time` is 0, the maintainer's setting: there,
  tmux 3.3a to 3.5a can take an arrow key for Esc. If that happens, 20 to 50 ms helps
- The icons of `hm window` in a real terminal with a Nerd Font
- A real reboot of an Ubuntu machine. CI only imitates one there. On Fedora it is real
- Debian as the host. It is not promised. CI only tests the installer and `hm update` on it
- Fedora Workstation and Server: the tests use the Cloud image. Atomic is not supported
- On Fedora: `FirewallBackend=iptables` on a real machine (only in unit tests), an upgrade of Fedora or firewalld, and
  a machine where firewalld was turned off and comes on later
- arm64
- Larger Docker upgrades while projects run

First manual test: log in to two accounts of one tool, send a prompt in each from `hm window`, close
the terminal, reconnect, reboot, and continue both. Then try Zed.

## Known bugs

0.3.0 has hardly been used yet. Known gaps, all of them rare:

- A project that moved, and then loses its new settings file while the old `app.env` is still there, counts as the old one again. `hm enter app`
  then starts the old copy. Nothing is lost: `hm update app` goes back to the new one.
- When `hm init` is cut off, the next command finishes the setup, but not what comes after it: your name and email for commits, the Git login and the
  clone. `hm` does not say so. `hm git app` does the rest.
- For a project of 0.2, `up` can say each time that its image was built again, and ask for a restart, although nothing is new. This happens with Compose 5.5 or
  newer on a machine that had Docker 29 from the start. Nothing restarts then, whatever you answer. 0.2.8 and 0.2.9 have this, and it has to be fixed there.

Once in CI, before 2026-12-29, Ctrl-C twice during a move left the old project stopped, until the next `hm` command for it. What fits that
log is fixed: the second Ctrl-C could end a `docker` command that `hm` was just starting, and `hm` gave up. If you see it
again, any command for the project, such as `hm enter PROJECT`, starts the old one with its data.

Limits of Git logins made with `fj` itself; `hm git` has neither: `git` cannot use them for a server under a
path, such as `https://example.com/git`, or for an `http://` server if the login was made before 0.2.3. With
any login, an SSH address with a port works only if the login could see a repository when it was made,
and only if its host is the website's host or below it.

Limits of `acpx`: prompts that wait in the queue are lost when the project stops; a
cancelled job also ends with exit code 0; if a tool cannot load an old conversation, acpx starts
a new one without saying so; Antigravity cannot ask the coordinator multiple-choice questions.

## Limits of running beside 0.2

- Databases, images and sign-ins do not move with a project. `hm setup` does not copy old settings or API keys for a
  first trial; they come with the first project that moves.
- The old containers and volumes of a project that moved stay. There is no command yet that removes them.
- `hm` does not work with Docker's nftables rules, or with Docker older than 28. With firewalld and SELinux it works only on
  Fedora, and not when firewalld has direct rules or uses iptables. Did you add a direct rule after `hm setup`? Then each reload
  of firewalld removes `hm`'s rules, and new projects may reach each other for up to half a minute. `hm setup --check` names it.
- **On Fedora, SELinux does not hold back what is in a new project.** The user namespace and seccomp do, as on Ubuntu. But there, a project
  without Docker inside also has Docker's AppArmor profile, and on Fedora nothing takes its place. Projects of
  0.2 with Fedora's own Docker do have that extra protection. It could come later for isolated projects, which share no folder.
- Rules of yours in the firewall chain `DOCKER-USER` count for old projects and other containers, but not for new projects.
- A new project can reach every port of containers in a Docker network whose bridge you gave a name of your own
  (`com.docker.network.bridge.name`). Docker's rules protect the others, `docker0` and `br-*`, also those of old projects.
- Ubuntu may restart `hm-docker` after an update of Docker or its libraries. Agents go on, but the ports of new
  projects are closed for some seconds.
- At most 128 projects, with IPv4 only.
- A VPN that starts later can use the same addresses as `hm`'s projects. `hm setup --check` names it.
- Something that empties the firewall, such as `iptables -F`, removes `hm`'s rules. For up to half a minute, new projects then have no internet, or can reach each
  other. Then `hm` puts its rules back, and says so with your next command. The machine's Docker loses its rules too, and needs a restart of its own service.
- On Fedora, `hm-projects` is one zone for all new projects. A port that you open in it is open to every one of them, also to isolated ones.
- Both Dockers share the disk, the memory and the kernel. Give new projects a memory cap.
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
  on your local network. It also reaches services on the VM that do not listen on `localhost` only, unless ufw or firewalld is on.
- **The `docker` group equals root** on the VM, and `hm setup` adds you to it.
- **Tools are not pinned**, so `hm update tools` trusts whatever is current.

## Roadmap, in order

### 0. Move projects between versions of 0.3

Every project knows its version and has a copy of it, see [design](design.md#every-project-has-its-own-version). Missing, and needed by the first version that changes something in projects:

- `hm update` gives running projects the new scripts where that needs no restart, and a stopped one gets them at its next start. `hm update app` for one project, and a way back.
- `hm` starts the complete older version for a project that cannot move.
- `hm update` removes copies that no project uses.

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

### Which version brings what

Each finished feature gets a version of its own. The numbers move up if a fix comes out in between.

- **0.2.8:** new features reach running projects without a restart; messages between Claude Code accounts.
- **0.2.9:** `up` asks before every restart; the agents know what to do when a worker fails.
- **0.3.0:** the new setup beside 0.2, as a trial version. Each project knows its version.
- **0.3.1:** the normal version after the trial.
- **0.3.2:** projects move to a new version by themselves if nothing has to stop.
- **0.3.3:** a kanban board for you and your agents: work that agents hand over, and what waits for you.
- **0.4.0:** a terminal interface for everything, with the board in it.
