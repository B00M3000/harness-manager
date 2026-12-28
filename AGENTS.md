# harness-manager: guide for coding agents

`hm` is a Bash CLI that runs coding harnesses (Claude Code, Qwen Code,
Antigravity CLI) in one container per project. A tool can run under several named
accounts. Each project can have its own rootless Docker daemon. Editors connect
over ACP (Agent Client Protocol) through `docker exec`. It ships as a `.deb` for
Debian and Ubuntu; the repo is public.

Read `README.md` for the user's view, then this file. Read `docs/design.md` before
changing how containers, logins or Docker work.

## File map

| Path | What it is |
|---|---|
| `hm` | The CLI on the host. The comment block at the top is also the help text |
| `init.sh` | `hm init`; sourced by `hm`, so it uses `hm`'s functions and variables |
| `harness` | Runs inside the container: picks the account, starts the tool |
| `Dockerfile` | `tools` stage (harnesses and Git CLIs in `/opt/hm`), then the project's base image |
| `compose.yaml` | The project container |
| `compose.docker.yaml` | Adds the private Docker daemon (the sidecar) |
| `compose.isolated.yaml`, `compose.isolated-docker.yaml` | Replace the project folder with a volume, for `hm init --isolated` |
| `compose.apparmor.yaml` | Adds the AppArmor profile to the sidecar, where the host needs it |
| `install.sh` | One-line installer; downloads the latest release's `.deb` |
| `zed-settings.json` | Example ACP entries for the Zed editor |
| `VERSION`, `CHANGELOG.md` | Release number and notes; `packaging/release.sh` updates both |
| `packaging/build-deb.sh` | Builds the `.deb` into `dist/` (ignored by git) |
| `packaging/apparmor-profile` | Installed as `/etc/apparmor.d/harness-manager` |
| `packaging/smoke-test.sh` | Builds the image; tests versions, accounts, ACP, nested Docker |
| `packaging/init-test.sh` | Tests `hm init`, `hm enter`, Git logins and base images |
| `packaging/install-test.sh` | Tests `install.sh` inside a clean container |
| `packaging/release.sh` | Bumps the version, commits, tags and pushes |
| `.github/workflows/package.yml` | CI and release publishing |

On a user's machine: settings are in `~/.config/harness-manager/PROJECT.env`,
containers are `hm-PROJECT` and `hm-PROJECT-docker`, harness logins are in the
`hm-accounts` volume, and Git logins are in the project's `git-auth` volume. Isolated
projects have no folder: `hm-PROJECT_code` holds the code and `hm-PROJECT_accounts` the
harness logins.

## Rules for changes

Security, do not weaken these without the maintainer's agreement:

- Never mount the host's Docker socket into a container.
- Keep `cap_drop: [ALL]` and `no-new-privileges` on the project container.
- Never mount anything from the host into an isolated project, or share a volume with
  it. A new mount in `compose.yaml` or `compose.docker.yaml` reaches isolated projects too.
- Read saved settings as data. Never `source` or `eval` them.
- Never accept a token as a command option or put one in a process argument. Use
  `HM_GIT_TOKEN` or a hidden prompt, and pass it on stdin.
- Validate anything a user types before it reaches a file, Compose or a shell.
- Do not put personal details, private hostnames or addresses in this repo.

Behaviour:

- Mount the project at the same path inside and outside.
- No TTY (`-t`) for `hm acp`, and print nothing extra on its stdout.
- Keep `hm` commands, options, saved settings and stored logins compatible. A
  change that breaks one is a breaking release.
- Do not restart containers automatically: that cuts off running agents.

When you add something:

- **A command:** add it to the `case` in `hm` and to the comment block at the top.
  `usage` prints lines 2-22, so change that range if the block grows.
- **A setting:** add it to the `settings` array and `finish_settings` in `hm`,
  export it if Compose needs it, then add the option, question, summary line and
  help in `init.sh`. Values are single lines.
- **A file needed at run time:** add it to the `install` lines in
  `packaging/build-deb.sh`, or the `.deb` will not contain it.
- **User-visible changes:** update `README.md` and `## Unreleased` in
  `CHANGELOG.md`, and add a check to a test script.

Keep the code plain Bash with short comments that say why.

## Check your work

Without Docker, from the repo root:

```bash
for f in hm init.sh harness install.sh packaging/*.sh; do bash -n "$f"; done
shellcheck -s bash -S error hm init.sh harness install.sh packaging/*.sh
packaging/build-deb.sh
```

With Docker, run the checkout directly:

```bash
./hm build
mkdir -p /tmp/hm-try && ./hm up /tmp/hm-try --no-docker
./hm enter hm-try -- harness claude --version
./hm down hm-try
```

The full tests need `hm` installed from the `.deb`, and they create and remove
containers. Use a throwaway machine or let CI run them. See
`docs/development.md`. If you had no Docker, say so instead of calling a change
tested.

## Test and release

Pushes to `main` and pull requests run the CI jobs `package` and `init`. A `v*` tag
also runs `release`, which publishes the `.deb`. To release: list changes under
`## Unreleased`, push, wait for both jobs to pass, then run
`packaging/release.sh patch|minor|major`. Release only when the maintainer asks.
Some agent sessions cannot push tags; then the
maintainer pushes the tag, or publishes the release on the GitHub website.

## Read more

- `docs/design.md`: how it works, why, and what was rejected
- `docs/development.md`: checks, CI, releases, tool updates, gotchas
- `docs/status-and-roadmap.md`: what is verified, known limits and bugs, next work
