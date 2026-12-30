# harness-manager: guide for coding agents

`hm` is a Bash CLI that runs coding harnesses (Claude Code, Qwen Code,
Antigravity CLI) in one container per project. A tool can run under several named
accounts. Each project can have its own rootless Docker daemon. Editors connect
over ACP (Agent Client Protocol) through `docker exec`. Supported systems are
Ubuntu (24.04, 26.04) and Fedora (44, 45), no others; Debian may work but is not promised.
It ships as a `.deb` and an `.rpm`, built from one list of files. The repo is public.

Read `README.md` and `docs/cheatsheet.md` for the user's view, then this file. Read `docs/design.md` before
changing how containers, logins or Docker work.

## File map

| Path | What it is |
|---|---|
| `hm` | The CLI on the host. The comment block at the top is also the help text |
| `init.sh` | `hm init`; sourced by `hm`, so it uses `hm`'s functions and variables |
| `update.sh` | `hm update`; sourced by `hm`. The new version finishes the upgrade |
| `additions` | The list of everything that hm brings into running projects of an older hm. A new feature is a few lines here |
| `additions.sh` | Brings it: which projects, when, what the user reads; sourced by `hm` |
| `bring` | Runs inside the container, sent by `additions.sh`: puts the files in place, checks them, takes them out again |
| `acpx-packages` | acpx and what it needs, with checksums, for projects without npm. Made by `packaging/acpx-packages.sh` |
| `complete.sh` | What Tab suggests; sourced by `hm` |
| `harness` | Runs inside the container: picks the account, starts the tool |
| `qwen-models` | Runs inside the container: `harness` starts it before Qwen Code, to add new models of the account's servers (Python) |
| `git-login` | Runs inside the container: Git's credential helper, SSH addresses over HTTPS, and the login step of `hm auth`. `hm` also sends it into older containers |
| `acpx` | Runs inside the container: the `acpx` command, which starts the real acpx with hm's tools and accounts as agents |
| `claude-worker` | Runs inside the container: starts Claude Code for a Claude worker, in the mode that asks before changes |
| `hm-msg` | Runs inside the container: lists the Claude Code sessions of all accounts in the project, for Claude's own `SendMessage` tool |
| `acpx-completion.bash` | Tab completion for `acpx` and `hm-msg` in a project's shell |
| `skills/hm-agents/SKILL.md` | Tells the agents how to give each other work with `acpx`, and messages |
| `Dockerfile` | `tools` stage (harnesses and Git CLIs in `/opt/hm`), then the project's base image |
| `compose.yaml` | The project container |
| `compose.docker.yaml` | Adds the private Docker daemon (the sidecar) |
| `compose.apparmor.yaml` | Adds the AppArmor profile to the sidecar, where the host needs it |
| `install.sh` | One-line installer; downloads the latest release's `.deb` or `.rpm` |
| `zed-settings.json` | Example ACP entries for the Zed editor |
| `LICENSE` | MIT, for `hm` itself; `build-deb.sh` names it in both packages |
| `VERSION`, `CHANGELOG.md` | Release number and notes; `packaging/release.sh` updates both |
| `packaging/build-deb.sh` | Builds the `.deb` and the `.rpm` into `dist/` (ignored by git) |
| `packaging/apparmor-profile` | Installed as `/etc/apparmor.d/harness-manager` by the `.deb` only |
| `packaging/smoke-test.sh` | Builds the image; tests versions, accounts, ACP, nested Docker |
| `packaging/init-test.sh` | Tests `hm init`, `hm enter`, Git logins and base images |
| `packaging/git-login-test.sh` | Tests `git-login` with real git and a stand-in server; needs no Docker |
| `packaging/acpx-test.sh` | Tests `acpx` with the real acpx and a made-up agent; needs no Docker |
| `packaging/acpx-image-test.sh` | Builds the image, runs `acpx-directions.sh` in it, and restarts the container in between |
| `packaging/acpx-directions.sh` | Runs in the container: every tool gives work to every other, each with its own key, with and without `--approve-all`, and new models for a Qwen worker |
| `packaging/acpx-model.py` | The made-up model, editor and agent for the acpx and hm-msg tests |
| `packaging/hm-msg-test.py` | Tests `hm-msg` with made-up sessions; needs no Docker. `acpx-test.sh` runs it too |
| `packaging/hm-msg-image-test.sh` | Real Claude Code sessions of two accounts and two projects send each other messages; `acpx-image-test.sh` runs it at its end |
| `packaging/hm-msg-session.py` | Runs in the container: such a session in a terminal, for that test |
| `packaging/install-test.sh` | Tests `install.sh` and `hm update` in a clean container of a given image |
| `packaging/completion.bash` | The shell's side of Tab completion in bash |
| `packaging/docs-test.sh` | Checks that help text, cheat sheet, links and this file map match the code |
| `packaging/qwen-models-test.py` | Tests `qwen-models` with stand-in servers; `smoke-test.sh` runs it with the real Qwen Code too |
| `packaging/upgrade-test.sh` | Upgrades a running project from an older release, with `hm update` where that has it; checks nothing is lost |
| `packaging/additions-test.sh` | What hm brings into running projects when something is in the way: no network, a broken addition, a full disk, Ctrl-C, several at once. `upgrade-test.sh` runs it |
| `packaging/acpx-packages.sh` | Writes `acpx-packages` again after a change of `ACPX_VERSION` |
| `packaging/fedora-vm.sh` | Starts an official Fedora Cloud image in a virtual machine with KVM, installs the `.rpm` and runs `fedora-test.sh` in it |
| `packaging/fedora-test.sh` | Tests `hm` on Fedora with SELinux enforcing, and lists what SELinux denied |
| `packaging/release.sh` | Starts a release: sets the version, commits and pushes `main`. Makes no tag |
| `packaging/publish.sh` | Run by CI only: publishes the tested packages, which makes the tag |
| `packaging/release-test.sh` | Tests those two with throwaway repositories and a stand-in `gh` |
| `.github/workflows/package.yml` | CI, and publishing when `VERSION` on `main` is new |
| `.github/workflows/next.yml`, `break-out.yml` | The CI of hm 0.3, for its own branches. Here only because GitHub refuses to publish a trial whose workflow files are not those of `main` |

