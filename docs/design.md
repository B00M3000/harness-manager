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
hm-accounts               harness logins, shared by all projects
hm-PROJECT_git-auth       Git identity and logins, conversations with workers, one project
hm-PROJECT_docker-certs   TLS client certificates (read-only in the project container)
hm-PROJECT_docker-data    images and containers built by agents
```

## One long-running container per project

`compose.yaml` starts a container that runs `sleep infinity`. Every session is a
`docker exec` into it, so several harnesses share one environment. It has all
capabilities dropped, `no-new-privileges`, an optional memory cap and a limit of 16384
processes and threads.

- **Why:** an agent can edit only the project folder, not the home folder. The
  process limit stops one project from exhausting the machine (inferred).
- **`compose.yaml` still says 2048 processes**, and `hm` raises that with `docker update` after each start.
  Another value in the file changes Compose's hash of the container, so the next `hm up` would
  replace it and end the agents in it. A higher limit that you set with `docker update` stays until
  the container is replaced. The sidecar has no limit from `hm`, only systemd's
  default for each container: 15 % of what the machine can run, about 17000 with 16 GB of memory.
- **`hm up` asks before Compose replaces a running container**, the project's or its sidecar's. Compose does that if the hash of
  the settings differs from the container's label `config-hash`, or if the image is another one. The reasons are often not
  yours: a newer `hm`, a newer Compose that counts the hash in another way, or `hm init` of another
  project, which can build the same image. So `hm` does not compare settings itself: it asks Compose for the hashes
  (`docker compose config --hash '*'`) and compares them with the labels. `docker update` does not change the labels.
  Tested with Compose 2.24.6, 2.29.1, 2.29.7, 2.40.3, 5.0.0 and 5.8.1, each after each: `hm` said every time exactly what Compose then
  did, with the older image store. From 2.29.1 to 2.29.7 the hash of a project with a private Docker changed, and to and from 5.0.0 every hash.
  Compose has reasons that are not in the hash: a network that was disconnected, or one with another hash of its own. The second one stops
  containers even with `--no-recreate`. So `hm up` does not call Compose if everything runs as it should, or after a no, and what
  is new comes as with `hm update`. If only the sidecar is not as it should be, Compose does not hear of the project's container (`up --no-deps docker`).
- **What `hm up` calls the same image.** With the image store of a new Docker 29 (`docker info` shows `io.containerd.snapshotter`), an image's
  ID also covers notes about its build, and is another one after a build that changed nothing. Compose compares that ID up to 5.3, and
  since 5.4 the digest of the part for this system. So after an update of Compose it makes every container again, for the same image.
  `hm` takes an image as the same if the ID or that part is the same, and does not call Compose then. If the project's container has to be
  made again, and the sidecar does not, it uses `up --no-deps agent`. Tested with Compose 2.40.3, 5.3.1, 5.4.0 and 5.8.1, each after each, on
  Docker 28 with the old store and on Docker 29.4.2 and 29.10.2 with the new one. Not covered: a `docker` without
  `docker image inspect --platform`, such as 28.0.4, together with Compose 5.4 or newer and the new store. There, `hm up` still asks after each build.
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
systems (tested on Fedora 44 and 45). Where Docker's SELinux support is on, Docker gives the folder
the type `container_file_t` at every start of a container, and the project container
runs as `container_t`: it can read the project, but not files with
the label of your home folder. The sidecar is privileged, so it runs as `spc_t`, which SELinux does not confine.

- **Docker from get.docker.com has that support off**, also on Fedora. Then the project
  container runs as `spc_t` too, and folders keep their label. `hm` leaves this as it is.
- **A file moved into the project** keeps its old label (`user_home_t`), so the container
  cannot read it until the next start or a `chcon`. Copied and new files get the right one.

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
  `/home/dev`. `GH_PATH` makes Git call that `gh` wrapper too.
- The `hm-accounts` volume is shared by all projects, so you log in once (inferred).
  The cost is that every project can read every harness login. Per-project logins
  are on the roadmap.
- Accounts are chosen by `harness`. Plain `claude`, `qwen` or `agy` in an `hm enter`
  shell uses the `default` account; for another one, use `harness claude@work`.
- Known gap: `hm enter PROJECT -- agy` skips the shell function that does this for
  `agy`, so that login stays in the container. Use `hm run PROJECT agy`.

## Agents that work together

`acpx` in the image is a wrapper around the real [acpx](https://github.com/openclaw/acpx), a command line
client for ACP. A coordinator calls it like any other command, and acpx keeps one
background process per conversation until 5 minutes after its last job.

- **Why not `claude -p` and the like:** they forget the conversation, and each works differently.
- **Why a wrapper:** acpx finds its settings and conversations through `HOME`, and Antigravity
  has another one. The wrapper sets `HOME`, writes hm's tools and accounts into acpx's
  settings on every call, and becomes the real acpx. New accounts work at once. Entries that
  you add or change in `~/.acpx/config.json` stay; if you give one an `env`, hm's other names
  for that account get it too, because acpx refuses them otherwise. **Rejected:** a fixed settings file in the image, which knows no
  accounts, and `.acpxrc.json` in the project, which dirties the repository.
- **Names:** `claude@work` and `claude-work`, because Qwen takes `@work` in a prompt for a
  file. A bare name is always the account `default`. **Rejected:** the caller's account, since it
  would be unclear who pays. An unknown account is refused with the list of accounts; acpx
  would look for a program of that name and give a confusing error.
- **Keys:** Claude and Qwen pass on what their account's settings set, and Qwen also the `.env`
  of the project. A worker would then use the caller's key, or the app's. So a worker gets the
  variables that the container was started with, and of the caller's only the terminal's,
  the language and the project's name. To give a worker a variable, put it in its
  account's settings, or in `env` in `~/.acpx/config.json`. **Rejected:** removing what the
  settings files name, which missed comments and `.env` files, and a list of key names.
  Qwen as a worker still reads the project's `.env` itself, as it does without `acpx`.
- **`.acpxrc.json`:** acpx takes settings from this file in the project, and they win. It comes
  with the repository, so the wrapper refuses to go on if it does more than set time limits,
  formats, stricter permissions or agents under other names. A warning would come too late: the
  worker's key could already be sent somewhere else.
- **Fixed command:** the entries call `/opt/hm/launch`, a link to `harness`. acpx finds a saved
  conversation by the exact command, so this path has to stay.
- **Conversations** are in `/home/dev/.config/acpx`, in the project's `git-auth` volume. In
  `hm-accounts`, projects would see each other's.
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
- **Who is here:** all projects share the accounts folder, so its session files also come from other
  containers. Two containers can have the same process ID, the same socket path and the same file,
  and the later one overwrites it. So `hm-msg` starts from the sockets that are open in this
  container, and asks the kernel which process answers there. The file only adds the name and the status, if it is
  about that very process: same PID namespace, start time and socket. Else the name is unknown, and the address still works.
- **Not documented:** the folder `cc-socks`, and those fields of the session file. `SendMessage` with a `uds:` address
  is what Claude Code uses for replies, but its documentation does not promise it for a first message.
  `hm-msg-image-test.sh` does all of it with the Claude Code of the image, and fails if a new version changes it.
- **Workers of `acpx`** have an inbox too, but are not listed, and get no list: `acpx` is the way to them. That is
  a guard, not a barrier. `claude-worker` also takes `SendMessage` and `ListAgents` away from a worker's Claude. Claude does
  not ask before it sends, so a worker that may only read could have a session that runs commands without asking change
  files for it. With `--approve-all` a worker has a shell, and this stops nothing. Its own subagents still
  work, but it cannot continue one that has finished.

## What is new reaches running projects

Agents run in a project for days, and a new image needs a new container, which ends them. So `hm` brings
everything that needs no restart into the running container of an older `hm`: at the end of `hm update`, in `hm up`,
and in `hm enter`, `hm run` and `hm acp` if it is missing. The file `additions` is the list, `additions.sh` is
the part on the host, and `bring` runs inside.

- **Which projects:** running ones with Compose's labels of `hm`, whose image and record are not from this `hm` or a newer one.
  `/opt/hm/additions/record` says what was brought and by which version. It is in the container, so a new
  container from the old image has none and gets everything again.
- **How:** the files go in as a tar over `docker exec`. The container has no capabilities, so its root cannot write files of `dev`:
  the link and the line in the home folder are made by `dev`. Everything is made ready first in `/opt/hm/additions`, then each file gets its
  place with a rename, in an order in which every step works. A script that is running keeps its old file.
- **acpx** is 42 packages. `acpx-packages` has their versions and the SHA-512 that npm has for them. The machine
  downloads them from npm's registry once, checks them, and keeps them in `~/.cache/harness-manager`. The container needs no npm.
  In a project, acpx's folder has its version in the name, so a worker that is running is not disturbed by a later one.
  A project that has this version already downloads nothing. **Rejected:** putting it in the `.deb`, which would grow from 0.05 to
  13 MB for each processor; and running npm in the container, which not every base image has.
- **Checks:** each word in the list has commands that must work as `dev` in the project. If one fails, the old files come back from
  `/opt/hm/additions/before`, and all is done once more without that word.
- **A full disk** must not hide a failure or keep the old files from coming back. So the result of a check is its exit code and
  not a file, the record is written before `busy` goes away, and old files come back with a rename.
- **Cut off:** Ctrl-C before the first rename leaves the project as it was. After that, the rest takes a few seconds and runs in
  a process group of its own, so Ctrl-C or a closed terminal does not reach it. After a power cut, a file `busy` shows how
  far it was, and the next `hm` command puts the old state back and starts again. Until then every
  program works, old or new.
- **Memory:** the checks start the tools once, and a project can be at its limit. So everything that runs there for this
  offers itself first (`oom_score_adj`): the kernel ends a check, not an agent.
- **Several `hm` commands** wait for each other with a lock on the host. The later ones then find nothing to do.
- **To try again**, `hm` names `hm update`, not `hm up`: `hm up` also asks for a restart if the settings have changed.
- **Time:** a project that has everything costs one `docker inspect` and one `docker exec` per command. What did not work is tried again by `hm up`
  and `hm update` only; a download also by the others, after 10 minutes.
- **Git:** the new credential helper works at once for agents that are running. SSH addresses are sent over HTTPS only if the
  project has no SSH key of its own in `~/.ssh`.
- **What cannot come this way:** newer coding tools, a new base image or packages, ports, and settings of the container.

## Git logins

`/home/dev/.config` is a volume per project (`git-auth`). It holds the commit
identity and all Git logins.

- **Why per project:** an agent should reach only the repositories its project
  needs.
- GitHub uses `gh` as Git's credential helper. Gitea and Forgejo use Git's `store`
  helper for that server, so pushes work even if `gt` or `fj` cannot log in.
- A login made with `fj`, `gt` or `gh` directly works for `git` too. `git-login` is a
  credential helper in the image's system Git config. It stays silent for a server that
  `hm auth` logged in to, reads `fj`'s key file (`fj` has no helper), and passes the
  question on to `gt` or `gh`, but only for servers they are logged in to. It answers for
  exactly one host and port.
  - `fj` does not store whether a login is for http or https. The `fj` wrapper notes it when
    the login was made for `http://`. All others are used only over https, and nothing
    falls back from https to http, so the token cannot leak that way. An `http://` login made
    before 0.2.3 has no note, so it needs `hm auth` once.
  - `gt auth login` gets `--credential-store file`, because there is no desktop keyring.
  - Git deletes a login that a server refuses, and then says only "could not read Username", as if there never was one. So
    `git-login` answers Git's `erase`, and a question that it has no login for, with the `hm auth` command to run. It does that only for servers
    with a sign of an earlier login: a note that `hm auth` leaves in `hm-servers`, a login of `fj`, `gt` or `gh`, or, from before 0.2.9,
    the entry for that server in Git's settings.
