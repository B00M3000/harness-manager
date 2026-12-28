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

On Debian or Ubuntu, `packaging/build-deb.sh` builds the package and
`dpkg-deb -c dist/latest/harness-manager.deb` lists what is in it.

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

`packaging/it.sh` installs the built package and uses it like a person would. It changes Docker's
settings and makes and removes projects, so it only runs on CI, or with `HM_THROWAWAY=1` on a
machine you can throw away:

```bash
packaging/build-deb.sh
HM_THROWAWAY=1 packaging/it.sh core
```

| Section | Covers |
|---|---|
| `core` | `hm init` and what it refuses; Docker inside with a build, Compose, services on `localhost` and a nested memory limit; `sudo`; file owners; exit codes; unchanged bytes; two accounts at once; ACP `initialize` for the three tools; ports, memory and tool updates without a restart; a restart of Docker and of the project; a container removed by hand; that no container name is shown; stop and `hm rm` |
| `isolated` | No host mount but the guest folder; separate accounts; no `sudo`; code and home after a restart and after losing the container; Docker inside |
| `git` | GitHub, Gitea and Forgejo: private clone, push, every kind of SSH address, logging in twice, a wrong token, a login made with `gt` or `fj` alone, `hm git` in a project made without Git, saved logins, logins that stay in their project |
| `bases BASE...` | One or more base images: tools, compiler, `sudo`, file owners, Docker inside, restart |
| `window` | The chooser, two devices, a lost connection, cut-off conversations, and `tests/test_look.py` with the tmux of the image: both lines, skins, menus, the mouse |
| `agents [isolated]` | With a made-up model: Claude, Qwen and Antigravity give work to each other through `acpx`, in nine directions; the right key and address for each account; what a worker may do with and without `--approve-all`; Antigravity's terminal sandbox; the same from `hm run`, `hm enter`, `hm window` and `hm acp`; Tab for `acpx` |
| `agents_restart` | Conversations with workers, idle and busy, go on after `hm stop` and in a new container |
| `qwen` | New models reach the real Qwen Code from `hm run`, `hm window`, `hm acp`, a plain `qwen` in `hm enter` and a worker of `acpx`, also in an isolated project; turned off for an account |
| `upgrade [VERSION [COMMIT]]` | Installs a released version, makes projects with stand-in logins and a real Git login, upgrades, moves, compares, undoes it, changes things in the old version, and moves again |

**Antigravity is not pinned**, so a direction with it that fails is only a warning. Read the log of the
`agents` jobs for `::warning::` before a release.

Every check is recorded, none stops the others, and one failure fails the run. When you add one:

- `check NAME COMMAND` must succeed, `same NAME TEXT COMMAND` must print exactly that.
- `refuses NAME TEXT COMMAND` must fail **and** say TEXT. Without the text, a typing mistake in the
  command would pass. The first escape test did: its container never started.

`packaging/install-test.sh` runs as root in a clean container with the repo at `/repo`. It has no
Docker daemon, so it covers the installer, the package, what `hm setup` installs, the `docker`
group in an old session, and `hm update` with made-up releases. Both scripts give the package a
high version number where they need one, so they also work before the number is raised.

**Break-out tests**, `packaging/break-out.sh`, are an optional extra that no release waits for. They act
as a hostile agent with `sudo` in a throwaway project and try to reach the machine, another project and
the shared tools, also from containers inside that have all rights. They only try what `docs/design.md` says is held
back, and look for no holes in the kernel. Start them on the Actions page, workflow `break-out`, or with
`gh workflow run break-out.yml` (once that file is on `main`). The lines
that start with `control` do the same without the user namespace, and must get out. A red line means that
something got out or that a check proved nothing: read which, and tell the maintainer.

## CI

`.github/workflows/package.yml` runs on `main` and pull requests. Forks and other branches never publish.
The token is read-only except in `release`.

| Job | What |
|---|---|
| `unit` | The local checks; says whether `VERSION` is new; builds the `.deb` that the other jobs test and `release` publishes |
| `acpx` | `acpx-test.sh`: names, settings, a repository's `.acpxrc.json`, keys, sandboxes and restarts, with the real acpx and a made-up agent |
| `test` | One job per section of `it.sh`, on Ubuntu 24.04. `core` also on 26.04, and `window` also with Debian 12, which has an old tmux |
| `bases` | Every base image, two per job |
| `upgrade` | From 0.1.0, 0.2.1, the newest 0.2, and 0.2.5 from its commit until that is released, each with the steps that a user of it takes |
| `install` | `install-test.sh` on clean Ubuntu 24.04, Ubuntu 26.04 and Debian 13 |
| `release` | Only for a new `VERSION` on `main`, after all others: publishes, makes the tag, then installs from it |

