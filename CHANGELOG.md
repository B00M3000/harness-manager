# Changelog

Versions follow [semantic versioning](https://semver.org). What counts as
breaking: `hm` commands and options, saved project settings, and stored logins.

## Unreleased

Every project is now one container that is made once and kept. Tools, ports and memory change
without a restart, agents get `sudo` and Docker inside, and nothing they install is lost.

### Upgrade notes

**Your projects of 0.2 are not touched.** They keep running in the old setup, with the same commands,
containers, databases and logins. 0.3 runs next to them, in a Docker service of its own.

- To try it: `hm setup`, then a second clone with `hm init`. To move a project later: `hm update PROJECT`. How: https://github.com/B00M3000/harness-manager/blob/main/docs/migrating.md
- The Docker on this machine does not change or restart. Nothing old is deleted.
- A move does not bring databases or sign-ins along. Export databases first, and sign in once more. Going back
  with a project: `hm update --undo PROJECT`.
- Going back altogether: `hm setup --undo`, then install 0.2.4 again. That is refused while the new setup is on.
- Your old projects get the commands of 0.2.4, also if you come from an older 0.2.
- Needs Ubuntu 24.04 or 26.04. New projects also need Docker 28 or newer, and about 15 GB of free disk space.
  firewalld does not work with it yet, so a normal Fedora does not either.

What works differently in new projects:

- Services of `docker compose` are on `localhost`, not `docker:PORT`.
- `hm down` asks first and keeps the container. Scripts need `--yes`.
- `hm build` updates the shared tools, like `hm tools update`. There are no images to build.
- A new account needs `hm run --new`, so a typing mistake does not make one.
- `hm init` makes no project in the folder of another one, or in a system folder such as `/tmp` itself.
- One memory cap counts for a project and its Docker together.
- Files that a container in the project writes as root are not yours. `sudo chown` inside the project changes that.

### New

- `hm window`: a terminal workspace in the project that keeps running when the connection drops.
  Several windows, two devices at once, and conversations that a restart cut off can go on.
- A usage bar in it: account, model, how full the context is, and the limits with their reset
  times, as far as the tool reports them.
- `hm init --isolated` for code you do not trust: no folder of this machine is mounted, and it has
  its own accounts.
- `hm account`: list accounts, keep an API key or endpoint for one, and export and import all of
  them in an encrypted file.
- `hm auth PROJECT` sets up Git at any time: the login, your commit name and the repository.
  `--save` keeps a login on this machine, and `--use` gives it to another project.
- Git logins just work. After `hm init`, `hm auth`, or a login with `gh`, `gt` or `fj` inside the
  project, plain `git` can clone, fetch and push, also with SSH addresses such as
  `ssh://git@HOST:2222/me/app.git`.
- `hm port` and `hm memory` change a project while it runs. A port also reaches servers that listen
  only on `localhost`.
- `hm tools` shows and updates the harnesses and Git CLIs for all projects at once. What runs keeps
  its version.
- `hm stop`, `hm start`, `hm restart`, `hm rm` and `hm doctor`. What stops or removes something asks
  first.
- `hm ls` shows projects of 0.2 as well, and one `hm` command works for both kinds.
- `hm update PROJECT` moves one project of 0.2 to the new setup, with its Git logins, settings, API keys and
  conversations. `hm update --undo PROJECT` takes it back. After Ctrl-C or a lost connection, the old project
  starts again by itself.
- `hm setup --undo` turns the new setup off and keeps its data. `hm setup --check` looks for problems.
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
