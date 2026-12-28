# harness-manager: guide for coding agents

`hm` runs coding harnesses (Claude Code, Qwen Code, Antigravity CLI) in one permanent
Docker container per project. The host side is Python 3.12+ with only the standard library;
the scripts inside the container are in `guest/`. Editors connect over ACP (Agent Client
Protocol) through `docker exec`. It ships as a `.deb` for Debian and Ubuntu; the repo is
public.

Read `README.md` and `docs/cheatsheet.md` for the user's view, then this file. Read `docs/design.md` before
changing how containers, logins or Docker work.

## File map

| Path | What it is |
|---|---|
| `hm` | Entry script; starts `hmlib/cli.py` |
| `hmlib/cli.py` | Commands and options, also the ones kept from 0.2.1 |
| `hmlib/config.py` | Settings files, and the checks for everything a user types |
| `hmlib/docker.py`, `errors.py` | The only module that runs `docker`; `HmError`, a message for the user |
| `hmlib/plan.py` | Pure functions that build Docker arguments. The security rules are here |
| `hmlib/project.py` | Create, start, stop, remove, ports, memory |
| `hmlib/initcmd.py`, `setup.py` | `hm init`; `hm setup`, with `--check` and `--undo` |
| `hmlib/old.py` | Projects of hm 0.2: finds them, and hands their commands to the scripts of 0.2 |
| `hmlib/move.py` | `hm update PROJECT` and `--undo PROJECT`: moves one project of 0.2, and takes it back |
| `hmlib/update.py`, `disk.py` | `hm update`; checks for free disk space |
| `hmlib/gitcmd.py`, `ask.py` | `hm auth`, and the Git questions that `hm init` shares with it; questions on the terminal |
| `hmlib/gitauth.py`, `accounts.py` | Git logins; harness accounts |
| `hmlib/tools.py`, `window.py` | The shared tools volume; `hm window` |
| `guest/` | Mounted read-only at `/opt/hm` in every project |
| `guest/boot.sh`, `setup.sh` | Runs as long as the container does; prepares a new container |
| `guest/launch`, `guest/tools/*.json` | Starts a tool under an account; one file per tool |
| `guest/git-login` | Git's credential helper, SSH addresses over HTTPS, and the login step of `hm auth` |
| `guest/window`, `manager.py`, `tmux.conf` | The workspace and its chooser |
| `guest/usage.py`, `usage-bar` | Collects and shows usage |
| `guest/portd.py`, `relay.js` | The two ends of an opened port |
| `guest/seccomp.json` | Docker's default profile plus what a nested Docker needs |
| `guest/update-tools.sh` | Fills the tools volume, in a short-lived container |
| `tests/` | Unit tests with a fake Docker (`tests/fake.py`) |
| `install.sh` | One-line installer; downloads the latest release's `.deb` |
| `packaging/build-deb.sh` | Builds the `.deb` into `dist/` (ignored by git) |
| `packaging/hm-docker.service` | The Docker service for `hm`'s projects |
| `packaging/hm-fw` | Its firewall rules |
| `packaging/apparmor-profile` | Installed as `/etc/apparmor.d/harness-manager` |
| `packaging/it.sh` | Tests on real Docker, in sections |
| `packaging/side-by-side.sh`, `side-by-side.py` | Its section `side`: a real 0.2 project does not notice 0.3; the probes for that |
| `packaging/move.sh` | Its section `move`: a real 0.2 project moves and comes back, while another one notices nothing |
| `packaging/install-test.sh` | Tests `install.sh` and `hm update` inside a clean container |
| `packaging/git-login-test.sh` | Tests `guest/git-login` with real git and a stand-in server; needs no Docker |
| `packaging/docs-test.sh` | Checks that help text, cheat sheet, links and this file map match the code |
| `packaging/release.sh` | Sets the version, commits and pushes. CI does the rest |
| `packaging/publish.sh` | Only for CI: publishes the tested `.deb` and makes the tag |
| `packaging/release-test.sh` | Tests both with a stand-in for GitHub; needs only git |
| `.github/workflows/package.yml` | CI and release publishing |
| `docs/migrating.md` | The guide for people who come from 0.2; `hm help migrate` prints it |

On a user's machine: settings are in `~/.config/harness-manager/projects/NAME.json`,
accounts and saved Git logins in `~/.local/share/harness-manager`. Containers are
`hm-NAME` and `hm-NAME-port-PORT`; volumes are `hm-NAME-home`, `hm-NAME-docker`, and
`hm-NAME-code` and `hm-NAME-accounts` for isolated projects. `hm-tools` is shared. All of these are in
`hm`'s own Docker, `/run/hm-docker.sock`, with its settings in `/etc/hm`. Projects of 0.2 are in the machine's
Docker, with settings in `~/.config/harness-manager/NAME.env`.

## Rules for changes

**The first rule: nothing may stop, restart, change or hide projects of hm 0.2, their containers, volumes,
networks and `.env` files, or the machine's own Docker.** Reach that Docker only through `docker.old_try`, and
only to look. `packaging/it.sh side` tests this. The one exception is `hmlib/move.py`: after a yes it may stop
and start the two containers of that one project, with `docker.old_change`. It removes nothing, except
the container of a private Docker that cannot start, which it makes again with the files of 0.2, and its own short-lived containers that read a volume. Volumes are never touched.
Once it began to stop something, no signal and no closed terminal may keep it from starting that again
(`setup.finishing`, and `project.say`, which never fails).

**The two sides of one project never run at once.** `projects/NAME.json` decides which one it is. Whatever starts
one side first makes sure that the other one is stopped.

