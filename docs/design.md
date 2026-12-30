# Design

Goals: run several harnesses and accounts side by side, let agents install packages and use
Docker, never lose a project's container, and keep agents away from the rest of the
machine. "Host" means the machine where `hm` runs, often a VM.

## Overview

```text
host:  hm ── docker exec ──► hm-NAME        one permanent container per project, in hm-docker
                             │ boot.sh      root: starts what is below, waits
                             │ dockerd      root: this project's own Docker
                             │ portd.py     lets a port relay reach localhost
                             └ dev          tmux, harnesses, git, your shell

hm-NAME-port-3000            opens one port, only while you want it

project folder               same path inside          (not for isolated projects)
accounts folder              /home/dev/.accounts       (not for isolated projects)
/var/lib/harness-manager/versions   /opt/hm-versions, read-only: hm's own scripts, of every version that was installed
                             /opt/hm is a link to the version of this project
hm-tools                     /opt/hm-tools, read-only  harnesses, Git CLIs, Node, Docker
hm-NAME-home                 /home/dev                 Git logins, history, workers' conversations
hm-NAME-docker               /var/lib/docker           images and data of its Docker
hm-NAME-code, -accounts      isolated projects only
```

## A Docker service of its own

`hm`'s projects run in a second Docker daemon, `hm-docker.service`. It uses the same program as the
machine's Docker, and shares nothing else with it: socket `/run/hm-docker.sock`, data in
`/var/lib/hm-docker`, namespaces `hm` and `hm-plugins` in containerd, and settings in `/etc/hm/docker.json`.

- **Why:** 0.3 needs `userns-remap`, which is a setting of a whole daemon. Turned on in the machine's
  Docker, it restarts it, hides every container and image, and so stops all projects of 0.2 at once.
  This way 0.2 and 0.3 work side by side, and a mistake in 0.3 cannot reach an old project.
- **The first rule:** nothing in `hm` stops, restarts, changes or hides what is in the machine's Docker.
  `docker.old_try` is the way to it, and is only used to look. Only a move changes something, see below.
- **It writes no firewall rules.** Two daemons that both do delete each other's. `hm-fw` adds one chain,
  `HM-FORWARD`, which the machine's Docker leads to from `DOCKER-USER`, and one rule for the internet.
  Without rules of its own Docker does not keep networks apart either, so these rules do: a project gets answers
  only, from other projects and from the network.
- **Bridges have fixed names**, `hmbr0` to `hmbr127`, so the rules never change when a project is made. That
  is also the limit: 128 projects. `hm` picks the bridge itself under a lock.
- **`"bridge": "none"` is not possible, and `live-restore` must stay on.** In both other cases a starting daemon
  deletes `docker0`, which belongs to the machine's Docker. So the default network is `hmbr255`, which
  nothing uses.
- **Addresses** come from 10.213.0.0/16, or the next free range up to 10.254. The choice is in `/etc/hm/net` and stays,
  because existing networks have addresses from it.
- **Other programs can remove these rules**, such as `iptables -F`, or firewalld after a direct rule. Then projects have no internet or can
  reach each other, and everything else goes on. So the service `hm-fw` runs `hm-fw watch`. It looks every half minute, which takes about
  40 ms, and puts back what is `hm`'s own. Nothing restarts. `hm-docker.service` starts it, and a stop of that one does not stop it, because
  projects go on then. `hm-fw down`, which the undo and the packages run, stops it first. A lock on `/etc/hm/net` keeps both apart.
- **It changes nothing of others.** Whether the machine forwards packets at all is not a rule of `hm`: when that is turned off, it only says so, and
  `hm setup` turns it on after a yes. The rules of the machine's Docker, which `iptables -F` also removes, only come back with a restart of that Docker.
- **You learn of it with your next command.** The service has no terminal, so it writes a line to `/var/lib/harness-manager/firewall`. `hm`
  says it once on stderr: on a terminal, or in `hm ls`. An editor or a script would swallow it. What could not be put back is a warning with every command.
- **Rejected:** a systemd timer. It writes several lines to the journal each time, also when all is well. **Rejected:** `nft monitor`, which acts at once.
  It is another program to depend on, and it sees each change that Docker makes.
- **A project that starts** still tries whether it reaches `portd.py` in up to three others, and warns. That takes half a second, so a
  project that runs already is not tried.
- **Rules of yours in `DOCKER-USER`** do not count for new projects, because `HM-FORWARD` comes first there and ends with
  "accept". Behind them, Docker's own rules would drop everything. `hm setup` says so when it finds any.
- **Old projects** keep the unchanged scripts of 0.2, in the folder `v02` of the package. They are from the newest 0.2, and
  the package refuses to replace a newer one, because its projects would go back to older commands. `hmlib/old.py` looks
  first whether a command is about one of them, and then becomes that script. It never needs `hm-docker`, so
  old projects also work before `hm setup` and while that service is down.
- **One set of commands for both.** `hm run app -- COMMAND`, `hm git` and `hm window` become what 0.2 has for them; `hm set`, `hm stop`
  and `hm rm` say what to do instead. `hm update tools` is about the tools, so an old project of that name stays old.
- **A name whose old data is still there is refused** by `hm init`. After `hm down`, an old project without a settings file is only
  volumes, and a new one with its name would look like the old one without its logins. `hm up` of 0.2.6 also names `hm init`
  as the way out of the home folder, so `hm` then says how to go on with the scripts of 0.2.
- **Refused:** Docker's nftables rules, which ignore `DOCKER-USER`, and Docker older than 28, which was never tried. Outside
  Fedora also firewalld and SELinux. The refusal comes before `hm setup` installs Docker.
