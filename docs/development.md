# Development

## Local checks

No Docker needed. The `unit` job in CI runs the same:

```bash
python3 -m unittest discover -s tests -t .
scripts="$(awk 'FNR==1 && /^#!.*sh/ {print FILENAME} {nextfile}' $(git ls-files -co --exclude-standard))"
for f in $scripts; do bash -n "$f"; done
shellcheck -S error $scripts
packaging/docs-test.sh          # help, cheat sheet, links, file map
packaging/git-login-test.sh     # needs jq
packaging/release-test.sh       # releases, with a stand-in for GitHub
packaging/acpx-test.sh          # needs node 22.13 or newer and npm; ACPX=FILE skips the download
```

`packaging/build-deb.sh` builds both packages. It needs `dpkg-deb` and `rpmbuild`: the package `rpm` on Ubuntu, `rpm-build` and
`dpkg` on Fedora. `dpkg-deb -c dist/latest/harness-manager.deb` and `rpm -qlp dist/latest/harness-manager.rpm` list what is in them.

The unit tests replace `docker.runner` with the fake in `tests/fake.py`. Tests that need tmux,
git, jq, gpg, zsh or fish are skipped where those are missing. In CI, a missing shell is a failure. `HM_TEST_TMUX=FILE` uses another tmux.
`tests/test_flow.py` drives whole stories through the real command line. Look there first when
something works in one module and not together with the next. `tests/test_ui.py` and
`tests/test_complete.py` use real terminals: they look at the output of several kinds of terminal,
and press Tab in bash, zsh and fish.

`tests/test_qwen_models.py` uses small servers of its own. `QWEN=FILE` also tests with the real Qwen Code; FILE is
its `cli-entry.js`.

`TOOLS=FOLDER packaging/git-login-test.sh` uses the real `fj` and `gt` in that folder.

`./hm` runs from the checkout, with `guest/` beside it. It uses the same settings, accounts and
projects as an installed `hm`, so do not try things out on a machine where you use `hm`. The files in
`guest/` then belong to you and not to root. So root in any project, also in an isolated one, can change
these scripts, which run in all projects. `hm` warns about that when it makes a project.

## Tests on real Docker

`packaging/it.sh` installs the built package and uses it like a person would. It adds `hm`'s Docker
service and makes and removes projects, so it only runs on CI, or with `HM_THROWAWAY=1` on a
machine you can throw away:

```bash
packaging/build-deb.sh
HM_THROWAWAY=1 packaging/it.sh core
```

