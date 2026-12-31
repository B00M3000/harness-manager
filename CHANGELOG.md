# Changelog

Versions follow [semantic versioning](https://semver.org). What counts as
breaking: `hm` commands and options, saved project settings, and stored logins.

## Unreleased

### Upgrade notes

Do you have 0.3.0 with new projects? Then `hm update` is all you need. It restarts no project and no Docker, and every connection that is open stays open.
You do not need `hm setup`.

- **On Fedora, new projects no longer reach services of this machine**, such as a database, a proxy or a model server. firewalld hides them from your
  network, and 0.3.0 still let projects in, isolated ones too. This starts with the update, for new connections. A project also no longer reaches opened ports
  of projects, its own ones too, through this machine's address. Do your projects use such a service? This opens port 5432 for all of them:
  `sudo firewall-cmd --permanent --zone=hm-projects --add-port=5432/tcp && sudo firewall-cmd --reload`.
  The reload drops firewall rules that you have not saved.
- What stays: the internet, names, your local network, `localhost` in a project with everything that runs in its Docker, and opened ports. Projects of 0.2 and
  Ubuntu do not change: `ufw` hides such services from new projects already, and without `ufw` they reach them as before.
- **Your projects of 0.2** get what is new in 0.2.9 with your next command for each of them, without a restart. `hm up` now asks before it restarts one
  that runs. See the notes of 0.2.9 below.

### Fixed

All of this is in `hm` itself. It works as soon as `hm` is updated, also for projects that run, without a restart.

- **`hm` puts its own firewall rules back** when another program removes them, such as `iptables -F` or a firewall tool that starts later. In 0.3.0,
  new projects then had no internet or could reach each other until you ran `hm setup`, and nobody said so. Now it takes half a minute at most, nothing restarts, and
  your next `hm` command says that it happened. `hm` changes no rules of anybody else. A small service, `hm-fw`, does this. `hm setup --undo` and removing the
  package stop it.
- If `hm` cannot repair its rules, every `hm` command says what is wrong and what to do. `hm setup --check` also shows what happened before.
- `hm setup --undo` left a firewall rule behind if another program had restored saved rules on top of those that were there.
- **No advice of `hm` costs you a database any more.** In 0.3.0 it named `hm rm` when the disk was full and when you had moved or renamed a project folder. Now it
  first names what loses nothing, and for a folder on another disk, how to go on with everything kept. A lost settings file is explained in the same way.
- **`hm rm` says that it deletes the databases.** For a project that you moved from 0.2, those are the new ones, and the old copy does not have them.
- **`hm stop`, `hm rm`, `hm set memory` and `hm update --undo` name everything that runs.** Before, they said that nothing runs while a job ran in a shell
  of `hm window`, in the background or in the project's Docker.
- When you moved a folder while its project ran, the project still works in the moved one. `hm run`, `hm enter`, `hm window` and `hm ls app` say so, for
  projects of 0.2 too.
- `hm stop` from another device no longer leaves a broken terminal where `hm window` was open.
- A project that exists starts with 3 GB of free disk space, not only with 10. `hm update tools` removes old images of `hm`'s own Docker.
- **Around a move from 0.2:** `hm update app` says that the new Docker is empty and that the import comes before the app starts. It also says when Claude's
  MCP servers, hooks and permission rules are not active, and where they are. `hm update --undo app` first looks whether the old databases and
  logins are still there. For a second clone, `hm` prints the command with your image and packages.
- **A move no longer copies a sign-in with a Qwen subscription.** In 0.3.0 both sides had it then, and the first one to renew it could sign the other one
  out. Like the other sign-ins it stays with 0.2, and you sign in once more. `hm account ls` now shows such an account as signed in.
- After `hm init` was cut off, the next command waits for the setup that still runs. In your home folder, `hm init` offers `~/ws/myproject`.
- `hm account set` says when it made a new account, as after a typing mistake. A full disk or a file that belongs to root gives a clear message.
- When Gitea's or Forgejo's server does not answer, `hm setup` and `hm update tools` say so in one sentence.
- New in the documents: [backup, and another machine](docs/cheatsheet.md#backup-and-another-machine), [long work](docs/cheatsheet.md#long-work), such as how to
  keep conversations that Claude Code deletes after 30 days, and signing in without a browser.

### Fixed inside of projects

New projects have this at once. Those made with 0.3.0 keep the scripts of 0.3.0 for now. They get this with a later version, 0.3.2, without a restart.

- **`hm window` offers a conversation again after every error**, such as a crash of Claude or a script that ended it. In 0.3.0 only a hard kill counted, and a new
  start began an empty conversation. After Ctrl-C and after a normal end it is not offered, as before.
- **When memory ran out, `hm window` says so** in place of "stopped by signal 9", and names the command that gives the project more without a restart.
- When Claude Code has deleted a conversation, `hm window` says that before you press Enter. In 0.3.0, Enter started an empty one without a word.
- **When a Git login has expired or was removed, Git says so** and names the `hm git` command to run. Before, it said only
  "could not read Username", as if there had never been a login.
- `git` used a login of Forgejo's `fj` for `http://` only if you had made it in the project, and not after `hm git app forgejo http://...`.
- **The agents know what to do when a worker fails:** how to see that a job failed after `--no-wait`, how to go on after a limit or
  with a new key, that Qwen tries again for ten minutes and says nothing, what `cancel` does to a queue, and that
  exit code 0 does not mean that everything was allowed.

## 0.3.0 - 2026-12-29

Every project is now one container that is made once and kept. Tools, ports and memory change
without a restart, agents get `sudo` and Docker inside, and nothing they install is lost.

### Upgrade notes

**Your projects of 0.2 are not touched.** They keep running in the old setup, with the same commands,
containers, databases and logins. 0.3 runs next to them, in a Docker service of its own.

- To try it: `hm setup`, then a second clone with `hm init`. To move a project later: `hm update PROJECT`. How: `hm help migrate`, or [the guide](docs/migrating.md)
- The Docker on this machine does not change or restart. Nothing old is deleted.
- A move brings settings, API keys, Git logins, and conversations along, also those of `acpx` workers. It does not bring
  databases or sign-ins. Export databases first, and sign in once more. Going back
  with a project: `hm update --undo PROJECT`.
- Going back altogether: `hm setup --undo`, then install 0.2 again. That is refused while the new setup is on.
- Your old projects get the commands of the newest 0.2, also if you come from an older one. The install and `hm setup` change nothing in
  them. The next command that you give for one that runs, such as `hm enter PROJECT`, brings what is new in 0.2.8 into it, in the same container and without a restart:
  `acpx`, `hm-msg`, the higher process limit and the rest, see the notes of 0.2.8. If something could not be brought, `hm update` tries again.
- If the image of an old project was built again since it started, `hm up` asks first, in a terminal: then it restarts the project.
- Needs Ubuntu 24.04 or 26.04, or Fedora 44 or 45. New projects also need Docker 28 or newer, and about 15 GB of free disk space.
- On Fedora, SELinux and firewalld stay on. `hm setup` adds the zone `hm-projects` to firewalld and does not reload it. A port
  of a new project that is open to your network now also needs `firewall-cmd --add-port`, as it needs `ufw allow` on Ubuntu.
  New projects, also isolated ones, reach services of this machine that firewalld hides from your network. `ufw` on Ubuntu hides them from both.

What works differently in new projects:

- Services of `docker compose` are on `localhost`, not `docker:PORT`.
- In a project, `docker run --privileged` only starts with `-v /sys:/sys` added.
- Some commands have new names. The old ones still work, and name the new one when you type them:
  `up` is `window`, `run` or `enter`; `down` is `stop`; `build` is `update tools`; `auth` is `git`;
  `accounts` is `account ls`; `config` is `ls PROJECT`; `enter PROJECT -- COMMAND` is
  `run PROJECT -- COMMAND`; `version` is `--version`.
- `hm down` and `hm stop` ask first. Scripts need `--yes`.
- `hm ls` prints different columns, with isolated projects in a table of their own. Scripts should read `hm ls --json`.
- A new project cannot be called `claude`, `qwen` or `agy`.
- `acpx`, `hm-msg` and new models for Qwen Code need no `hm build` and no restart: every project has them.
- A new account needs `hm run --new`, so a typing mistake does not make one.
- `hm init` makes no project in the folder of another one, or in a system folder such as `/tmp` itself.
- One memory cap counts for a project and its Docker together.
- Files that a container in the project writes as root are not yours. `sudo chown` inside the project changes that.

### New

- A new look: colour, clear signs, tables that fit the screen, help with examples, and the time while
  something takes long. In scripts, with `NO_COLOR` and with `TERM=dumb`, output stays plain.
- Tab also completes settings, options and saved Git logins, and works in zsh and fish too.
- `hm ls PROJECT` shows a project in full: ports, memory, accounts, and what runs in it. `hm ls --json`
  is for programs.
- `hm set PROJECT memory=8g port+=3000` changes a project while it runs. A port also reaches servers
  that listen only on `localhost`.
- `hm window`: a terminal workspace in the project that keeps running when the connection drops.
  Several windows, two devices at once, and conversations that a restart cut off can go on.
- Its bar shows the project, Git branch, windows, CPU, memory and time, and below that the usage: account,
  model, how full the context is, and the limits with their reset times, as far as the tool reports them.
- Five skins for it: `Ctrl-\`, then `t`. The default, One Dark, has icons that need a Nerd Font in your
  terminal; `Ctrl-\`, then `i` turns them off.
- `hm init --isolated` for code you do not trust: no folder of this machine is mounted, and it has
  its own accounts.
- `hm account`: list accounts, keep an API key or endpoint for one, and export and import all of
  them in an encrypted file.
- `hm git PROJECT` sets up Git at any time: the login, your commit name and the repository.
  `--save` keeps a login on this machine, and `--use` gives it to another project.
- `hm update tools` updates the harnesses and Git CLIs for all projects at once. What runs keeps its
  version. `hm --version --verbose` shows them.
- `hm stop`, `hm rm`, and `hm setup --check`, which looks for problems. What stops or removes
  something asks first.
- Every project has its own version of `hm`'s scripts, and an update of `hm` changes no project. `hm ls` shows the version, and what a project
  needs when it is not the one of `hm`. `hm ls --json` has it too. Old projects show their 0.2 version.
- `hm ls` shows projects of 0.2 as well, and one `hm` command works for both kinds.
- `hm update PROJECT` moves one project of 0.2 to the new setup. `hm update --undo PROJECT` takes it back. After Ctrl-C or
  a lost connection, the old project starts again by itself.
- `hm setup --undo` turns the new setup off and keeps its data.
- `hm run` and `hm enter` work in scripts and return the exit code. Inside a project folder, the
  project's name can be left out.
- Projects keep running when Docker restarts, `hm`'s own or that of the machine.

### Security

- Root in a container is no longer root on the machine: `hm`'s Docker runs containers in a user
  namespace. Only together with that, a project's container has all capabilities, which it
  needs for its own Docker. `hm` makes no project without it.
- The privileged Docker sidecar is gone.

### For contributors

- The code on the machine is Python now, with unit tests. CI tests on real Docker in sections.

## 0.2.9 - 2026-12-31

Everything here reaches running projects with `hm update`, without a restart. Agents that are running keep the old
instructions until they read them again.

- **`hm up` asks before it restarts a running project, also when the settings are the reason.** Until now it asked only for a
  new image. After you had changed the memory or a port, or after an update of `hm` or Docker, it ended all agents in the project without
  a question. If you say no, everything goes on, and the project still gets what is new. If only its private Docker would
  restart, `hm up` asks about that alone. Without a terminal it restarts, as before, but says so.
- `hm up` does not restart a project any more if nothing in it has changed, for example after its network was disconnected.
- **`hm up` sees when the image is still the same.** This concerns machines where Docker 29 was installed new. An update of
  Compose could make `hm up` restart the project and its private Docker without a question. Or `hm up` asked each time whether to
  restart for a new image, although there was none.
- **The agents know what to do when a worker fails:** how to see that a job failed after `--no-wait`, how to go on after a limit or
  with a new key, that Qwen tries again for ten minutes and says nothing, what `cancel` does to a queue, and that
  exit code 0 does not mean that everything was allowed.
- **When a Git login has expired or was removed, Git says so** and names the `hm auth` command to run. Before, it said only
  "could not read Username", as if there had never been a login.
- `hm run` and `hm acp` tell the agents the project's name, as `hm enter` does. So they can name the right command.
- `hm init` in your home folder offers `~/ws/myproject`. Before, Enter took the home folder, and `hm` refused it.
- The cheat sheet has a part for work that takes days: Claude Code deletes conversations after 30 days and how to keep them,
  more memory without a restart, holding back an update of Docker, going on with a workflow, and going on under another account.

## 0.2.8 - 2026-12-29

- **New things reach running projects without a restart**, also those that 0.2.2 made. At its end, `hm update` puts
  `acpx`, `hm-msg` (below), the model refresh for Qwen Code, Git logins made with `gh`, `gt` or `fj`, the agents' instructions and the
  higher process limit into each running project. It is still the same container, and agents that are running go on.
  They keep what they started with; new ones get the new things. A stopped project gets them at its next start, and
  `hm up`, `hm enter`, `hm run` and `hm acp` bring them if they are missing.
- `hm` checks each addition in the project. What does not work there is taken out again, and `hm` says so. `acpx`
  is downloaded from npm once for all projects, about 13 MB, and its checksums are checked. Without network the rest comes, and
  `hm update` tries again.
- `hm build` and `hm up` are now needed only for newer coding tools or a newer base image. They still
  restart the project.
- You can ignore the steps for existing projects in the notes of 0.2.3 to 0.2.7. `hm update` does what is needed,
  without a restart.
- A project that has an SSH key of its own keeps its SSH addresses when `hm up` finds older Git logins.
- **Messages between Claude Code sessions** that are open in the same project, also under different accounts. Say
  "tell the session api that ...". Claude Code could do this only inside one account. The new command `hm-msg ls`
  in the project lists the sessions of all accounts. If only one of the two skips permission questions, the one
  that gets the message asks you first. Sessions that are open during the upgrade can get messages and answer them.
- A Claude worker of `acpx` cannot send messages to other sessions any more. Without `--approve-all`, it could ask
  one to change files for it. A worker that is running keeps this until it ends, 5 minutes after its last job.

## 0.2.7 - 2026-12-29

- `hm up` asks before it makes the container of a running project again because its image has changed.
  That ends the agents in it. Not only `hm build` changes the image: `hm init` of another project does it
  too, after an update. If you say no, the project goes on and still gets the higher process limit. Without a
  terminal, `hm up` does not ask and restarts it, as before, but says so.
- After `hm update`, run `hm up PROJECT` for each running project first, before `hm build` or `hm init`.
  `hm update` and `hm up` now say this, and `hm up` says when it has raised the limit.
- `hm up FOLDER` without `--no-docker` no longer restarts a project that was made with it and has no saved
  settings. To give such a project its own Docker, run `hm down PROJECT` first.

## 0.2.6 - 2026-12-29

- Fedora is supported: releases have an `.rpm` next to the `.deb`, and the install command and
  `hm update` pick the right one. `hm` is tested on Fedora 44 and 45 with SELinux on. If you ran
  it from a clone, run the install command, then remove your link as it says.
- `hm up` refuses your home folder and `/` as a project, like `hm init`: agents can edit everything in
  a project. A project that already runs there goes on until you stop it. `hm up` then says how to
  move it to another folder with its logins.
- The supported systems are Ubuntu (24.04, 26.04) and Fedora (44, 45), and no others. Debian may
  work with the `.deb`, but that is not promised.
- A project can have 16384 processes and threads instead of 2048, so many agents and checks at once no
  longer make programs fail at random. Projects that are running get this with `hm up PROJECT`. If
  you did not run `hm build` or `hm init` before it, that does not restart them. Only a project that
  was last started by 0.1.0 or 0.2.0 can be restarted by it.
- `hm` has a license now: [MIT](LICENSE).

## 0.2.5 - 2026-12-29

- **Agents work together.** Claude Code, Qwen Code and Antigravity can each give work to any of
  the three, under any account. Say "ask qwen to review this". They use the new `acpx` command
  inside the project and keep the conversation for follow-up questions, also after `hm down`
  and `hm up`. Each worker uses its own account. A worker is refused changes to files unless
  the agent passes `--approve-all`, and it cannot start workers of its own. See the
  [cheat sheet](docs/cheatsheet.md#agents-that-work-together) for the commands.
- **Qwen Code gets new models of your own server by itself.** Each time Qwen starts, also as
  a worker, `hm` asks the servers of that account for their models in the background, and adds
  new ones with their context size. A running Qwen shows them when you open `/model` again.
  Models you set up yourself stay as they are, and one that is gone from the server is removed
  only if `hm` added it and your settings do not use it. A new model is left out if you already
  use its name for another server and Qwen could then [mix them up](docs/design.md#new-models-for-qwen-code). To
  turn it off for an account, see the [cheat sheet](docs/cheatsheet.md#accounts).
- **Existing projects** get both after you run `hm build` once, and then `hm up PROJECT` once for
  each project. That restarts the project and ends agents that are running in it, so let
  them finish first. Code, logins and settings stay. Until then, everything works as before.
  The image grows by about 50 MB.

## 0.2.4 - 2026-12-28

- `hm ls` lists projects, not containers: one line each, with the state, whether its
  private Docker is ready, and the folder. Projects that are not started are listed too.
- Tab completes commands, project names, tools and accounts in bash. Open a new
  terminal after the upgrade.
- Clear messages instead of Docker's own when a project is stopped or does not exist.
  `hm up` and `hm down` no longer print container names.

## 0.2.3 - 2026-12-28

- Git logins just work. After `hm init`, `hm auth`, or a login with `fj`, `gt` or `gh`
  itself inside the project, plain `git` can clone, fetch and push. Before, a login made
  with `fj auth add-token` was only known to `fj`.
- SSH addresses such as `git@HOST:me/app.git` and `ssh://git@HOST:2222/me/app.git` work
  too, for servers the project is logged in to. Git sends them over HTTPS, because
  the container has no SSH keys. If a project uses its own SSH key, undo this inside it with
  `git config --global --remove-section url.https://github.com/`.
- `hm auth` can be repeated: the new login replaces the old one, also in `fj` and `gt`. It
  says clearly when a token is refused, when the server cannot be reached, and when the
  image has no `fj`.
- **Existing projects:** run `hm build`, then `hm up PROJECT`, which restarts the project.
  Logins you already made with `fj`, `gt` or `gh` then work for `git`. Without
  rebuilding, everything works as before, and running `hm auth` again is enough to
  make SSH addresses work. An older `fj` login to a server without https needs
  `hm auth PROJECT forgejo http://...` once: `fj` does not say that it was for `http://`, and a
  token is never sent over plain http on a guess.

## 0.2.2 - 2026-12-28

- `hm update` upgrades `hm` itself. It shows what is new, checks the download, lets the
  new version say what it would change in your projects, and asks before installing.
  Use it for every upgrade from now on. `hm update --check` only looks.
- Coming from 0.1.0, 0.2.0 or 0.2.1, run the install command once more to get it.
  Projects, code and logins need no changes. A GitHub login made in 0.1.0 or 0.2.0
  needs `hm auth PROJECT github` once.
- The installer says so when an older `hm`, linked by hand, would run instead.
- A [quick start](docs/quickstart.md) and a [cheat sheet](docs/cheatsheet.md).

## 0.2.1 - 2026-12-28

- `hm` works right after the install. No `newgrp docker` or logging out. Where
  `sg` is missing or cannot do this (Ubuntu 26.04, Debian 13), it uses `sudo`, which
  may ask for your password. The plain `docker` command still needs a new login.
- No memory cap by default. Set one with `hm init --memory 8g`. Projects with a saved
  `8g` keep it; to remove it, set `HM_MEM=none` and `DOCKER_MEM=none` in
  `~/.config/harness-manager/PROJECT.env` and run `hm up PROJECT`.
- `hm init` clones into `~/ws/REPO` by default, not `~/code/REPO`. Existing projects
  stay where they are.
- CI also tests Ubuntu 26.04.
- GitHub logins work for `git` inside Antigravity too.
- Plain `claude`, `qwen` or `agy` in `hm enter` uses the default account, so the
  login is kept after `hm down`.
- A bare port in a saved settings file is only opened on this machine.
- The Zed example uses the path the `.deb` installs to.
- Documentation for contributors and coding agents.

**Before you upgrade from 0.2.0:** if you logged in by typing plain `claude`, `qwen` or
`agy` in `hm enter`, that login is only in the container. The next `hm build` and
`hm up`, or `hm down`, deletes it, and you log in once more. Logins made with `hm run`
are kept.

## 0.2.0 - 2026-12-28

- `hm enter` opens a shell in a project from its folder, starting it if needed.
  `hm shell` still works.
- Image builds retry downloads, and skip `fj` when Codeberg is down.

## 0.1.0 - 2026-12-28

- Claude Code, Qwen Code and Antigravity CLI in one container per project, with
  several named accounts per tool and ACP support.
- `hm init` sets up a project: clone, base image, packages, Git login, commit
  identity, memory and ports. Asks questions, or takes options.
- GitHub, Gitea and Forgejo logins, kept per project, with `gh`, `gt` and `fj`.
- Private rootless Docker daemon per project.
- One-line installer, `.deb` package, and `hm setup` for Docker.