- **Rejected:** changing the machine's Docker and moving all projects at once. It was built, and one failed step
  would have taken every project down.

`hm setup` takes back everything it added when the service does not start. `hm setup --undo` stops it and
keeps the data, the ID ranges and the network range, so that `hm setup` finds all projects again.

## One permanent container

`hm init` creates a container from an ordinary base image, runs `guest/setup.sh` in it once,
and keeps it. Nothing is built, and no `hm` command replaces it.

- **Why:** 0.2 built an image per project and replaced the container on every change. That
  cut off agents and lost whatever was installed in it.
- What would force a new container is kept outside it: tools and scripts are mounts, ports are
  small separate containers, memory uses `docker update`, and logins and variables are read
  when a tool starts.
- **If the container is removed anyway** (`docker system prune` does that to stopped ones), the
  next command makes it again. Code, home, accounts and Docker data are in folders and
  volumes. `boot.sh` notes the installed packages in the home volume, so they can be installed
  again. Only other changes to the system are lost.
- **If only its settings file is gone,** the container still says what it was made with: labels, image, memory and ports. From that, `hm` prints the
  commands that take the project back with its databases. It runs none of them, because they end what works there.
- **If `hm init` is cut off,** `guest/setup.sh` goes on in the container. The next command waits for it, because two of them cannot install packages at once.
- **Rejected:** `docker commit` to keep changes across rebuilds. It worked in a draft, but needed
  image tags, version labels and conversion code.
- **Rejected:** Compose. It decides by itself when to replace a container.
- **Rejected:** Incus system containers. They fit well, but need a third-party package
  repository and a system-wide change to an Ubuntu protection.

## Every project has its own version

The scripts that run in a project, `guest/`, belong to a version of `hm`. A project keeps the version that made it, whatever is
installed later, until something moves it. The first version only keeps and shows that. It has to be there from the
beginning, because a mount can never change without a new container.

- **A copy of every version.** The package runs `hm-keep`, which copies `hm`, `hmlib`, `guest` and the guide to
  `/var/lib/harness-manager/versions/ID`, about 1 MB. An ID is the number and a hash of the files, such as `0.3.0-1a2b3c4d5e6f`. So a
  trial or test build with the same number is another version, and a copy never changes. It is made under another name
  and then renamed, so it is there completely or not at all. If that fails, the `.deb` is not configured, `hm` makes no new projects, and
  `hm setup` repairs it. The projects that are there go on. The `.rpm` does it in `%posttrans`: before that, files of the old version are still there.
- **All versions are mounted, one is linked.** Every project has the parent folder at `/opt/hm-versions`, read-only, and `/opt/hm` in its own system is a
  link to `/opt/hm-versions/ID/guest`. A later `hm` gives one running project another version with one rename, as root through
  `docker exec`, and goes back the same way. `packaging/it.sh` does that 300 times while scripts run. `/opt/hm/launch` and
  acpx's entries stay the same.
- **What runs keeps its version.** `launch`, `window`, `skin` and `setup.sh` look up the real folder once and stay in it. tmux changes with the next
  `hm window`. `portd.py` starts again by the link. `boot.sh` runs until the project stops, so a change in it is one for a restart.
- **Which version is saved outside of the project:** in its settings file (`version`, and `made_by` for the one that made the
  container), and as the label `hm.version` of the container. Root in a project can change neither. It can change the link, but that only decides what runs in
  its own system, where it could replace every program anyway. `hm` sets the link again before each start, from the settings file.
- **Root in one project cannot change the scripts of another.** The copies belong to root of the machine, whom no project has, also after
  root inside undoes the read-only mount. `break-out.sh` tries it.
- **A later `hm` works with older scripts.** What `hmlib/` starts in `/opt/hm` keeps its names and arguments. For a project that cannot
  move at all, the copy has the host side too: `/var/lib/harness-manager/versions/ID/hm` is a complete older `hm`. The scripts of 0.2 are not in it.
- **Not part of a version:** `hm-fw`, the service files and the AppArmor profile. A machine has them once, from the newest package, and the profile keeps its
  name. Docker reads `seccomp.json` only when it makes a container. A port gets `relay.js` as an argument and the
  tools container is gone after a minute, so neither needs a copy to stay.
- **Nothing is cleaned up yet.** Later, `hm update` may remove a copy when no settings file names it and no project ran with it since its last
  start: programs in there can still use it. The copies stay when the package is removed, as long as `/var/lib/hm-docker` is there.
- **What a version asks for** is in `hmlib/changes.py`: nothing, a restart, or a new container, and whether it closes a security hole. `hm ls` adds up
  the lines between the project's version and its own. It shows that and does nothing.
- **From a checkout** the scripts are mounted at `/opt/hm-checkout`, as before without a copy.
- **SELinux** changes nothing here: `hm-docker` runs without its labels, see below. CI lists what it denied.

Rejected:

- **The package's folder as the mount**, as in the first drafts: an update changes the scripts of all running projects at once.
- **One mount for each version.** A running container cannot get another mount, so no project could change without a new one.
- **A folder for each project, with a copy or links in it, that `hm` changes on the host.** `hm` runs as you, so the scripts for isolated
  projects would belong to you, or every change would need `sudo`.
- **An entrypoint inside a version, or a loader in the image.** The first can never change, and the second is one more thing that every image must have.
- **Copies inside of the package's folder.** dpkg and rpm remove what a new version no longer has.
- **The number as the name of a copy.** The same number with other content would change files under running projects, or keep the old ones.
- **A link "current" on the machine.** It would move all projects at once.
- **Taking the version from the link in a project.** Root in there can write what it likes.

