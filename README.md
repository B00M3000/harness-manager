# harness-manager

`hm` gives every project its own Linux container with Claude Code, Qwen Code and
Antigravity CLI in it. Agents get `sudo` and their own Docker inside, and stay away
from the rest of your machine. The container is made once and kept: tools, ports and
memory change without a restart.

[Quick start](docs/quickstart.md) | [Cheat sheet](docs/cheatsheet.md) |
[Editors](docs/editors.md) | [Coming from 0.2](docs/migrating.md)

## Install

Needs Ubuntu 24.04 or 26.04, or Fedora 44 or 45. No other system is supported, also not Fedora's Atomic editions; Debian may work with the `.deb`, but that is not promised. Run `hm` as your normal user, not with sudo.

```bash
curl -fsSL https://raw.githubusercontent.com/B00M3000/harness-manager/main/install.sh | bash
hm setup       # the installer already starts this when it can ask questions
hm init        # asks a few questions, then makes your first project
```

`hm setup` shows every change and asks first. It:

- installs Docker with the script from get.docker.com, if it is missing
- adds you to the `docker` group, which is equivalent to root on this machine
- adds a second Docker service, `hm-docker`, that is only for `hm`'s projects. In it, root in a
  container is an unused user of this machine

**The Docker you already have stays as it is.** It does not restart, and its containers, images and
volumes stay where they are. `hm setup --undo` turns the second service off again and keeps its data.

It needs Docker 28 or newer and about 15 GB of free disk space. Use a machine or VM that is mainly for this, with
one `hm` user.

**On Fedora**, leave SELinux and firewalld on. `hm setup` adds a zone of its own to firewalld, `hm-projects`, and never
reloads it. Your zones, rules and the labels of your files stay as they are. Fedora's own Docker (`moby-engine`) and the one from
Docker both work. `hm setup` stops without a change if firewalld has direct rules or uses its old iptables backend.

**Services of this machine**, such as a database: while a firewall is on, new projects do not reach them, isolated ones neither. That is
firewalld on Fedora, and `ufw` on Ubuntu. Without one, both your network and new projects reach every service that does not
listen on `localhost` only. On Fedora, this opens port 5432 for all new projects, and not for your network:

```bash
sudo firewall-cmd --permanent --zone=hm-projects --add-port=5432/tcp && sudo firewall-cmd --reload
```

The reload drops firewall rules that you have not saved. Nothing else stops.

On Ubuntu a project without Docker inside also has Docker's AppArmor profile. On Fedora it has neither that nor SELinux in its place.
With Fedora's own Docker, an agent cannot read a file that you *moved* into a project of 0.2, only copied ones:
`chcon -R --reference=. .` in the project folder corrects that. New projects do not have this problem.

The installer checks the download, and installs the `.deb` on Ubuntu or the `.rpm` on Fedora. To do it by hand, download
the package from the releases page, and install it with `sudo apt install ./FILE` or `sudo dnf install ./FILE`. Releases
up to 0.2.5 have no `.rpm`.