Each run's summary page has a table of all checks.

`v*` tags start nothing on commits that have this workflow. GitHub reads the workflow from
the tagged commit, so on an older commit, or a branch that was not updated since, a tag
still starts the old `release` job. That one waits for fewer tests and publishes before
the files are there. To close this for a branch, merge `main` into it.

`upgrade` in `it.sh` knows only versions before 0.3. After 0.3.0 is released, add a way that starts
from it: nothing has to be moved then, so the same containers must still be running.

## Release

Versions follow semantic versioning. Breaking means a change to `hm` commands and
options, saved settings, stored logins, or existing projects that users would have to fix.

| Kind | Use for |
|---|---|
| `patch` | Bug fixes only |
| `minor` | New, compatible features. Before 1.0.0, breaking changes too |
| `major` | Breaking changes |

1. List the changes under `## Unreleased` in `CHANGELOG.md`; they become the release
   notes. Commit to `main`. You do not have to push first.
2. On a clean `main` that is not behind GitHub, run `packaging/release.sh minor` (or
   `patch`, `major`). `YES=1` skips the question. It updates `VERSION` and
   `CHANGELOG.md`, commits, and pushes `main` with everything you had not pushed yet.
3. CI tests that commit once. If every job passes, `release` publishes it by itself.
   Follow it on the Actions page, or with `gh run list --commit COMMIT`. Until it is out,
   push nothing else to `main`.

`release` runs `packaging/publish.sh`. It makes a draft, adds
`harness-manager_VERSION_all.deb`, `harness-manager.deb` and `SHA256SUMS`, and
publishes the draft last. GitHub makes the tag at that moment, at the tested commit. So
a tag always means that the tests passed, and "latest", which `install.sh` and
`hm update` read, always has its files.

**If a test job fails**, there is no tag and no release. If `release` fails, there may be.

| What failed | Do this |
|---|---|
| A test, because of the change | Push a fix to `main`. The number is still new, so that push is published if it passes. To add notes for the fix, put them under `## Unreleased` and run `packaging/release.sh current`, which moves them under the same number |
| A test, because of an outage | Run the failed jobs again on the Actions page, or `gh run rerun RUN --failed` |
| `release`, because of an outage | The same. It replaces a draft that was left behind, or sees that the release is out and only installs from it |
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

Harnesses, Git CLIs, Node and Docker are not pinned; `acpx` is, in `guest/update-tools.sh`. `hm update tools` takes the newest, checks that it
starts, and keeps the previous version. So a new `hm` release is not needed for a new Claude Code,
but a new tool version can also break something that worked at release time.

| Pinned by tag | Where |
|---|---|
| Base images | `PRESETS` in `hmlib/config.py` |
| Image for `hm`'s own small containers | `BASE` in `hmlib/plan.py` |

`guest/seccomp.json` is generated from Docker's default profile. Generate it again now and then,
and keep the added calls few.

## Gotchas

- **systemd refuses to start Docker** after three starts within a minute. Run
  `systemctl reset-failed docker.service` before every restart, in code and in tests.
- **Remapping hides everything.** After `hm setup` or the move from 0.2, `docker ps -a` and `docker volume ls` show only
  what was made since. The old data is in `/var/lib/docker` itself, the new in a subfolder there.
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
- **Every `hm` command imports `cli.py`, `docker.py`, `ui.py` and `migrations.py`.** Import slow modules
  of Python, such as `tarfile`, only in the function that needs them. The package compiles `hmlib/` when it is
  installed, as you cannot write there and Python would do it again at every start.
- **`x | head -1` and `x | grep -q` under `pipefail`** can fail with exit code 141, because the
  reader closes the pipe early. Use `sed -n 1p`, or `grep` with its output thrown away.
- **An `EXIT` trap does not change the exit code** unless it calls `exit`.
- **Do not make a release on the GitHub website, or push a `v*` tag.** Nothing adds the
  files, so "latest" would point to a release that `install.sh` and `hm update` cannot
  download. A tag without a release makes `release` stop, unless it is at the commit
  that was tested. To repair either, delete the release and the tag, then run all jobs
  of the newest CI run on `main` again. v0.1.0 was made this way and has no files; ignore it. The
  `upgrade` test builds it from its tag.
- **Release tags are made by GitHub**, so they are not in your clone until you run
  `git fetch --tags`. `release.sh` does that itself.
- **A new 0.2 release** is the version to go back to from then on. Name it in `STEPS` in
  `hmlib/migrations.py` and in `docs/migrating.md`.
- **Testing `gh` on your own machine:** `gh` finds your real login through
  `XDG_CONFIG_HOME` and the desktop keyring even if you change `HOME`, and its credential
  helper prints that token. Unset the first and `DBUS_SESSION_BUS_ADDRESS`.