## Root inside is not root outside

`hm-docker` runs with `userns-remap`, with this map:

| In the container | On the host |
|---|---|
| 0 to 999, with root | unused IDs, 1000000 and up |
| 1000, `dev` in a normal project | you |
| 1001 and up, `dev` in an isolated project | unused IDs |

It comes from three lines for the user `hm-remap` in `/etc/subuid` and `/etc/subgid`. Docker
hands out container IDs in the order of those lines.

- **Why:** agents get real `sudo`, files they write in your project belong to you, and a setuid
  file they leave there does not run as root on the host.
- **It also lets Docker run inside without `--privileged`.** The container gets all
  capabilities, which count only inside its user namespace, and no longer has
  `no-new-privileges`. The maintainer agreed to this only together with the remap, so `hm`
  refuses to make a project when `docker info` does not list `name=userns`.
- `guest/seccomp.json` is Docker's default profile plus `pivot_root`, `keyctl`, `add_key` and
  `request_key`.
- **The AppArmor profile is not a protection.** It replaces Docker's, which blocks the mounts that a
  Docker daemon makes, and holds nothing back itself. The user namespace and seccomp do.
- **Plain `docker run --privileged` does not start in a project.** It wants a new, writable `/sys`, and
  the kernel refuses that inside this user namespace. With `-v /sys:/sys` it gets the project's own
  `/sys` and starts. In the break-out tests it did not get out of the project with that.
- **Cost:** it is a setting for a whole daemon, works for one `hm` user per machine, and makes Docker use
  the older `overlay2` storage.
- **Root inside can undo a read-only mount**, because it owns the mount namespace. So the shared
  tools must also belong to a user that no project has.
- **The Docker inside uses 10.212.0.0/16** for its networks. With Docker's usual range it would take
  172.17.0.1 for itself, and the project could not reach a server on the host at that address.
- A container still shares the kernel. This is weaker than a VM.
- **Rejected: the host's Docker socket.** Whoever can use it can mount `/`, so it gives agents
  root on the host.
- **Rejected: a rootless Docker sidecar**, as in 0.2. It has to be privileged, services were on
  `docker:PORT` instead of `localhost`, and in the experiment for 0.3.0 its daemon did not start
  together with the remap.

`live-restore` lets containers keep running while `hm-docker` restarts. Docker supports that for patch
releases, not for every larger upgrade.

## Same path inside and outside

The project is mounted at its host path.

- **Why:** ACP messages contain absolute file paths, which must mean the same to the editor and
  the harness.
- **Rejected:** a fixed path such as `/workspace`.

`hm init` refuses `/`, the home folder and `hm`'s own folders, because agents can edit everything
in the project folder. It also refuses folders of the system, such as `/tmp` itself and `/run`: the
sockets of tmux, the SSH agent and Docker are there.

**Rejected: a project inside the folder of another one.** An agent in the outer one could replace the
inner folder with a link to `~/.ssh`, and Docker would follow it at the next start. `hm` checks for links
before it starts a project, but Docker starts containers by itself when the machine starts. A link that is
swapped in the moment between the check and the start would still work. A folder of an old project is refused
in the same way, as the agents of both would overwrite each other's work.

**A running container keeps the folder that it started with,** also after `mv`. The agents then work in a folder that you do not look at. `hm` compares the
folder in `/proc/PID/mountinfo` with the one that is at that path now, and says so. If anything about it is unclear, as on a network drive, it says nothing.

## Isolated projects

For code the owner does not fully trust. The code is in `hm-NAME-code` at `/isolated/NAME`, and
the accounts are in `hm-NAME-accounts`.

- **Why a volume:** there is no folder in which the host's git, editor or shell could run
  something an agent left behind.
- **Why its own accounts:** untrusted code could read every shared login.
- `dev` has UID 1001, so that code which escapes does not land as you.
- Without Docker inside, it also has Docker's default limits, `no-new-privileges` and no `sudo`.
- A host folder with the same path is never taken for the project.
- **Not covered:** outbound network, the shared kernel, and what its logins can reach.

## Shared tools

`hm-tools` holds the harnesses, `acpx`, `gh`, `gt`, `fj`, Node and Docker, each as `TOOL/VERSION` with a
link `current`. A short-lived container fills it; projects only read it. Its files belong to the
host's `nobody`, a user that no project has. For that, this one container runs outside the user
namespace, as `nobody` and without capabilities.

- **Why:** an update reaches every project without a restart. What is running keeps its version,
  and the previous version stays.
- Tools are linked into `/usr/local/bin` only where the image has none of its own, so a project
  keeps its Node.
- `fj` is optional, because Codeberg has outages. Git works without it.
- The tools do not update themselves.
- `hm update tools` also removes the images that newer ones have replaced: those without a name that nothing uses, and only in `hm`'s own Docker.

## Accounts

`launch claude@work` points the tool at `/home/dev/.accounts/claude/work`:

| Tool | Variable | ACP command |
|---|---|---|
| `claude` | `CLAUDE_CONFIG_DIR` | `claude-agent-acp` |
| `qwen` | `QWEN_HOME` | `qwen --acp` |
| `agy` | `HOME` | `agy acp` |

- **Why:** two accounts of one tool can run at once, each with its own login and history.
- API keys and endpoints of an account are in its `.hm-env.json`, and are read at every start.
- The folder is on the host and shared by all normal projects, so you log in once. The cost is
  that every normal project can read every shared login, and **can run code in all other normal
  projects**: an account's settings can hold commands, such as Claude's hooks, and every project that
  uses the account runs them. The maintainer chose this. Isolated projects are for the rest.
