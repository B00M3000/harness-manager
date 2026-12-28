# Changelog

Versions follow [semantic versioning](https://semver.org). What counts as
breaking: `hm` commands and options, saved project settings, and stored logins.

## Unreleased

- `hm init --isolated` keeps the code in a Docker volume instead of a folder, mounts
  nothing from the host, and gives the project its own harness logins. For code you do
  not fully trust; the README lists what it does not protect. Existing projects do not
  change.

## 0.2.1 - 2026-12-28

- `hm` works right after the install. No `newgrp docker` or logging out. On systems
  without `sg`, such as some Ubuntu 26.04 installs, it uses `sudo`, which may ask for
  your password. The plain `docker` command still needs a new login.
- CI also tests Ubuntu 26.04.
- GitHub logins work for `git` inside Antigravity too.
- Plain `claude`, `qwen` or `agy` in `hm enter` uses the default account, so the
  login is kept after `hm down`.
- A bare port in a saved settings file is only opened on this machine.
- The Zed example uses the path the `.deb` installs to.
- Documentation for contributors and coding agents.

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