Security, do not weaken these without the maintainer's agreement:

- Never `--privileged`, `--userns=host`, `--network host`, `--pid host`, or the host's
  Docker socket in a project.
- The owner agreed that a normal project container runs with `--cap-add ALL` instead of
  `cap_drop ALL` and `no-new-privileges`, ONLY together with userns-remap: create refuses to
  start a project when `docker info` does not list `name=userns`. Root inside is never root
  on the VM.
- No secret in any argument or in a printed line. Secrets travel on stdin; files are 0600,
  folders 0700.
- Settings are data (JSON), never executed. Validate everything a user types before it is
  used.
- An isolated project has no host mount except `hm`'s read-only guest folder. It never sees
  shared accounts.
- `hm rm` never deletes a host project folder. Anything that stops or removes asks first,
  default No; `--yes` answers yes. No terminal and no `--yes` means refuse, and say that
  nothing was changed.
- Root in a project can undo a read-only mount. Anything shared between projects must also
  belong to a user that no project has.
- Text from files, tools or agents is reduced to safe characters before it reaches a tmux
  format or the terminal. On the host, check what a container answers (`project.clean`): root in a
  project can replace every program in it.
- Never write or unpack in the accounts folder by path: agents can put links there. Open folders with
  `O_NOFOLLOW`, and prepare new files outside of it.
- Never let a normal project be inside the folder of another one, or in a system folder.
- Do not put personal details, private hostnames or addresses in this repo.

Compatibility. From 0.3.0 on, every release must keep existing projects, code, settings and
logins working:

- Updating `hm` never restarts or remakes a project.
- The guest folder of a newer `hm` must work with containers made by an older one. `boot.sh`,
  `setup.sh` and `launch` may not assume new mounts or variables.
- Settings files have `"schema": 1`. Keep unknown keys when saving.
- Keep commands, options, names of volumes and containers, and file locations. New ones may
  be added. A change that breaks one is a breaking release.
- A change of stored data backs up first, checks its result, can run again after a crash, and deletes nothing.
  Describe it in `docs/migrating.md`.
- An older `hm` runs `hm update --plan OLD` from the unpacked new package, and `--finish OLD`
  after the install. Keep both, `/usr/share/harness-manager/hm`, the release files
  `harness-manager.deb` and `SHA256SUMS`, and `## X.Y.Z` headings in `CHANGELOG.md`.

Behaviour:

- Mount the project at the same path inside and outside.
- No TTY (`-t`) for `hm acp`. Only the tool writes to its stdout; `hm` uses stderr.
- Error messages say what to do next.

When you add something:

- **A command:** add it in `hmlib/cli.py` with help text, to `docs/cheatsheet.md`, and a test in
  `tests/`. A story through several modules goes into `tests/test_flow.py`.
- **A setting:** add it to `Project` in `hmlib/config.py` with a default and a check, so old
  settings files still load. Then add the option, question and summary line in `initcmd.py`.
- **A tool:** add `guest/tools/TOOL.json`, its download in `guest/update-tools.sh`, and its
  name to `TOOLS` in `hmlib/config.py`.
- **A new release of 0.2:** raise `v02` in `packaging/build-deb.sh` at once. The package has its scripts, for old
  projects, and refuses to replace a newer 0.2. The `unit` job fails until then.
- **A file:** put it in `hmlib/` or `guest/`. The `.deb` takes both folders whole. Scripts
  need their executable bit.
- **User-visible changes:** update `README.md`, `docs/cheatsheet.md` and `## Unreleased` in
  `CHANGELOG.md`, and `docs/quickstart.md` if the first steps change. Add a check to
  `packaging/it.sh`. `packaging/docs-test.sh` must pass. Put what a user has to know before upgrading under
  `### Upgrade notes` of that version: `hm update` shows it before it asks.

Keep the code plain, with short comments that say why. Shell files are ASCII only.

## Check your work

Without Docker, from the repo root. CI runs the same in its `unit` job:

```bash
python3 -m unittest discover -s tests -t .
scripts="$(awk 'FNR==1 && /^#!.*sh/ {print FILENAME} {nextfile}' $(git ls-files -co --exclude-standard))"
for f in $scripts; do bash -n "$f"; done
shellcheck -S error $scripts
packaging/docs-test.sh
packaging/git-login-test.sh    # needs jq
packaging/release-test.sh
packaging/build-deb.sh     # needs dpkg-deb
```

The tests on real Docker add a Docker service and firewall rules, so only run them on a throwaway machine,
or let CI do it:

```bash
packaging/build-deb.sh && HM_THROWAWAY=1 packaging/it.sh core
```

`./hm` from a checkout is only for such a machine too: its `guest/` belongs to you, so root in a
project can change it.

If you had no Docker, say so instead of calling a change tested. See `docs/development.md`.

## Test and release

Pushes to `main` and pull requests run all CI jobs. To release: list changes under
`## Unreleased`, then run `packaging/release.sh patch|minor|major`. It pushes a commit with the
new number in `VERSION`, and CI publishes that commit and makes the tag if every job passes,
the break-out tests in `security` included. The branch `trial` works the same way, but what it publishes is a
trial version, which `hm update` and the installer do not offer. Never make a `v*` tag by hand. So a new number in
`VERSION` on `main` or `trial` **is** a release: do that only when the maintainer asks.

## Read more

- `docs/design.md`: how it works, why, and what was rejected
- `docs/development.md`: checks, CI, releases, tool updates, gotchas
- `docs/status-and-roadmap.md`: what is verified, known limits and bugs, next work