| Section | Covers |
|---|---|
| `core` | **From the released 0.3.0:** what runs in `hm`'s Docker and its open connection to this machine notice nothing when the new package is installed, and the new firewall rules hold without `hm setup`. The way back to 0.3.0 works too, and on Fedora also an update after firewalld has read the zone of 0.3.0. **Another program empties the firewall:** the rules come back by themselves, and `hm ls` says so once. On Ubuntu also with both kinds of iptables, `nft` and `legacy`. **Every project keeps its version:** with a made-up 0.3.99, another 0.3.99 and a 0.3.98 installed over it, a running and a stopped project have the same files, container and programs; an editor, a window and a port go on; new projects get the new version. And what later versions will do: one running project gets another version and goes back, the complete older `hm` works, unused copies go away. Also `hm init` and what it refuses; Docker inside with a build, Compose, services on `localhost`, a nested memory limit, and the process limit, which counts for both together; `sudo`; file owners; exit codes; unchanged bytes; two accounts at once; ACP `initialize` for the three tools; ports, memory and tool updates without a restart; a restart of Docker and of the project; a container removed by hand; that no container name is shown; stop and `hm rm`. **No advice of `hm` costs a database:** a folder that moved, also behind a link, and a lost settings file, each with the commands that `hm` names; a setup that was cut off; a job in a window, and a stop from elsewhere |
| `isolated` | No host mount but `hm`'s scripts; separate accounts; no `sudo`; code and home after a restart and after losing the container; Docker inside. Then `backup` |
| `backup` | The blocks of "Backup, and another machine" in the cheat sheet, as they are there: a normal project with a database and an isolated one are saved, removed, and come back |
| `git` | GitHub, Gitea and Forgejo: private clone, push, every kind of SSH address, logging in twice, a wrong token, one that was removed, a login made with `gt` or `fj` alone, `hm git` in a project made without Git, saved logins, logins that stay in their project |
| `bases BASE...` | One or more base images: tools, compiler, `sudo`, file owners, Docker inside, restart |
| `window` | The chooser, two devices, a lost connection, cut-off conversations, a program that the kernel stops at the memory cap, and `tests/test_look.py` with the tmux of the image: both lines, skins, menus, the mouse |
| `agents [isolated]` | With a made-up model: Claude, Qwen and Antigravity give work to each other through `acpx`, in nine directions; the right key and address for each account; what a worker may do with and without `--approve-all`; Antigravity's terminal sandbox; the same from `hm run`, `hm enter`, `hm window` and `hm acp`; Tab for `acpx`. Then messages between real Claude Code sessions of two accounts (`messages.sh`): idle, busy, in an editor, and one that skips permission questions; workers and another project get nothing |
| `agents_restart` | Conversations with workers, idle and busy, go on after `hm stop` and in a new container |
| `qwen` | New models reach the real Qwen Code from `hm run`, `hm window`, `hm acp`, a plain `qwen` in `hm enter` and a worker of `acpx`, also in an isolated project; turned off for an account |
| `side [WORD...]` | **The first rule.** The released 0.2.2 with real projects, while this `hm` is installed, set up, used, restarted, undone and removed beside it. Connections and an editor session of the old project stay open all the time. No file of `hm` in an old project changes with the install and `hm setup`. Then each command brings what is new in 0.2 into its running container, and `hm update` into the ones that had no command. `up` raises the process limit of its container and keeps it. `ufw`: the same with that firewall on. `boot`: restarts and an update of the machine's Docker, and what a start of the machine does, in both orders. `current`: with the Docker that `docker_version` in `side-by-side.sh` names, from the start. `newest`: begins with the 0.2 that the package brings, also when that is not released yet. A number such as `0.2.4`: with that release |
| `move [WORD...]` | A project of the released 0.2.2 with a database, logins and conversations moves with `hm update app` and comes back, twice. `hm` is killed on the way three times, loses its terminal once, and gets Ctrl-C at the worst moments. Databases and a volume go along with the commands that `docs/migrating.md` has. The private Docker is broken once, and its network is removed once. Another old project is watched all the time, as in `side`. The words are the same; `current` also adds MySQL and MariaDB. Conversations with workers of `acpx` come along; before 0.2.5, the new `hm` first brings `acpx` into the old project. From 0.2.3 on, a login made with `gt` itself does too |

