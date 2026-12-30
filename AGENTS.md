# harness-manager: guide for coding agents

`hm` runs coding harnesses (Claude Code, Qwen Code, Antigravity CLI) in one permanent
Docker container per project. The host side is Python 3.12+ with only the standard library;
the scripts inside the container are in `guest/`. Editors connect over ACP (Agent Client
Protocol) through `docker exec`. It ships as a `.deb` for Ubuntu (24.04, 26.04) and an `.rpm` for Fedora
(44, 45), built from one list of files; no other system is supported. The repo is public.

Read `README.md` and `docs/cheatsheet.md` for the user's view, then this file. Read `docs/design.md` before
changing how containers, logins or Docker work.

## File map

| Path | What it is |
|---|---|
| `hm` | Entry script; starts `hmlib/cli.py` |
| `hmlib/cli.py`, `commands.py` | Finds the function for a command; the list of commands that the help and the Tab key show |
| `hmlib/run.py`, `projects.py`, `check.py` | `hm run`, `enter` and `acp`; `hm ls`, `set`, `stop` and `rm`; `hm setup --check` |
| `hmlib/ui.py` | How `hm` looks: the only file that prints, asks and shows help |
| `hmlib/complete.py` | What the Tab key suggests |
| `completion/hm.bash`, `_hm`, `hm.fish` | The Tab key in bash, zsh and fish. They only ask `hm __complete` |
| `hmlib/config.py` | Settings files, and the checks for everything a user types |
| `hmlib/docker.py`, `errors.py` | The only module that runs `docker`; `HmError`, a message for the user |
| `hmlib/plan.py` | Pure functions that build Docker arguments. The security rules are here |
| `hmlib/project.py` | Create, start, stop, remove, ports, memory |
| `hmlib/versions.py`, `changes.py` | Which version of hm a project has, where its files are, what it takes to get a newer one; what each version says about that |
| `hmlib/initcmd.py`, `setup.py` | `hm init`; `hm setup` and `--undo` |
| `hmlib/old.py` | Projects of hm 0.2: finds them, and hands their commands to the scripts of 0.2 |
| `hmlib/oldcommands.py` | The commands of 0.2 for new projects. They keep working until at least 1.0 |
| `hmlib/move.py` | `hm update PROJECT` and `--undo PROJECT`: moves one project of 0.2, and takes it back |
| `hmlib/firewall.py` | Says once that another program removed hm's firewall rules |
| `hmlib/update.py`, `disk.py` | `hm update`; checks for free disk space |
| `hmlib/gitcmd.py` | `hm git`, and the Git questions that `hm init` shares with it |
| `hmlib/gitauth.py`, `accounts.py` | Git logins; harness accounts |
| `hmlib/tools.py`, `window.py` | The shared tools volume; `hm window` |
| `guest/` | The scripts in every project, at `/opt/hm`: a link to the copy of the version that the project has |
| `guest/boot.sh`, `setup.sh` | Runs as long as the container does; prepares a new container |
| `guest/launch`, `guest/tools/*.json` | Starts a tool under an account; one file per tool |
| `guest/qwen-models` | `launch` starts it before Qwen Code, to add new models of the account's servers |
| `guest/acpx`, `claude-worker` | The `acpx` command: starts the real acpx with hm's tools and accounts as agents; the Claude Code of a Claude worker, in the mode that asks before changes |
| `guest/hm-msg` | `hm-msg ls`: the running Claude Code sessions of all accounts in the project, for messages between them |
| `guest/acpx-completion.bash` | The Tab key for `acpx` and `hm-msg` in a project's shell |
| `guest/skills/hm-agents/SKILL.md` | Tells the agents how to give each other work with `acpx`, and how to send messages |
| `guest/git-login` | Git's credential helper, SSH addresses over HTTPS, and the login step of `hm git` |
| `guest/window`, `manager.py`, `tmux.conf` | The workspace and its chooser |
| `guest/bar`, `usage.py` | What the two lines at the bottom show; collects usage |
| `guest/options/`, `skins/`, `skin`, `keys` | Those two lines and the menus for tmux; colours and symbols only; changes the skin; the help |
| `guest/portd.py`, `relay.js` | The two ends of an opened port |
| `guest/seccomp.json` | Docker's default profile plus what a nested Docker needs |
| `guest/update-tools.sh` | Fills the tools volume, in a short-lived container |
| `tests/` | Unit tests with a fake Docker (`tests/fake.py`) |
| `install.sh` | One-line installer; downloads the latest release's `.deb` or `.rpm` |
| `LICENSE` | MIT, for `hm` itself; `build-deb.sh` names it in both packages |
| `packaging/build-deb.sh` | Builds the `.deb` and the `.rpm` into `dist/` (ignored by git). Names the 0.2 whose scripts are in them |
| `packaging/hm-keep` | Run by the packages: keeps a complete copy of every version, for the projects that have it |
| `packaging/made-up.sh` | Makes a later version that nobody will release, for tests |
| `packaging/hm-docker.service` | The Docker service for `hm`'s projects |
| `packaging/hm-docker-fedora.conf` | An addition to that service, in the `.rpm` only: hides firewalld from it |
| `packaging/hm-fw`, `hm-fw.service` | Its firewall rules, and on Fedora its zone in firewalld; puts them back when another program removes them |
| `packaging/apparmor-profile` | Installed as `/etc/apparmor.d/harness-manager` by the `.deb` only. Lets the Docker inside work; it is no protection |
| `packaging/it.sh` | Tests on real Docker, in sections |
| `packaging/side-by-side.sh`, `side-by-side.py` | Its section `side`: a real 0.2 project does not notice 0.3; the probes for that |
| `packaging/move.sh` | Its section `move`: a real 0.2 project moves and comes back, while another one notices nothing |
| `packaging/acpx-test.sh` | Tests `guest/acpx` with the real acpx and a made-up agent; needs no Docker |
| `packaging/acpx-directions.sh` | Runs in a project, for `it.sh`: every tool gives work to every other, each with its own key |
| `packaging/acpx-model.py` | The made-up model, editor and agent for the acpx tests and `messages.sh` |
| `packaging/messages.sh`, `hm-msg-session.py` | Part of the section `agents`: messages between real Claude Code sessions of two accounts; runs in the project and is the terminal of such a session |
| `packaging/break-out.sh` | Optional: acts as a hostile agent and tries to get out of a project |
| `packaging/install-test.sh` | Tests `install.sh`, both packages and `hm update` in a clean container of a given image |
| `packaging/fedora-vm.sh` | Starts an official Fedora Cloud image in a virtual machine with KVM and runs `fedora-test.sh` in it |
| `packaging/fedora-test.sh` | `hm` on Fedora with SELinux enforcing and firewalld on: new projects beside one of the newest 0.2, through reloads and restarts. Lists what SELinux denied |
| `packaging/git-login-test.sh` | Tests `guest/git-login` with real git and a stand-in server; needs no Docker |
| `packaging/docs-test.sh` | Checks that help text, cheat sheet, links and this file map match the code |
| `packaging/release.sh` | Sets the version, commits and pushes. CI does the rest |
| `packaging/publish.sh` | Only for CI: publishes the tested packages and makes the tag |
| `packaging/release-test.sh` | Tests both with a stand-in for GitHub; needs only git |
| `.github/workflows/next.yml` | CI and publishing of 0.3, on its own branches |
| `.github/workflows/package.yml` | The CI of 0.2, for `main` only. The workflow files have to be the same on `main` and `trial` |
| `.github/workflows/break-out.yml` | Runs `break-out.sh`, by hand. No release waits for it |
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
only to look. `packaging/it.sh side` tests this. A command that a user gives for such a project goes to the scripts of 0.2 in
the package. Those bring what is new in 0.2 into a running project, in the same container and without a restart. The install of 0.3
and `hm setup` must never start that. The one exception to `old_try` is `hmlib/move.py`: after a yes it may stop
and start the two containers of that one project, with `docker.old_change`. It removes nothing, except
the container of a private Docker that cannot start, which it makes again with the files of 0.2, and its own short-lived containers that read a volume. Volumes are never touched.
Once it began to stop something, no signal and no closed terminal may keep it from starting that again
(`setup.finishing`, and the messages of `ui.py`, which never fail).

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
- An isolated project has no host mount except `hm`'s scripts, read-only: `/var/lib/harness-manager/versions` at
  `/opt/hm-versions`. It never sees shared accounts.
