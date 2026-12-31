# Changelog

Versions follow [semantic versioning](https://semver.org). What counts as
breaking: `hm` commands and options, saved project settings, and stored logins.

## Unreleased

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
  turn it off for an account, see the [cheat sheet](docs/cheatsheet.md#setup-and-editors).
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
