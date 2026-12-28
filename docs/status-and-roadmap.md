# Status and roadmap

Written on 2026-12-28, while 0.3.0 was being built. Check the latest CI run and the releases page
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

**Beside a real project of 0.2.2 or 0.2.4, in the CI job `side-by-side`** (Ubuntu 24.04 with and without ufw, and 26.04, both
also with Docker 29.10.2 from the start). While
0.3 was installed, set up, used, restarted, stopped, undone and removed:

- No probe of the old project failed: its port from this machine and from another one, its private Docker, the
  internet from it and from a container in it, and three connections that stayed open all the time
- An `hm acp` session with it kept answering
- Its containers, volumes, networks and settings file, the machine's Docker process, and all firewall rules that are not
  `hm`'s were the same after every step
- A failed `hm setup` left nothing behind
- Both kinds of project are back after the machine's Docker restarts, after an update of its packages, and after a
  start of the machine, which the test imitates in both orders

**Moving a real project of 0.2.2 or 0.2.4 and taking it back, in the CI job `move`** (Ubuntu 24.04 with Docker 28.0.4 and
29.10.2, and 26.04 with 29.10.2):

- Its database, Git login, settings, API keys, conversations and ports were right after each step. No sign-in was copied
- Killed three times on the way: `hm up` brought the old project back, and `hm update` finished the move
- After a lost connection, and after Ctrl-C twice, the old project ran again without another command
- Postgres, MySQL, MariaDB and a volume came along with the commands of the guide
- With Docker 28.0.4 the private Docker of 0.2 could not start again, and `hm` repaired it each time
- No probe of another old project failed meanwhile, and its editor session kept answering

**The rest of 0.3.0:** `docs/development.md` lists what the CI jobs cover.
Move an item here once its job has passed.

## Not verified

- Real harness logins and prompts, and real numbers in the usage bar. CI has no accounts
- Continuing a real conversation after a restart, or after a move from 0.2. For Antigravity that may not work
- The commands for databases in `docs/migrating.md` with large databases, other versions, or an app on top. CI runs them
  with one small table each
- After `hm rm` of a project that moved, with Docker 28.0.4: the old one needs `hm down` before `hm up`. That loses
  programs that were installed by hand in its container
- That root in a project cannot change the shared tools. `packaging/it.sh security` tries it
- `gh` login in the browser, and pushes to GitHub
- Zed, or any other real editor
- `hm window` from a phone, or over a bad connection
- A real reboot of the machine. CI only imitates one
- Fedora as the host. Fedora is only tested as a base image
- arm64
- Larger Docker upgrades while projects run

First manual test: log in to two accounts of one tool, send a prompt in each from `hm window`, close
the terminal, reconnect, reboot, and continue both. Then try Zed.

## Known bugs

None known. 0.3.0 has not been used yet.

## Limits of running beside 0.2

- Databases, images and sign-ins do not move with a project. `hm setup` does not copy old settings or API keys for a
  first trial; they come with the first project that moves.
- The old containers and volumes of a project that moved stay. There is no command yet that removes them.
- `hm` does not work with firewalld, with Docker's nftables rules, or with Docker older than 28.
- **So not on a normal Fedora yet.** Missing for it: rules for firewalld, an SELinux label for `/var/lib/hm-docker`, and in the
  `.rpm` what the `.deb` has: `hm-docker.service`, `hm-fw`, the scripts of 0.2 in `v02`, and the steps before a removal.
- Rules of yours in the firewall chain `DOCKER-USER` count for old projects and other containers, but not for new projects.
- A new project can reach every port of containers in a Docker network whose bridge you gave a name of your own
  (`com.docker.network.bridge.name`). Docker's rules protect the others, `docker0` and `br-*`, also those of old projects.
- Ubuntu may restart `hm-docker` after an update of Docker or its libraries. Agents go on, but the ports of new
  projects are closed for some seconds.
- At most 128 projects, with IPv4 only.
- A VPN that starts later can use the same addresses as `hm`'s projects. `hm setup --check` names it.
- Something that empties the firewall, such as `iptables -F`, cuts new projects off until `sudo systemctl restart
  hm-docker`. For the machine's Docker the same is true, with its own service.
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
  on the VM and your local network.
- **The `docker` group equals root** on the VM, and `hm setup` adds you to it.
- **Tools are not pinned**, so `hm tools update` trusts whatever is current.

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