- `hm rm` never deletes a host project folder. Anything that stops or removes asks first,
  default No; `--yes` answers yes. No terminal and no `--yes` means refuse, and say that
  nothing was changed.
- Root in a project can undo a read-only mount. Anything shared between projects must also
  belong to a user that no project has.
- Text from files, tools or agents is reduced to safe characters before it reaches a tmux
  format or the terminal. On the host, check what a container answers (`ui.clean`): root in a
  project can replace every program in it.
- Never write or unpack in the accounts folder by path: agents can put links there. Open folders with
  `O_NOFOLLOW`, and prepare new files outside of it.
- Never let a normal project be inside the folder of another one, or in a system folder.
- Do not put personal details, private hostnames or addresses in this repo.

Compatibility. From 0.3.0 on, every release must keep existing projects, code, settings and
logins working:

- Updating `hm` never restarts or remakes a project.
- **A project keeps its version of the scripts until something moves it.** So the commands of a newer `hm` must work with
  the scripts of every version since 0.3.0: keep the names, arguments and exit codes of what `hmlib/` starts in `/opt/hm`.
  And the scripts of a newer one must work in containers made by an older one: they may not assume new mounts or variables.
- Never change a copy in `/var/lib/harness-manager/versions`, and never replace that folder: every project has it mounted. The
  path, its place `/opt/hm-versions`, the link `/opt/hm`, `/opt/hm/boot.sh` and the label `hm.version` stay for good.