- `launch` ignores names in `.hm-env.json` that make a tool load other code, such as `LD_PRELOAD` and
  `NODE_OPTIONS`. That closes only `hm`'s own way; the settings of the tools stay.
- `hm account import` unpacks outside of that folder and then renames, because an agent could swap a
  folder for a link while `tar` writes. A cut-off import is put right by the next `hm account`.
- An unknown account is refused unless you ask for a new one, because a typing mistake would
  otherwise look like a lost login.
- `agy` runs with another `HOME`, so the Git settings are named by `GIT_CONFIG_GLOBAL`.

## Agents that work together

`guest/acpx` is a wrapper around the real [acpx](https://github.com/openclaw/acpx), a command line
client for ACP. A coordinator calls it like any other command, and acpx keeps one
background process per conversation until 5 minutes after its last job.

- **Why not `claude -p` and the like:** they forget the conversation, and each works differently.
- **Why a wrapper:** acpx finds its settings and conversations through `HOME`, and Antigravity
  has another one. The wrapper sets `HOME`, writes hm's tools and accounts into acpx's
  settings on every call, and becomes the real acpx. New accounts work at once. Entries that
  you add or change in `~/.acpx/config.json` stay; if you give one an `env`, hm's other names
  for that account get it too, because acpx refuses them otherwise. **Rejected:** a fixed settings file, which knows no
  accounts, and `.acpxrc.json` in the project, which dirties the repository.
- **Names:** `claude@work` and `claude-work`, because Qwen takes `@work` in a prompt for a
  file. A bare name is always the account `default`. **Rejected:** the caller's account, since it
  would be unclear who pays. An unknown account is refused with the list of accounts; acpx
  would look for a program of that name and give a confusing error.
- **Keys:** Claude and Qwen pass on what their account's settings set, and Qwen also the `.env`
  of the project. A worker would then use the caller's key, or the app's. So a worker gets the
  variables that the container was started with, which `boot.sh` copies to `/run/hm-environ` because `dev`
  cannot read them from the first process, and of the caller's only the terminal's,
  the language and the project's name. To give a worker a variable, put it in its
  account's settings, or in `env` in `~/.acpx/config.json`. **Rejected:** removing what the
  settings files name, which missed comments and `.env` files, and a list of key names.
  Qwen as a worker still reads the project's `.env` itself, as it does without `acpx`.
- **`.acpxrc.json`:** acpx takes settings from this file in the project, and they win. It comes
  with the repository, so the wrapper refuses to go on if it does more than set time limits,
  formats, stricter permissions or agents under other names. A warning would come too late: the
  worker's key could already be sent somewhere else.
- **Fixed command:** the entries call `/opt/hm/launch`, as in 0.2.5. acpx finds a saved
  conversation by the exact command, so this path has to stay.
- **Conversations** are in `/home/dev/.config/acpx`, in the project's home volume. In the
  accounts folder, projects would see each other's.
- **Restarts:** acpx leaves locks behind when a container stops, and cannot tell that their
  process is gone. The wrapper deletes those from another boot or process namespace, or older than
  the container's first process. The namespace number alone can repeat.
- **Sandboxes:** a tool's terminal sandbox can block the network, workers would end with the
  sandbox, and the locks of live workers look old. The first process of a project's
  container is `docker-init`; if it is not, the wrapper refuses.
- **Permissions:** hm sets no default. The coordinator passes `--approve-all` or
  `--approve-reads`, so it shows in the command. acpx can only refuse what a tool asks. The ACP
  adapter starts Claude in auto mode, where Claude decides and does not ask, so `claude-worker`
  starts a worker's Claude in the mode that asks, also if the account is set to `acceptEdits` or
  `bypassPermissions`. Commands that an account's own settings always allow stay allowed, and so
  do Qwen's in its `yolo` mode. **Rejected:** `set-mode default` in the
  skill, which an agent can forget.
- **Workers cannot start workers.** That avoids endless chains and surprise costs. It is a
  guard, not a security barrier.
- **acpx is one of the shared tools,** but pinned in `guest/tools/acpx.json`: small versions change its command
  line, and the wrapper and the skill depend on that. `hm update tools` brings the version that the installed
  `hm` was tested with. A project that has an older `hm` still starts the acpx of that one, so `hm update tools` keeps
  each version that a kept `hm` names.
- **Isolated projects** work the same, with only their own accounts.
- **The skill `hm-agents`** tells the tools all this. It is linked where each one looks:
  `/etc/claude-code/.claude/skills`, `/home/dev/.agents/skills`, and `.agents/skills` in each
  Antigravity account. **Rejected:** lines in `CLAUDE.md` or `AGENTS.md`, which cost tokens in every
  turn and belong to the user.

## Messages between Claude Code sessions

Each Claude Code session has an inbox, a socket in `/tmp/cc-socks`. Claude's `SendMessage` tool takes the
address of one, `uds:PATH`, also of a session with another `CLAUDE_CONFIG_DIR`, and the answer comes
back the same way. But `ListAgents` and names know only the caller's account. So `hm-msg ls` only
lists, and Claude Code sends. Then its own rules hold: it names the sender and says whether that session skips permission
questions, the receiver checks who is connected, holds the message for its user if the two do not match, and
the sender hears of that.

- **Rejected:** a `send` command. The form of a message is not documented, and a message from
  another program lacks what the receiver goes by. **Rejected:** an MCP server, which costs context in every session.
- **Who is here:** all projects but the isolated ones share the accounts folder, so its session files also come from other
  containers. Two containers can have the same process ID, the same socket path and the same file,
  and the later one overwrites it. So `hm-msg` starts from the sockets that are open in this
  container, and asks the kernel which process answers there. The file only adds the name and the status, if it is
  about that very process: same PID namespace, start time and socket. Else the name is unknown, and the address still works.
- **Not documented:** the folder `cc-socks`, and those fields of the session file. `SendMessage` with a `uds:` address
  is what Claude Code uses for replies, but its documentation does not promise it for a first message.
  `packaging/messages.sh` does all of it with the newest Claude Code, and fails if a new version changes it.
- **Workers of `acpx`** have an inbox too, but are not listed, and get no list: `acpx` is the way to them. That is
  a guard, not a barrier. `claude-worker` also takes `SendMessage` and `ListAgents` away from a worker's Claude. Claude does
  not ask before it sends, so a worker that may only read could have a session that runs commands without asking change
  files for it. With `--approve-all` a worker has a shell, and this stops nothing. Its own subagents still
  work, but it cannot continue one that has finished.

## What is new in 0.2 reaches old projects

Agents run in a project for days, and in 0.2 a new image needs a new container, which ends them. So since 0.2.8 its scripts bring
everything that needs no restart into the running container of an older 0.2. They are in the package, so an old project beside 0.3 gets it too:
with `hm up`, and with `hm run`, `hm enter` and `hm acp` if it is missing. How they do it is in `docs/design.md` of 0.2.9. What matters here:

- **When:** only with a command that you give for that project, or `hm update` (below). The install of 0.3 and `hm setup` bring nothing.
- **What is still there after it:** the container, the agents in it with what they started with, and its old files in `/opt/hm/additions/before`.
  What was brought is in the container, so after `hm down` and `hm up` it comes again.
- **To try again**, those scripts name `hm update`. So when you type that and there is no newer `hm`, it lets them
  look at every old project that runs. `--plan` and `--finish`, which an older `hm` runs around the install, do not. **Rejected:** naming
  `hm up` instead. It also makes a container again if its settings have changed.
- **`hm up` asks before that** since 0.2.9, if the project runs. For a command of 0.2, `hm` turns into those scripts (`exec`), so they have your terminal and
  the question reaches you. Where `hm` runs them for itself, they have no terminal and would restart without a question. So it does that only for `--finish`,
  which restarts nothing, and for a project whose container is gone.
- **A move** takes the home folder, the accounts and the Git logins, not what was brought: a new project has all of that already.
  The conversations of `acpx` workers are in the home folder, so they come along, also those of a project that got `acpx` this way.
- **`hm ls`** shows the 0.2 that made an old project, also after it got something newer. That needs no look into the project.

## Git logins

They are in the project's home volume, below `/home/dev/.config`.

- **Why per project:** an agent should reach only the repositories its project needs.
- Saved logins (`--save`) are files on the host that no project mounts. `hm` copies one into a
  project when you say so.
- Tokens come from a hidden prompt or `HM_GIT_TOKEN`, and travel on stdin. **Rejected:** a token
  option, which ends up in shell history and process lists.
- `gh` keeps the login for GitHub. Gitea and Forgejo use Git's `store`, so pushes work even if `gt` or
  `fj` cannot log in.
- A login made with `gh`, `gt` or `fj` directly works for `git` too. `guest/git-login` is a
  credential helper in the container's system Git config. It stays silent for a server that `hm git`
  logged in to, reads `fj`'s key file (`fj` has no helper), and passes the question on to `gt` or
  `gh`, but only for servers they are logged in to. It answers for exactly one host and port.
  - `fj` does not store whether a login is for http or https, so `git-login` notes it when the
    login is made for `http://`. All others are used only over https. A token never falls back to
    http. A login that `fj` made for `http://` before 0.2.3 has no note, so it needs `hm git` once.
  - `gt auth login` gets `--credential-store file`, because there is no desktop keyring.
  - Git deletes a login that a server refuses, and then says only "could not read Username", as if there never was one. So
    `git-login` answers Git's `erase`, and a question that it has no login for, with the `hm git` command to run. It does that only for servers
    with a sign of an earlier login: a note that `hm git` leaves in `hm-servers`, a login of `fj`, `gt` or `gh`, or, from 0.3.0,
    the entry for that server in Git's settings.
- There are no SSH keys inside. Git's `url.*.insteadOf` sends SSH addresses over HTTPS, only for
  servers the project is logged in to. The SSH port comes from the server's API. A server may only
  name its own host or one below it, so it cannot claim the addresses of GitHub or of a stranger
  under the same `co.uk`. A neighbour such as `ssh.example.com` for `git.example.com` is therefore not
  rewritten; it needs a `git config` line by hand. If two servers share a host name, the newest
  login gets `git@HOST:`.
  - `launch` starts `gh`, `gt` and `fj` through `git-login`, which does this after a login. Each
    server is done once, so what a user removes stays removed until the next login there.
    `~/.config/git/hm-servers` keeps these notes.
- `hm git` and `hm init` ask the same questions with the same code, `hmlib/gitcmd.py`. An existing
  `origin` is changed only after asking, and `hm` never commits, fetches or pushes by itself.

## Ports

Docker cannot add a port to an existing container. So `hm set app port+=3000` starts a small container that
listens on the host and forwards to `portd.py` in the project, which connects to
`127.0.0.1:PORT`.

- **Why through `portd.py`:** many dev servers listen only on `localhost`, which nothing outside
  the container can reach.
- `portd.py` can be reached from the host and from the project's own network, not from other
  projects.

## Memory

No cap by default, at the maintainer's request. Docker cannot remove a cap from a running
container, so `none` after a cap means all the memory and swap the machine has.

## Process limit

A project can have 16384 processes and threads. They count together with those of its own Docker, which is in
the same container. The limit stops one project from exhausting the machine (inferred). Old projects had 2048 until 0.2.6. Their next `hm enter`, `run`, `acp` or `up` raises that
with `docker update`, in the running container, because another value in their Compose file would replace it.

## hm window

tmux runs inside the project, so it does not matter how you connect.

- **Why:** when a connection drops, `docker exec` leaves the program running with no way back, and
  it freezes once its output fills up.
- One session holds the windows, and nobody attaches to it. Every device gets a session of its
  own in the same group, which goes away when the device does.
- New windows start `manager.py`, the chooser. It starts tools as its children, without `TMUX` in
  their environment, so an agent's `tmux kill-server` does not end your workspace.
- **Continuing after a restart:** the chooser keeps a small record of what runs in each window.
  `boot.sh` writes a new ID at every container start; a record with another ID was cut off. It is
  offered, never started by itself. If continuing fails, the record stays for another try. It also stays after every
  end with an error, if the tool named a conversation that exists. Not after exit code 130 (Ctrl-C), because it is not known how Qwen
  and Antigravity end normally.
- **Claude deletes conversations** that nobody used for 30 days. The chooser sees that the file is gone, but only says so if the tool had
  reported a title or a filled context before: a conversation without a message never had a file.
- **Out of memory:** the chooser compares `oom_kill` and `oom` in the project's `memory.events` before and after a tool. Both grow at the project's own cap,
  only the first one when the machine has no memory left.
- **A tool can end while you type into it,** and the chooser acts on single letters. So after an end with
  an error, it drops all keys until none came for a second.
- **A stop from another device** ends tmux before it can clean up your terminal. `hm window` does that then, and says why the windows closed.
- **A window keeps its number** (`renumber-windows off`), because another device can close one at any moment.
- The prefix is `Ctrl-\`, because the harnesses use tmux's usual `Ctrl-b`.
- **Safe text:** `#(...)` in a tmux format runs a command, so names, models and titles are
  reduced to safe characters or quoted first. A test checks every file that tmux reads.
- **One `guest/bar` for each device** keeps running and prints a line when there is news: Git, CPU,
  memory, time and usage. A new process every two seconds would cost far more. tmux knows the widths,
  so it chooses what fits.
- **Git in the bar:** the branch is read from `HEAD`. Only the sign for changes runs `git status`, without
  the hooks, filters and other programs that a repository can name in its settings.
- **Skins** only hold colours and symbols. The default, One Dark, has the look of the tmux2k theme, which is
  GPL-3: nothing was copied from it, and nothing may be.
- **The clock** needs the time zone of the machine. `hm window` hands it over as a rule such as
  `EST5EDT,M3.2.0,M11.1.0`, because the image may have no list of zones. In an isolated project, tools and
  shells do not get it. That is no secret kept: a program that looks into the workspace's tmux can still find it.

## Usage bar

Claude Code hands its status line command the model, context and limits. `usage.py` is that
command. It writes the numbers next to the account, and `guest/bar` prints them for the window
you look at.

- If you have a status line of your own, `usage.py` runs it and shows its output.
- Nothing is asked from a server, and nothing is guessed. What a tool does not report is left
  out. A limit whose reset time has passed is shown as unknown.
- **Workers report nothing,** because ACP has no status line. But `launch` notes every start of an account in
  `~/.hm/used`. A `+` marks limits that are older than that: they can only have gone up.
- **Cost** is only shown for the conversation in the window. Tools report no cost of an account.

## ACP over `docker exec`

`hm acp` runs `docker exec -i`, so the editor talks to the harness on stdin and stdout. There is
no extra port, server or login. A TTY would change the bytes and break the JSON.

## New models for Qwen Code

Qwen Code asks a custom server for its models only during `/auth`. So `launch` starts
`guest/qwen-models` before each Qwen, also over ACP and for a worker of `acpx`. It returns at once, and goes on in the background:
it asks `GET .../models`, never a model, and adds what is new to the account's
`settings.json`. A running Qwen in a terminal reloads that file by itself; an open ACP session does
not, but the next one has the new list.

- **Which servers:** those in `modelProviders` with OpenAI's protocol, a `baseUrl` and an `envKey`. Not
  those that Qwen set up from its own list of providers (`providerMetadata`), because it updates
  them itself, and not image, video or voice models. Also not a server with `customHeaders` in one of
  its entries, because a new model would need them too, and not a key or address with a `$NAME` in it.
- **Which entries:** what `hm` adds has `addedByHm` with the values it wrote. An entry is changed or
  removed only while it still has exactly those, so an edited one belongs to the user. A model that
  the account's settings use (`model`, `fastModel`, `modelFallbacks` and so on) stays even if the server has
  dropped it: without the entry, Qwen would take one with the same name at another server. A model you
  delete by hand comes back at the next start; an account with a file `.hm-keep-models` is left alone.
- **Equal names on two servers:** `/model` saves the address with the name. A name without an address, as
  after `--model`, means the first entry with it, in the order of the blocks in `modelProviders`. So a new
  model is left out if its name already means a model in a later block, one with another protocol, or the
  selected one at `security.auth.baseUrl` or `OPENAI_BASE_URL`. `qwen-models --now` says so. Two cases remain:
  an entry you write by hand after `hm` added the same name for another server, and `--model` with a name
  that is in no list. Choose the model in `/model` there.
- **The key** is looked up like Qwen does: environment, the account's `.env`, `settings.json`. The
  project's own `.env` is skipped, because its key can belong to another server. Redirects are
  not followed, and a proxy is used only for https. No message or process argument has the key.
- **The answer is not trusted:** at most 10 seconds, 1 MB and 1000 models, and only plain names. Qwen
  replaces `$NAME` in its settings, so a model with such a name could read a key.
- **The file** is replaced in one step, under a lock against other starts. Qwen does not know that lock,
  so the file is compared once more just before; only a change within that last instant could be lost.
  Mode, indent and line ends stay; a file that is all on one line gets more lines. Files that are
  read-only or have comments or mistakes are not touched.
- **It touches the file again** after 5 and 20 seconds: Qwen reads its settings about half a second before it
  starts to watch them, and would miss an answer that comes in between.
- **Python, not Node:** every project has `python3`.
- **Rejected:** waiting for the server before Qwen starts, and `jq` with `curl`, which cannot do most of this.

## The command line

Twelve commands in four groups. What was a command and is only a detail of another one became an
option or a word of it: `hm setup --check`, `hm update tools`, `hm set app port+=3000`.

- **Users see projects.** No message names a container, volume or network, and no Docker message
  appears in normal use. When something unexpected fails, Docker's own text comes after a sentence
  from `hm`.
- **A project starts when it is used,** so there is no command to start one.
- `hmlib/ui.py` is the only file that prints. On a terminal it adds colour, signs and line breaks. In a
  pipe, with `NO_COLOR` or with `TERM=dumb` it is the same text with nothing added. Below 60
  columns a table becomes a list. A command in a message is never broken, because people copy it.
- Results go to stdout, and questions and messages to stderr.
- The commands of 0.2 are in `hmlib/oldcommands.py` until at least 1.0. They name the new command only when
  stderr is a terminal, so scripts see no difference.
- **Before something ends, `hm` names what runs:** tools, shells and what runs in them, also in `hm window`, programs in the background, and services in the
  project's Docker. If it cannot look, it says "something" and not "nothing".
- **Disk space:** something new needs 10 GB free, because a full disk stops every database. A project that exists needs only 3 GB. When there is less, `hm`
  first names what frees space and loses nothing, and `hm rm` last.
- **`hm ls`** asks the Docker of every running project at the same time, each for at most 5 seconds. Only the
  exit code counts, because root in a project can print anything. Without an answer in the project's first
  minute it says `starting`, after that `not answering`.
- **Tab:** the shell files in `completion/` only ask `hm __complete LINE` and show its answer, so all
  three shells know the same. `hmlib/complete.py` reads files and never asks Docker, because it has to
  answer at once. So it does not know the accounts of an isolated project or of one from 0.2. It passes on only names
  of plain characters.

## Settings

One JSON file per project, outside the project so agents cannot change it. It is checked on
every load and never executed. Settings of a newer `hm` that this one does not know are kept. It also holds the project's version, see above.

## Updates and stored data

`hm update` is the one way to a newer `hm`.

- **The new version decides.** Only it knows what it needs. So the old `hm` unpacks the new package
  and runs its `hm update --plan` before the install. If something is in the way, nothing is
  installed. After the install the new `hm` runs `--finish`. In 0.3.0 both only say what happens to old projects.
- **It changes no project.** Each one keeps its version of the scripts, see "Every project has its own version".
- **Back to 0.2 is refused while `hm-docker` is on**, by `install.sh` and by the package's `prerm`: 0.2 has no commands
  for new projects. Back to an older 0.3 works.
- **Rejected:** moving data in the package's `postinst`. It runs as root, cannot ask, and does not
  know whose projects these are.

## Moving a project from 0.2

`hm update PROJECT` and `hm update --undo PROJECT`, in `hmlib/move.py`.

- **One file decides.** With `projects/NAME.json` a project is new, without it old. A move writes that file as
  its last step, and going back sets it aside before the old side starts. So a cut at any moment leaves the project
  on one side, and running the command again finishes it.
- **Both sides never run at once**, because they share the folder. The new container exists before the file
  does, and Docker starts it again with the machine. So a mark, `moving/NAME.unfinished`, is there during a move,
  and before an old project is used `hm` looks for it, waits for a move that goes on, and stops what a dead one left.
  A new project that came from 0.2 does not start while its old containers run. `hm` does not stop those without
  asking: only someone who started them by hand can be the reason.
- **Going back starts the same containers.** One exception: with Docker 28.0.4 on Ubuntu, the private Docker of 0.2
  cannot start a second time ("rootlesskit: operation not permitted"), also after a restart of the machine's Docker.
  It seems that a privileged container gets its AppArmor profile only when it is made. Docker 29 does not have
  this. `hm` then removes only that container and lets the scripts of 0.2 make it again. Its data is in volumes.
- **Sign-ins are never copied**, not even into a temporary file. A refresh token works once, so of two copies the
  first one to use it logs the other out. `SIGN_INS` in `move.py` has the file names; a new tool needs a line there.
- **The accounts volume is read while other old projects write to it.** `tar` ends with 1 then, which is fine. The
  end of the copy is checked. The container for this uses an image of 0.2 that is there, sees only that volume,
  read-only, and has no network.
- **Merging:** what is missing is added. A file that is an unchanged beginning of the old one is replaced by it,
  which is what a conversation is that went on in the old setup. In all other cases the new one stays, and the old one
  goes to `from-0.2`. The accounts folder is only written through open folders, without following links.
- **Rejected:** carrying changes back, or a second time. That needs a merge of settings and logins for a rare case.
- **Rejected:** changing the owner of files that containers wrote into the folder. It would break the way back.

## Fedora: firewalld and SELinux

firewalld has its own nftables table. It refuses what no zone of it allows, even when iptables has accepted it. So:

- **`hm-fw` adds one zone**, `/etc/firewalld/zones/hm-projects.xml`, with every bridge of `hm` in it (`hmbr+`) and the target
  `ACCEPT`, as Docker does for its bridges. It lets projects out. What keeps them apart is still `HM-FORWARD`.
- **The machine itself is closed.** The target also counts for servers of the machine, so with it alone projects reached what firewalld hides from
  the network. That was so in 0.3.0, and still is for containers of the machine's Docker. Now the zone allows names (DNS) and has a rich
  rule that refuses the rest. Its priority, 32767, puts it behind everything that the owner allows in the zone, so `--add-port` opens
  a port. It counts for new connections to the machine only. With such a rule there is no need for a policy of `hm`'s own, which firewalld would only take up
  with a reload.
- **IPv6:** projects have none, but root in one can give itself an address on its bridge. The rule in `trusted` is for `hm`'s IPv4 addresses only, as that zone may
  have interfaces of the owner. So one rule of `ip6tables` drops what comes from `hm`'s bridges to the machine.
- **`hm` never reloads firewalld.** firewalld takes up a new zone only then, but a reload drops every rule that the owner
  has not saved. So until the owner, an update or a reboot does it, its zone `trusted` has the bridges, in memory only. There
  they are called `hmb+`: one name in two zones is a conflict, and `firewall-cmd --runtime-to-permanent` could save it. The two rules for the machine
  itself are there too, for `hm`'s addresses only.
- **While firewalld runs, `hm-fw` gives it the zone with `firewall-cmd --permanent`.** It does not notice a file that something else
  puts into its folder, and would later write over it. This needs no reload.
- **`hm`'s Docker does not see firewalld.** Docker makes a zone and a policy there and reloads it, also when it writes no
  firewall rules. A drop-in for `hm-docker.service`, only in the `.rpm`, gives it an address for D-Bus where nothing is.
- **Refused:** direct rules, and `FirewallBackend=iptables`. In both cases a reload of firewalld empties iptables. Docker writes
  its rules again at once, but `hm`'s would be gone for up to half a minute each time.
- **Ports** of new projects go through `docker-proxy`, a program on the machine. So firewalld counts for them, as ufw does.
- **`hm setup --undo`** removes the zone file, also with ports that you added to it, and what is in `trusted`. In memory, the empty zone stays until the next reload.

**SELinux stays enforcing, but does not hold back what is in a new project.** `hm-docker` runs without Docker's option
`selinux-enabled`, as Docker's own packages do. The user namespace and seccomp hold projects back, as on Ubuntu. There, a project
without Docker inside also has Docker's own AppArmor profile, and on Fedora nothing takes its place. In return,
no label of a file changes, other programs keep their access, and files that were moved into the folder can be read.

- **Rejected:** Docker's `:z` and `:Z`. They change the label of every file in the project folder, and other confined programs
  could no longer use it. 0.2 does that with Fedora's own Docker.
- **Rejected:** a rule in firewalld's `docker` zone. It belongs to the machine's Docker.
- **Rejected:** a policy module of `hm`. It would have to follow each new Fedora.

## Packaging

A `.deb` for Ubuntu and an `.rpm` for Fedora put everything in `/usr/share/harness-manager`.
`packaging/build-deb.sh` fills one folder and makes both from it, so they cannot differ. Only the `.deb` adds the
AppArmor profile, only the `.rpm` the drop-in for firewalld, and zsh looks for its completion in another folder on each. The `.deb` cannot install Docker from
`postinst`, since apt holds its lock then, so `hm setup` does that. Both raise the kernel's limit
on file watchers, which all projects share, and never lower it. They bring `hm-docker.service`, which
stays off until `hm setup`. An update never restarts it, only the small `hm-fw.service`, so that the
firewall rules of the new version hold. Removing the package stops both and keeps the data.
The build takes the scripts of 0.2 from the tag in `v02` of `build-deb.sh`.

`install.sh` and `hm update` check a SHA-256 file from the same release: that catches damaged downloads, not a
compromised release. In that file, every line but the one for `harness-manager.deb` starts with `# `. `sha256sum`
skips those, and `hm update` in 0.2.2 to 0.2.5 stops unless the check gives exactly that one line.

- **Both packages refuse** to replace an 0.2 that is newer than the one they bring, and a step back to 0.2 while `hm-docker` is on.
  An `.rpm` is not asked before an older one replaces it, so it has a trigger on its own name for that. `install.sh` checks it too.
- **Supported systems:** Ubuntu and Fedora, no more, so that CI can test all of them. `install.sh` stops on systems
  without `apt` that are not Fedora. It does not stop on Debian and its relatives, where the `.deb` may work.
- **Rejected:** `rpm -U` instead of `dnf install`. It is faster but does not install what the package needs.

## Docker group without a new login

A terminal opened before `hm setup` does not have the `docker` group. `hm` then restarts itself
with it, using `sg`, or `sudo` to the same user where `sg` is missing (Ubuntu 26.04) or drops the
group again (Debian 13). `sudo` clears the environment, so `docker.join_group` lists the names of
the variables to keep; add new ones there. Never pass values that way, because a token would
show in process lists.