- SSH addresses are sent over HTTPS with Git's `url.*.insteadOf`, only for servers the
  project is logged in to. The SSH port comes from the server's API (`ssh_url` of a
  repository the token can see). A server may only name its own host or one below it
  (`ssh.git.example.com` for `git.example.com`), so it cannot claim the addresses of GitHub or
  of a stranger under the same `co.uk`. A neighbour such as `ssh.example.com` is therefore not
  rewritten; it needs a `git config` line by hand. If two servers share a host name, the newest
  `hm auth` gets `git@HOST:`.
  - The `gh`, `gt` and `fj` wrappers do this after a login, and `hm up` does it for logins
    made earlier. Each server is done once, so what a user removes stays removed until the
    next `hm auth` for that server.
  - `~/.config/git/hm-servers` in the project keeps these notes.
- Tokens come from `HM_GIT_TOKEN` or a hidden prompt and travel on stdin.
  **Rejected:** token options, which end up in shell history and process lists.
- `hm init` turns SSH repository addresses into HTTPS, because the container has no
  SSH keys. A port in the SSH address is dropped; the website's port comes from
  `--git-url`.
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
rootless Docker. The `.deb` (not the `.rpm`: Fedora has no such block) installs a profile named `harness-manager` that allows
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

## New models for Qwen Code