On a user's machine: settings are in `~/.config/harness-manager/PROJECT.env`,
containers are `hm-PROJECT` and `hm-PROJECT-docker`, harness logins are in the
`hm-accounts` volume, and Git logins are in the project's `git-auth` volume.

## Rules for changes

Security, do not weaken these without the maintainer's agreement:

- Never mount the host's Docker socket into a container.
- Keep `cap_drop: [ALL]` and `no-new-privileges` on the project container.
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
- Never change the path `/opt/hm/launch` or the arguments in `acpx`'s agent entries: acpx
  finds a saved conversation by the exact command.
- acpx is pinned, because small versions change its command line. Update it only when
  `acpx-test.sh` and `acpx-image-test.sh` pass with the new version, and run `packaging/acpx-packages.sh` with it.
- `hm-msg` never sends and never trusts a session file alone: the accounts folder is shared by all projects.
- A worker gets the container's variables, never the caller's: they hold the caller's keys.
- A worker may change files only if the caller passes `--approve-all`. Never make that
  the default, and never let a worker start workers.
- Do not restart containers automatically: that cuts off running agents. Whatever makes a running container again asks first
  (`keep_running` in `hm`), goes on without it after a no, and says so if there is no terminal to ask. Use Compose's own hash to decide, and do not start Compose if nothing has to change.
- What `hm` brings into a running project may not stop, replace or break anything there. Every file is replaced by a
  rename, the old one is kept, and it is put back if a check fails. `hm update` never fails because of a project.
- Keep SELinux and AppArmor on. Never tell users to turn them off, and never do it in a test.
- Keep the plain line of the `.deb` the only plain one in `SHA256SUMS`: `hm update` in
  0.2.2 to 0.2.5 refuses the file otherwise.

When you add something:

- **Any feature:** say in `CHANGELOG.md` whether it reaches running projects. If it needs no restart, it must: add it to
  the list `additions`, with a check, and to the `Dockerfile` for new images. Its test starts from a running
  project of 0.2.2, in `packaging/upgrade-test.sh`. If it needs a restart or a new container, say that instead.
- **A command:** add it to the `case` in `hm` and to the comment block at the top.
  Say in `suggest` in `complete.sh` what Tab offers after it.
  `usage` prints lines 2-21, so change that range if the block grows.
- **A setting:** add it to the `settings` array and `finish_settings` in `hm`,
  export it if Compose needs it, then add the option, question, summary line and
  help in `init.sh`. Values are single lines.
- **A file needed at run time:** add it to the `install` lines in
  `packaging/build-deb.sh`, or the packages will not contain it.
- **User-visible changes:** update `README.md`, `docs/cheatsheet.md` and
  `## Unreleased` in `CHANGELOG.md`, and `docs/quickstart.md` if the first steps
  change. Add a check to a test script. `packaging/docs-test.sh` must pass.
- **A change to stored settings, logins or volumes:** the new version converts them
  in `hm update --plan OLD` (before the install, changes nothing) and
  `hm update --finish OLD` (after it). Keep both in every version, and test the
  upgrade with `packaging/upgrade-test.sh`.

Keep the code plain Bash with short comments that say why. `acpx`, `qwen-models` and `hm-msg` are Python,
with only its standard library.

## Check your work

Without Docker, from the repo root:

```bash
for f in hm harness git-login claude-worker bring *.sh *.bash packaging/*.{sh,bash}; do bash -n "$f"; done
shellcheck -s bash -S error hm harness git-login claude-worker bring *.sh *.bash packaging/*.{sh,bash}
python3 -c 'import ast,sys; [ast.parse(open(f).read(), f) for f in sys.argv[1:]]' acpx qwen-models hm-msg packaging/*.py
packaging/docs-test.sh
packaging/release-test.sh
packaging/qwen-models-test.py
packaging/git-login-test.sh   # needs jq and python3
packaging/acpx-test.sh        # needs node 22.13 or newer, npm and python3
packaging/hm-msg-test.py
packaging/build-deb.sh        # needs dpkg-deb and rpmbuild
```

With Docker, run the checkout directly:

```bash
./hm build
mkdir -p /tmp/hm-try && ./hm up /tmp/hm-try --no-docker
./hm enter hm-try -- harness claude --version
./hm down hm-try
```

The full tests need `hm` installed from its package, and they create and remove
containers. Use a throwaway machine or let CI run them. See
`docs/development.md`. If you had no Docker, say so instead of calling a change
tested.

## Test and release

Pushes to `main` and pull requests run the CI jobs `build`, `package`, `install`,
`fedora`, `init`, `acpx` and `upgrade`.

**A new number in `VERSION` on `main` publishes a release**, whether you push it or
merge it. If every job passes, the same run publishes the packages it tested and
makes the tag. Nobody is asked again. So change `VERSION` only when the maintainer asks for a
release, and only with `packaging/release.sh`.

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