- Every version has a line in `hmlib/changes.py` that says what older projects need for it, see `docs/development.md`.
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
- Error messages say what to do next. They name projects, never containers, volumes or networks. Docker's
  own text may only follow a sentence of `hm`, when something unexpected failed.
- Print only through `hmlib/ui.py`: `ui.out` and `ui.table` for results, and `ui.done`, `note`, `warn`
  and `step` for messages on stderr. Write a command as `Run: hm ...`, so that it gets its colour.
- Never change the path `/opt/hm/launch` or the arguments in the agent entries of `guest/acpx`: acpx finds a
  saved conversation by the exact command.
- acpx is pinned in `guest/tools/acpx.json`. Raise it only when `packaging/acpx-test.sh` and the CI jobs
  `agents` and `agents_restart` pass with the new version. Projects with an older `hm` go on with the acpx of that one.
- Keep SELinux, AppArmor and firewalld on. Never tell users to turn them off, and never do it in a test.
- Never reload or restart firewalld, and change none of its zones but `hm-projects`: a reload drops rules that the user has not saved.
- Keep the line of the `.deb` the only plain one in `SHA256SUMS`: `hm update` in 0.2.2 to 0.2.5 refuses the file otherwise.
- A worker gets the container's variables, never the caller's: they hold the caller's keys.
- A worker may change files only if the caller passes `--approve-all`. Never make that the default, and never
  let a worker start workers.

When you add something:

- **A command:** the maintainer agreed to a fixed list of twelve, so ask first. Then add it to
  `FUNCTIONS` in `hmlib/cli.py`, to `hmlib/commands.py` and `complete.py`, to `docs/cheatsheet.md`, to the
  list in `packaging/docs-test.sh`, and a test in `tests/`. A story through several modules goes into `tests/test_flow.py`.
- **A setting:** add it to `Project` in `hmlib/config.py` with a default and a check, so old
  settings files still load. Then add the option, question and summary line in `initcmd.py`, and
  `hm set` and `hm ls PROJECT` in `projects.py`.
- **An option:** add it to the parser and to `OPTIONS` in `hmlib/complete.py`. A test compares them.
- **A tool:** add `guest/tools/TOOL.json`, its download in `guest/update-tools.sh`, and its
  name to `ALL_TOOLS` in `hmlib/config.py`; one with accounts also to `TOOLS`.
- **A new release of 0.2:** write it into `v02` in `packaging/build-deb.sh` at once, and nothing else. The package has its
  scripts, for old projects, and refuses to replace a newer 0.2. The `unit` job fails until then. To test before that
  release, `v02=v0.2.8=COMMIT` takes them from a commit. `release.sh` and `publish.sh` refuse to release that.
- **A file:** put it in `hmlib/` or `guest/`. The packages take both folders whole. Scripts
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
packaging/acpx-test.sh     # needs node 22.13 or newer and npm; a CI job of its own
packaging/build-deb.sh     # needs dpkg-deb and rpmbuild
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

Pushes to `trial` and `next-030`, and pull requests to them, run the CI jobs `unit`, `acpx`, `test`, `bases`, `side-by-side`, `move`,
`install` and `fedora` in `next.yml`. When 0.3 goes to `main`, that file becomes `package.yml`, with `main` in its list. The break-out tests are a separate, optional workflow.

**A new number in `VERSION` on `main` publishes a release**, whether you push it or
merge it. If every job passes, the same run publishes the packages it tested and
makes the tag. Nobody is asked again. So change `VERSION` only when the maintainer asks for a
release, and only with `packaging/release.sh`. On another branch, keep the number that `main` has.

**The branch `trial` works the same way**, but what it publishes is a trial version, which `hm update` and the
installer do not offer. The first one is 0.3.0.

**Only the newest commit on `main` is published.** While a new number waits for its tests,
do not push anything else to `main`: the earlier commit is then not published, and the
tests start over for yours. A fix for the release is the exception.

**To stop a release** before its tag exists, put the last released number back in `VERSION`
and push `main`. Cancelling the run on the Actions page stops it only until the next push.

To release: list the changes under `## Unreleased`, commit, and run
`packaging/release.sh patch|minor|major`. It pushes your commits and the number
together. If a test fails there is no tag and no release: push a fix, the number stays.

Never push a `v*` tag or make a release on the GitHub website. A tag blocks that number.
On a commit from before releases worked this way, it also starts the old release job, which
publishes after fewer tests. Sessions that cannot push tags can release, because only `main`
is pushed. If you cannot push `main` either, see `docs/development.md`.

## Read more

- `docs/design.md`: how it works, why, and what was rejected
- `docs/development.md`: checks, CI, releases, tool updates, gotchas
- `docs/status-and-roadmap.md`: what is verified, known limits and bugs, next work