If `messages.sh` fails with a new Claude Code, that changed something that `hm-msg` relies on: see
[design](design.md#messages-between-claude-code-sessions).

**Antigravity is not pinned**, so a direction with it that fails is only a warning. Read the log of the
`agents` jobs for `::warning::` before a release.

Every check is recorded, none stops the others, and one failure fails the run. When you add one:

- `check NAME COMMAND` must succeed, `same NAME TEXT COMMAND` must print exactly that.
- `refuses NAME TEXT COMMAND` must fail **and** say TEXT. Without the text, a typing mistake in the
  command would pass. The first escape test did: its container never started.

`packaging/install-test.sh ubuntu:24.04` (or `fedora:45`) makes made-up releases of this checkout and of the 0.2 in it, then
runs as root in a clean container of that image. It has no Docker daemon, so it covers the installer, the packages, what `hm setup` installs, the `docker`
group in an old session, `hm update` with made-up releases, and that 0.2 is refused while `hm-docker` is on. Both scripts give the package a
high version number where they need one, so they also work before the number is raised.

**Fedora.** `packaging/fedora-vm.sh` starts an official Cloud image in a virtual machine, with its own kernel, SELinux enforcing
and firewalld on, and runs parts of `packaging/fedora-test.sh` in it: a project of the 0.2 in the package, then 0.3 and new projects
beside it. Or it runs a section of `it.sh`. It needs KVM. A container would not do: it uses the kernel and SELinux of its host.

```bash
packaging/fedora-vm.sh 45-1.4 moby old build project mine new setup beside reload reboot kept keptnew undo back
packaging/fedora-vm.sh 45-1.4 ce "it side newest"
```

After each part it lists what SELinux denied. That fails nothing, so read it in the log. One is expected: with `moby`, a project of 0.2 cannot read a moved file.

The numbers such as `45-1.4` are a release and its compose, from the file names in
`fedora/linux/releases/45/Cloud/x86_64/images` on dl.fedoraproject.org. Fedora supports a release for about 13 months and later
moves it to an archive. Then the job fails to download it, and no release is published until that is changed. Change the numbers in
`next.yml` for each new release, and the supported ones in the README, `AGENTS.md` and the cheat sheet.

**Break-out tests**, `packaging/break-out.sh`, are an optional extra that no release waits for. They act
as a hostile agent with `sudo` in a throwaway project and try to reach the machine, another project and
the shared tools, also from containers inside that have all rights. They only try what `docs/design.md` says is held
back, and look for no holes in the kernel. The workflow runs them on Ubuntu and, in virtual machines, on Fedora. Start them on the Actions page, workflow `break-out`, or with
`gh workflow run break-out.yml` (once that file is on `main`). The lines
that start with `control` do the same without the user namespace, and must get out. A red line means that
something got out or that a check proved nothing: read which, and tell the maintainer.

## CI

`.github/workflows/next.yml` runs on `trial`, `next-030` and pull requests to them. Forks and other branches never publish.
`package.yml` is the CI of 0.2 and runs only for `main`. When 0.3 goes there, `next.yml` takes its place, with `main` in its list.
The token is read-only except in `release`.

| Job | What |
|---|---|
| `unit` | The local checks; says whether `VERSION` is new; builds the `.deb` and the `.rpm` that the other jobs test and `release` publishes |
| `acpx` | `acpx-test.sh`: names, settings, a repository's `.acpxrc.json`, keys, sandboxes and restarts, with the real acpx and a made-up agent |
| `test` | One job per section of `it.sh`, on Ubuntu 24.04. `core` also on 26.04, and `window` also with Debian 12, which has an old tmux |
| `bases` | Every base image, two per job |
| `side-by-side` | `it.sh side` on Ubuntu 24.04 and 26.04: from 0.2.2 and from `newest`, each also with `current`, from 0.2.4 on 24.04, with `boot` on both, and with `ufw` on 24.04 |
| `move` | `it.sh move` on Ubuntu 24.04 with its Docker 28, from 0.2.2 and `newest`; with `current` from 0.2.4 and `newest`; and on 26.04 with `current`, from 0.2.2 and `newest` |
| `install` | `install-test.sh` on clean Ubuntu 24.04 and 26.04, Debian 13, Fedora 44 and 45: also a missing checksum, a package that cannot be installed, both ways between 0.2 and 0.3, and `hm update` from the published 0.2.2 to 0.2.5 (`.deb` only) |
| `fedora` | `fedora-vm.sh` on Fedora 44 and 45. `life`, on both with Fedora's `moby-engine` and with Docker from get.docker.com: new projects beside one of 0.2, with firewall rules of the owner, while firewalld is reloaded, restarted and given a direct rule, and services of the machine that they do not reach until a port is opened for them, each Docker restarts and the machine reboots; then undo. `core`, `isolated`, `side newest` and `move newest` of `it.sh`, on 44 with `moby-engine` and on 45 with Docker's |
| `release` | Only for a new `VERSION` on `main` or `trial`, after all others: publishes, makes the tag, then installs from it |

Each run's summary page has a table of all checks.

`v*` tags start nothing on commits that have this workflow. GitHub reads the workflow from
the tagged commit, so on an older commit, or a branch that was not updated since, a tag
still starts the old `release` job. That one waits for fewer tests and publishes before
the files are there. To close this for a branch, merge `main` into it.

`core` begins with the released 0.3.0. It does not make a project with that version yet. Add that before a release that changes something in projects.

## How a version says what projects need

A project keeps the version of `hm` that made it, see [design](design.md#every-project-has-its-own-version). Before a release, add a line for its number to
`CHANGES` in `hmlib/changes.py`. A unit test and `packaging/release.sh` refuse a version without one.

| Kind | When | What `hm ls` says of an older project |
|---|---|---|
| `LIVE` | Only scripts that start again by themselves or with the next command, settings, limits, ports. Also when nothing in projects changed | `0.3.1, no restart for 0.3.2` |
| `RESTART` | `boot.sh`, or anything about the Docker inside | `0.3.1, restart for 0.3.2` |
| `MOVE` | A mount, a capability, seccomp, a label: whatever `plan.create_args` gives a container. Avoid it, as programs installed by hand are lost | `0.3.1, move with hm update app` |

`Change(RESTART, security=True)` says that projects have a security hole until they get this version. The row is then red, and `hm ls` warns. Nothing restarts by itself.
Who skips versions sees the strongest kind of all of them. `hm` cannot apply a change to a project yet: the first version that has one brings that too.

`packaging/made-up.sh 0.3.99 RESTART`, in an unpacked package or a copy of the repository, makes a later version for tests.

## Release

Versions follow semantic versioning. Breaking means a change to `hm` commands and
options, saved settings, stored logins, or existing projects that users would have to fix.

| Kind | Use for |
|---|---|
| `patch` | Bug fixes only |
| `minor` | New, compatible features. Before 1.0.0, breaking changes too |
| `major` | Breaking changes |

1. List the changes under `## Unreleased` in `CHANGELOG.md`; they become the release
   notes. Say in `hmlib/changes.py` what projects need for it. Commit to `main`. You do not have to push first.
2. On a clean `main` that is not behind GitHub, run `packaging/release.sh minor` (or
   `patch`, `major`). `YES=1` skips the question. It updates `VERSION` and
   `CHANGELOG.md`, commits, and pushes `main` with everything you had not pushed yet.
3. CI tests that commit once. If every job passes, `release` publishes it by itself.
   Follow it on the Actions page, or with `gh run list --commit COMMIT`. Until it is out,
   push nothing else to `main`.

`release` runs `packaging/publish.sh`. It makes a draft, adds
`harness-manager_VERSION_all.deb`, `harness-manager-VERSION-1.noarch.rpm`, `harness-manager.deb`,
`harness-manager.rpm` and `SHA256SUMS`, and publishes the draft last. GitHub makes the tag at that moment, at the tested commit. So
a tag always means that the tests passed, and "latest", which `install.sh` and
`hm update` read, always has its files.

To check all of a release's files at once: `sed 's/^# //' SHA256SUMS | sha256sum --check`.
Only `harness-manager.deb` has a plain line, because `hm update` in 0.2.2 to 0.2.5 accepts no other.

### Trial versions

A trial version comes from the branch `trial`, while `main` and normal updates stay where they are. Run the same
`packaging/release.sh` there. CI publishes it as a pre-release: "latest" does not change, so `hm update` and
`install.sh` do not offer it. People get it with its number, as in `docs/migrating.md`. The next one gets a new number.

- `main` can release lower numbers after it, for example 0.2.9 after the trial 0.3.0, because `publish.sh` leaves trials out when it
  looks for the newest number. `main` has that since 0.2.6.
- **Its package has the scripts of the newest 0.2.** When another 0.2 comes out before the trial, `v02` in `build-deb.sh` has to name it first,
  or CI stops. With a commit in that line, `release.sh` and `publish.sh` refuse.
- **The files in `.github/workflows` have to be the same on `main` and `trial`.** GitHub does not let a workflow release a commit whose
  workflow files are not those of the default branch (from its REST documentation; not seen here). So `main` also has `next.yml` and
  `break-out.yml`, which do not run there. Change such a file on `main` first, then on `trial`. `release.sh` and `publish.sh` refuse otherwise.
- The number of a trial is taken: with a trial 0.3.0, `release.sh minor` on 0.2.x says that v0.3.0 is released already.
- When the trial is good, merge `trial` into `main` and release a new number there. A trial does not turn into a normal release.

### When something fails

**If a test job fails**, there is no tag and no release. If `release` fails, there may be.

| What failed | Do this |
|---|---|
| A test, because of the change | Push a fix to `main`. The number is still new, so that push is published if it passes. To add notes for the fix, put them under `## Unreleased` and run `packaging/release.sh current`, which moves them under the same number |
| A test, because of an outage | Run the failed jobs again on the Actions page, or `gh run rerun RUN --failed` |
| `release`, because of an outage | The same. It replaces a draft that was left behind, or sees that the release is out and only installs from it |
| `release` of a trial, and it says that the workflow files are not those of `main` | Running it again does not help. Make them the same on both branches, push `main`, then run the job again if the trial's commit has them, or push `trial` |
| `release`, and it says that the commit is NOT in the release | The commit was pushed in the seconds in which the one before it was published. Move its notes back under `## Unreleased` and release a new number |

**Only the newest commit on `main` is published.** If you push while a number is waiting,
the earlier commit is not published, even if it passes. Its `release` job says so and stays
green. The tests start over for your commit, and that one is published if it passes. So a
fix under the same number is never left out, but every push delays the release. Running the
jobs of the earlier commit again publishes nothing.

**To stop a release**, put the last released number back in `VERSION` and push `main`
before the tag exists. The notes can stay where they are; the next `release.sh` moves them.
Cancelling the run stops it too, but the next push to `main` starts it again.

`release` jobs run one at a time, and GitHub keeps only one waiting: another one shows as
cancelled. If that is the job of the newest commit, run it again.

**If you cannot push tags:** you do not need to. **If you cannot push `main`:** ask the
maintainer to run `release.sh`, or open a pull request that changes `VERSION` and gives
`CHANGELOG.md` a heading like `## 1.2.3 - 2030-01-31` below `## Unreleased`. Merging it
publishes the release if the tests pass, so say that in the pull request.

## Updating tools

Harnesses, Git CLIs, Node and Docker are not pinned; `acpx` is, in `guest/tools/acpx.json`, for every version of `hm` by itself. `hm update tools` takes the newest, checks that it
starts, and keeps the previous version. So a new `hm` release is not needed for a new Claude Code,
but a new tool version can also break something that worked at release time.

| Pinned by tag | Where |
|---|---|
| Base images | `PRESETS` in `hmlib/config.py` |
| Image for `hm`'s own small containers | `BASE` in `hmlib/plan.py` |

`guest/seccomp.json` is generated from Docker's default profile. Generate it again now and then,
and keep the added calls few.

## Gotchas

- **systemd refuses to start `hm-docker`** after three starts within a minute. Run
  `systemctl reset-failed hm-docker` before every restart, in code and in tests.
- **There are two Dockers.** `docker ps` shows the machine's, with the old projects. `hm`'s own is
  `docker -H unix:///run/hm-docker.sock ps`. `it.sh` sets `DOCKER_HOST` for its own commands; `hm` ignores that variable.
- **The packages need the tag, or the commit, in `v02` of `build-deb.sh`.** In a shallow clone, run `git fetch --unshallow --tags` before `build-deb.sh`.
- **`iptables -F`, or `ufw` and `netfilter-persistent` when they load rules,** can remove the lines that lead to `HM-FORWARD`. New
  projects then have no internet or can reach each other. `hm setup --check` sees it, and `hm setup` repairs it without a restart.
- **`start_new_session` does not protect a command from Ctrl-C at once.** Between the fork and `setsid` it is still in the group of
  the terminal, and a Ctrl-C then ends it before it has begun. `run_apart` in `docker.py` starts it again. The job `move` presses
  Ctrl-C hundreds of times for this.
- **A server in the tests** that keeps its files in a host folder needs `--userns=host` to find them
  under the same user after the remap. Never use that for a project. Only the container that fills
  `hm-tools` has it too, so that no project owns those files.
- **Read-only mounts** can be made writable by root in a project. Owners and modes protect shared
  files, not `:ro`.
- **Antigravity's installer** takes only `--dir`, and always installs the newest version.
- **`fj`** needs glibc 2.39 or newer and OpenSSL 3, and its version command is `fj version`. `setup.sh`
  leaves it out where glibc is older, such as in Debian 12.
- **Codeberg has outages.** Then `fj` is missing until the next `hm update tools`. The Forgejo test
  image comes from there too.
- **`gt`** needs Gitea 28 or newer.
- **`postinst` cannot install Docker**: apt is locked while it runs.
- **Almost every `hm` command imports `cli.py`, `docker.py`, `ui.py`, `config.py` and `old.py`.** Import slow modules
  of Python, such as `tarfile`, only in the function that needs them. The package compiles `hmlib/` when it is
  installed, as you cannot write there and Python would do it again at every start.
- **`x | head -1` and `x | grep -q` under `pipefail`** can fail with exit code 141, because the
  reader closes the pipe early. Use `sed -n 1p`, or `grep` with its output thrown away.
- **An `EXIT` trap does not change the exit code** unless it calls `exit`.
- **Do not make a release on the GitHub website, or push a `v*` tag.** Nothing adds the
  files, so "latest" would point to a release that `install.sh` and `hm update` cannot
  download. A tag without a release makes `release` stop, unless it is at the commit
  that was tested. To repair either, delete the release and the tag, then run all jobs
  of the newest CI run on `main` again. v0.1.0 was made this way and has no files; ignore it.
- **Release tags are made by GitHub**, so they are not in your clone until you run
  `git fetch --tags`. `release.sh` does that itself.
- **A new 0.2 release** goes into `v02` in `packaging/build-deb.sh`, and nowhere else. All tests read it there. `v02=v0.2.9=COMMIT` tests with
  one that is not released yet: the package then calls it 0.2.9. `CHANGELOG.md` has its notes under `## 0.2.9 - not released yet` until then. The `unit` job fails as soon as the tag exists, until the line names it.
- **Testing `gh` on your own machine:** `gh` finds your real login through
  `XDG_CONFIG_HOME` and the desktop keyring even if you change `HOME`, and its credential
  helper prints that token. Unset the first and `DBUS_SESSION_BUS_ADDRESS`.