**0.3 is a trial version at first, called `v0.3.0`.** The normal version after it gets a new number. Until that is out, the
command above installs 0.2. The one for the trial is under [Coming from 0.2](#coming-from-02), also if you never had 0.2.

### Update

```bash
hm update          # hm itself
hm update tools    # Claude Code, Qwen Code, Antigravity, acpx and the Git CLIs
```

`hm update` shows what is new, and asks first.
`hm update --check` only looks. From 0.3 on, neither restarts or changes a project: each one keeps the version of `hm` that made it.
`hm ls` shows that version, and what a project needs to get the new one. Only for running projects of 0.2, and only when there is no newer `hm`, `hm update`
brings what is new in 0.2, without a restart.

**Coming from 0.2?** See [Coming from 0.2](#coming-from-02).

## Make a project

```bash
hm init                       # step by step
hm init ~/ws/app --yes --repo https://github.com/me/app --image python --ports 8000
```

Every question is also an option; `hm init --help` lists them. Clones go to `~/ws/REPO`
unless you name a folder. The folder has the same path inside the container. It cannot be in
the folder of another project, or a system folder such as `/tmp` itself.

- **Base images:** `node`, `python`, `go`, `rust`, `java`, `ubuntu`, `fedora`, or any image
  based on Debian, Ubuntu or Fedora. The harnesses bring their own Node.
- **Tokens** are never options, as those end up in your shell history. `hm` asks for them,
  or reads `HM_GIT_TOKEN`.

## Work in it

```bash
hm window app                 # terminal workspace that survives a lost connection
hm run app claude@work        # one tool in this terminal
hm run app -- npm test        # one command
hm enter app                  # a shell
hm ls                         # all projects; hm ls app shows one in full
```

**Over SSH, use `hm window`.** If the connection breaks during `hm run`, the tool goes on where you cannot reach it any more.

Inside a project folder you can leave out the name. Every command that needs the project
starts it. `hm run` keeps your subfolder, returns the exit code, and works in scripts.

**Tab** completes commands, projects, tools, accounts and options in bash, zsh and fish. It
works in a new terminal after the install. In bash it needs the package `bash-completion`,
which most systems have.

**In scripts**, results are on stdout and messages on stderr. There is no colour in a pipe, with
`NO_COLOR` or with `TERM=dumb`. `hm ls --json` and `hm ls app --json` are for programs. Commands
that stop or remove something need `--yes`.

### hm window

`hm window` opens a workspace inside the project, built on tmux. Every new window asks what
to start: Claude, Qwen, Antigravity or a shell. If your SSH connection drops, everything
keeps running; run `hm window` again to return. Two devices can be connected at once.
The windows are as small as the smaller screen, but a device you have not touched for five
minutes stops counting while you use the other.

Press `Ctrl-\`, let go, then:

| Key | Does |
|---|---|
| `c` | new window |
| <code>&#124;</code> or `-` | split side by side, or one above the other |
| `m` | the chooser, on top of what you see |
| `d` | leave; everything keeps running |
| `x` | disconnect your other devices |
| `t`, `i` | another skin; icons on or off |
| `?` | all keys |

The first line at the bottom shows the project, its Git branch (`●`: changes that are not committed), the
windows, CPU, memory and the time.
**Boxes or question marks in it?** The icons need a [Nerd Font](https://www.nerdfonts.com), set in the
terminal you sit at. Or press `Ctrl-\`, then `i`, to turn them off.

The mouse works too, also on the window list and on `menu` at the bottom: click, scroll, drag a border,
and drag over text to copy it. Hold `Shift` (`Option` in iTerm2) for your terminal's own selection. If you
start `hm window` inside your own tmux, copied text only reaches your clipboard with
`set -s set-clipboard on` in that machine's `~/.tmux.conf`; `hm` does not edit it.

After a restart of the project
or the machine, and when a tool ended with an error, the chooser lists the conversations that were cut off. Enter continues one.
Nothing starts by itself.

**Usage:** the last line shows the account, the model, how full the context is, and
the 5-hour and weekly limits with their reset times. After that come the other accounts of
this project, with the age of their numbers. It shows only what a tool reports: most
for Claude, less for Qwen and Antigravity. Without limits, for example when an account pays per use,
it shows the estimated cost of the conversation you look at, not of the account.

Agents that work for another agent report no numbers. `12%+ 3h00m ago` means that the account was
used after its numbers came in, so it can be more by now. `qwen used 5m ago` is an account without limits.

### Accounts

The name after `@` is up to you: `claude@personal`, `claude@work`. Each account has its own
login, settings and history, and several can run at once. Without `@` it is `default`.

```bash
hm run --new app claude@work            # makes the account; log in once
hm account ls
hm account set claude@router ANTHROPIC_API_KEY    # asks for the value
hm account export accounts.gpg          # encrypted copy of all logins, for another machine
hm account import accounts.gpg
```

That file has only the accounts, no databases and no Git logins. For all of it, see
[Backup, and another machine](docs/cheatsheet.md#backup-and-another-machine).

**Claude Code deletes conversations that nobody used for 30 days**, in all projects of that account, some minutes
after you start it, and does not say so. To keep them for a year, put `"cleanupPeriodDays": 365` in
`~/.local/share/harness-manager/accounts/claude/NAME/settings.json`. The [cheat sheet](docs/cheatsheet.md#long-work) has
more for work that takes days: a restart, an update of Docker, more memory, another account.

Qwen Code asks your own server for its models only when you log in. So `hm` asks again each
time Qwen starts, in the background, and adds new ones to that account. Open `/model`
after a few seconds. Models you set up yourself are never changed. See
[how it works](docs/design.md#new-models-for-qwen-code).

Accounts are kept in `~/.local/share/harness-manager/accounts` and shared by all projects
except isolated ones. Give agents that work at the same time separate git worktrees, or
they will overwrite each other's edits.

### Agents that work together

Any of the three can give work to any other, under any account. Just say so:

> Ask qwen to review the last commit, then fix what it finds.

The agent uses the `acpx` command inside the project. It keeps the conversation with its
worker, so it can ask follow-up questions, and conversations survive a restart of the
project. Workers are named `claude`, `qwen` and `agy`, or `claude-work` for another account.
A name without an account means the `default` one, whoever asks.

- A worker may change files only if the agent that starts it allows that with
  `--approve-all`. You see it in the command. Without it, a worker asks before it changes
  something, and is refused. Commands that an account's own settings always allow stay
  allowed.
- A worker cannot start workers of its own, and a Claude worker has no tools to send messages to your other sessions.
- Each worker uses its own account's login and limits, and 150 to 400 MB of memory. It does not
  report how much of the limits it used, see [Usage](#hm-window). Keys and
  other variables of the agent that asks, or of your shell, do not reach it. It
  ends 5 minutes after its last job and comes back with its memory of the conversation.
- `acpx` cannot run inside a terminal sandbox. If Antigravity's is on, it has to ask you to run
  the command outside it.
- If the repository has an `.acpxrc.json` that starts programs, replaces hm's agents or allows
  everything, `acpx` refuses to work until that is gone.

This works the same from `hm window`, `hm run`, an editor and a shell of `hm enter`. In an isolated project,
workers use the accounts of that project. The [cheat sheet](docs/cheatsheet.md#agents-that-work-together) has the commands, to follow a worker or use `acpx` yourself.

### Messages between running Claude Code sessions

A worker is a new agent. To reach a Claude Code session that is already open in the same project,
also under another account, tell yours:

> Tell the session "api" that the column is now called tenant_id, and ask if that breaks something.

Give a session a name with `/rename api`.

- This is Claude Code's own [messaging](https://code.claude.com/docs/en/cross-session-messaging). By itself it
  finds only sessions of the same account. `hm-msg ls` in the project lists those of all accounts.
- Messages stay in the project. A message is never your approval, and permission questions still come.
- If one of the two sessions skips permission questions and the other does not, the one that gets the message
  asks you before it takes it. That is Claude Code's rule, and `hm` does not change it.
- Qwen Code and Antigravity cannot send or get such messages. Workers of `acpx` are not listed: agents talk to
  them with `acpx`.

### Git logins

```bash
hm git app                    # asks for the server, your commit name and the repository
hm git app github             # only log in
hm git app forgejo https://git.example.com --save work     # gitea works the same way
hm git other --use work
hm git app --repo https://github.com/me/app                # only the repository
```

This works at any time, not only in `hm init`. A repository is cloned into an empty project. If
there are files already, `hm` offers to run `git init` and set `origin`. It asks before it changes an
`origin`, and never commits or pushes by itself.

A login belongs to one project. `--save` also keeps it on this machine for other projects,
where agents cannot see it. A login made inside with `gh`, `gt` or `fj` works for `git` as well.
Agents can use every login you give their project, so prefer a token limited to what it needs.
When a server does not accept a login any more, Git says which `hm git` to run.

SSH addresses of that server work too. Git sends them over HTTPS, because a project has no SSH keys.
If yours has its own key, undo this inside it with
`git config --global --remove-section url.https://github.com/`. It stays undone until the next login
to that server.

### Docker, ports, memory

- **Docker inside:** `docker` and `docker compose` work as usual, and services are on
  `localhost`. The project never gets your machine's Docker. Leave it out with
  `hm init --no-docker`. A container with `--privileged` also needs `-v /sys:/sys`, or it does not start.
- **Ports:** `hm set app port+=3000` opens a port on this machine only, and `port-=3000` closes it.
  Use `port+=0.0.0.0:3000:3000` for the network. It also reaches servers that listen on `localhost`.
  A firewall on your machine counts too. Allow the port with `sudo ufw allow 3000/tcp` on Ubuntu, or on Fedora with
  `sudo firewall-cmd --add-port=3000/tcp`, and once more with `--permanent` to keep it.
- **Memory:** `hm set app memory=8g` caps the project and its Docker together. `memory=none`, the
  default, lets it use everything. If the project uses more than the new cap, `hm` asks first,
  because programs in it would be cut off.

### Stop and remove

`hm stop` and `hm rm` ask first. In scripts, add `--yes`. A stopped project starts again when you
use it. `hm rm` deletes the project's home folder, Git logins, and every database and image in its Docker, and never your
project folder. For a project that you moved from 0.2, that is the new one, with everything it got since. The old copy does not have that.

If the container itself disappears, for example through `docker system prune`, the next
command makes it again with your code, home folder, logins and packages. Other changes to
its system, such as files in `/etc`, are lost.

## Isolated projects

For code you do not fully trust:

```bash
hm init --isolated --repo https://github.com/someone/something
hm ls --isolated
```

The code is in a Docker volume, at `/isolated/NAME` in the container. No folder of this
machine is mounted except `hm`'s own scripts, read-only. The project has its own accounts,
so you log in again there. Get changes out with `git push`. **`hm rm` deletes the code**, as it
is nowhere else.

This lowers the risk; it does not remove it. The project shares the kernel, can reach the
internet and your local network, and can use every login you give it. It also reaches services of this machine that
do not listen on `localhost` only, unless `ufw` or firewalld is on.

## Editors

Zed and other editors that speak ACP (Agent Client Protocol) can use the tools in a project. See
[docs/editors.md](docs/editors.md).

## Coming from 0.2

0.3 works differently inside. It runs next to your 0.2 projects, and one `hm` command works for both.
**Read [docs/migrating.md](docs/migrating.md) first.** It has every step; `hm help migrate` prints it too.

0.3 comes out as a trial version first, for Ubuntu 24.04 and 26.04, and Fedora 44 and 45. The trial is called `v0.3.0`, and the normal version after it gets a new number. `hm update` does not offer the trial, so name its number:

```bash
curl -fsSL https://raw.githubusercontent.com/B00M3000/harness-manager/v0.3.0/install.sh | HM_INSTALL_VERSION=0.3.0 bash
hm --version   # must say 0.3.0 before you go on
hm setup       # adds the new setup beside the old one
hm ls          # shows both
hm update app  # later: moves one project, after showing what comes along
hm update --undo app
```

- **The install and `hm setup` change nothing in your 0.2 projects.** They keep running, with the same commands, containers,
  databases and logins.
- With your next command for such a project, `hm` brings what is new in the newest 0.2 into it, such as `acpx` and `hm-msg`. It is the
  same container, and nothing in it restarts.
- An old and a new project cannot share a folder, a name or a port. Try 0.3 with a second clone.
- New projects have their own accounts, so log in once more there.
- A move brings Git logins, settings, API keys and conversations along, but not the databases in the project's
  private Docker, and no sign-ins. The old project stays, stopped, so that you can go back.
- Do not run `docker volume prune -a`: it deletes the databases and logins of old projects that are down.

What is different in new projects:

- A project is one container that is kept, and the first start sets it up. There are no images to build.
- `docker compose` services are on `localhost`, not `docker:PORT`.
- Files that a container in the project writes as root are not yours. `hm run app -- sudo chown -R dev: FILE`
  changes that, or `user: "1000"` in the compose file avoids it.
- One memory cap counts for the project and its Docker.
- `hm down` asks before it stops a project, and keeps the container. Scripts need `--yes`.
- `hm run` makes a new account only with `--new`, so a typing mistake does not make one. `hm account set` makes it if it is not there yet, and says so.

The commands of 0.2 still work for both, and tell you the new one when you type them for a new project:

| 0.2 | Now |
|---|---|
| `hm up` | `hm window`, `hm run` or `hm enter`, which start the project |
| `hm down` | `hm stop` |
| `hm build` | `hm update tools` |
| `hm auth` | `hm git` |
| `hm accounts`, `hm config` | `hm account ls`, `hm ls app` |
| `hm shell`, `hm enter app -- npm test` | `hm enter`, `hm run app -- npm test` |
| `hm version` | `hm --version` |

The new ones also work for old projects, as far as 0.2 has something like it. `hm set`, `hm stop` and `hm rm`
say what to do instead, and `hm window` opens a shell or a tool that ends with your terminal.

## Limits

- **Do not put code you do not trust in a normal project.** Its agents can edit everything in
  the project folder, and can read and change every shared account.
- **Normal projects are not protected from each other.** They share the accounts, and an account has
  settings that run commands, such as Claude's hooks. So an agent in one project can make its code run
  in the others, with their code and Git logins. Only isolated projects are separate.
- A container shares the kernel of the machine. A kernel bug can break the separation.
- There is no outbound firewall: an agent can send what it can read to any server.
- An agent can edit `.git/hooks` and `.git/config`. Running `git` on this machine afterwards
  could run what it put there. For unattended agents, use git from `hm enter`.
- `hm init` cannot use a base image without `apt` or `dnf`, such as Alpine.

If something does not work, start with `hm setup --check`. What has been tested, and what has not,
is in [docs/status-and-roadmap.md](docs/status-and-roadmap.md).

Contributors and coding agents: start with [AGENTS.md](AGENTS.md).

`hm` is free software under the [MIT license](LICENSE). The tools it installs have their own.