Qwen Code asks a custom server for its models only during `/auth`. So `harness` starts
`qwen-models` before each Qwen, also over ACP and for a worker of `acpx`. It returns at once, and goes on in the background:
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
- **Python, not Node:** the image installs `python3` in every base, and 0.3.0 uses it too.
- **Rejected:** waiting for the server before Qwen starts, and `jq` with `curl`, which cannot do most of this.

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
combinations are tagged with the first 12 digits of a SHA-256 of base plus packages.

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

A `.deb` for Ubuntu and an `.rpm` for Fedora put everything in `/usr/share/harness-manager`
and link `/usr/bin/hm`. `packaging/build-deb.sh` fills one folder and makes both from it, so
they cannot differ. Only the `.deb` adds the AppArmor profile. The `.rpm` needs nothing for
SELinux: its files get the label for `/usr/share`, and Docker labels the project folder.
Images are built on the user's machine because they depend on its UID, base image and
packages. The `.deb` cannot install Docker from `postinst`, since apt holds its lock
then, so `hm setup` does it, on both systems. `install.sh` and `hm update` check a SHA-256 file from the same release:
that catches damaged downloads, not a compromised release. In that file, every line but the
one for `harness-manager.deb` starts with `# `. `sha256sum` skips those, and `hm update` in
0.2.2 to 0.2.5 stops unless the check gives exactly that one line.

- **Supported systems:** Ubuntu and Fedora, no more, so that CI can test all of them.
  `install.sh` stops on systems without `apt` that are not Fedora. It does not stop on
  Debian and its relatives, where the `.deb` may work.
- **Rejected:** `rpm -U` instead of `dnf install`. It is faster but does not install what the
  package needs.

## Docker group without a new login

`hm setup` adds the user to the `docker` group, but a terminal that is already open
does not get it. So `hm` restarts itself with the group, using `sg`, or `sudo` to the
same user where `sg` is missing (Ubuntu 26.04) or drops the group again when the
user's own group is put back (Debian 13). `sudo` clears the environment, so `join_docker_group`
lists the names of the variables to keep; add new ones there. Never pass values that
way, because the token would show in process lists. The plain `docker` command still
needs a new login.
