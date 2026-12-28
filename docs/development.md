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
```

On Ubuntu, `packaging/build-deb.sh` builds the package and
`dpkg-deb -c dist/latest/harness-manager.deb` lists what is in it.

The unit tests replace `docker.runner` with the fake in `tests/fake.py`. Tests that need tmux,
git, jq or gpg are skipped where those are missing. `HM_TEST_TMUX=FILE` uses another tmux.
`tests/test_flow.py` drives whole stories through the real command line. Look there first when
something works in one module and not together with the next.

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
| `core` | `hm init` and what it refuses; Docker inside with a build, Compose, services on `localhost` and a nested memory limit; `sudo`; file owners; exit codes; unchanged bytes; two accounts at once; ACP `initialize` for the three tools; ports, memory and tool updates without a restart; a restart of Docker and of the project; a container removed by hand; stop and `hm rm` |
| `isolated` | No host mount but the guest folder; separate accounts; no `sudo`; code and home after a restart and after losing the container; Docker inside |
| `git` | GitHub, Gitea and Forgejo: private clone, push, every kind of SSH address, logging in twice, a wrong token, a login made with `gt` or `fj` alone, `hm auth` in a project made without Git, saved logins, logins that stay in their project |
| `bases BASE...` | One or more base images: tools, compiler, `sudo`, file owners, Docker inside, restart |
| `window` | The chooser, two devices, a lost connection, cut-off conversations, the usage bar |
| `security` | How containers are made; root in a project against the VM, also from privileged nested containers that are shown to have started; one project against another; no project without user namespaces |
| `side [WORD...]` | **The first rule.** The released 0.2.2 with real projects, while this `hm` is installed, set up, used, restarted, undone and removed beside it. Connections and an editor session of the old project stay open all the time. `ufw`: the same with that firewall on. `boot`: restarts and an update of the machine's Docker, and what a start of the machine does, in both orders. `current`: with the Docker that `docker_version` in `side-by-side.sh` names, from the start. `newest`: begins with the newest 0.2 instead |
| `move [WORD...]` | A project of the released 0.2.2 with a database, logins and conversations moves with `hm update app` and comes back, twice. `hm` is killed on the way three times, loses its terminal once, and gets Ctrl-C at the worst moments. Databases and a volume go along with the commands that `docs/migrating.md` has. The private Docker is broken once, and its network is removed once. Another old project is watched all the time, as in `side`. The words are the same; `current` also adds MySQL and MariaDB |

Every check is recorded, none stops the others, and one failure fails the run. When you add one:

- `check NAME COMMAND` must succeed, `same NAME TEXT COMMAND` must print exactly that.
- `refuses NAME TEXT COMMAND` must fail **and** say TEXT. Without the text, a typing mistake in the
  command would pass. The first escape test did: its container never started.

`packaging/install-test.sh` runs as root in a clean container with the repo at `/repo`. It has no
Docker daemon, so it covers the installer, the package, what `hm setup` installs, the `docker`
group in an old session, `hm update` with made-up releases, and that 0.2 is refused while `hm-docker` is on. Both scripts give the package a
high version number where they need one, so they also work before the number is raised.

## CI

`.github/workflows/package.yml` runs on `main` and pull requests. Tags start nothing. The token is
read-only except in `release`.

| Job | What |
|---|---|
| `unit` | The local checks; says whether `VERSION` is new; builds the `.deb` that the other jobs test and `release` publishes |
| `test` | One job per section of `it.sh`, on Ubuntu 24.04. `core` also on 26.04, and `window` also with Debian 12, which has an old tmux |
| `bases` | Every base image, two per job |
| `side-by-side` | `it.sh side` on Ubuntu 24.04 and 26.04, each also with `current` and with `boot`, and with `ufw` on 24.04 |
| `move` | `it.sh move` on Ubuntu 24.04 with its Docker 28, and with `current` on 24.04 and 26.04 |
| `install` | `install-test.sh` on clean Ubuntu 24.04 and 26.04 |
| `release` | Only for a new `VERSION` on `main` or `trial`, after all others: publishes, makes the tag, then installs from it |

Each run's summary page has a table of all checks.

After 0.3.0 is released, add a section that upgrades from it: the same containers must still be running.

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
3. CI tests that commit once. If every job passes, `security` with its break-out tests
   included, `release` publishes it by itself.
   Follow it on the Actions page, or with `gh run list --commit COMMIT`. Until it is out,
   push nothing else to `main`.

`release` runs `packaging/publish.sh`. It makes a draft, adds
`harness-manager_VERSION_all.deb`, `harness-manager.deb` and `SHA256SUMS`, and
publishes the draft last. GitHub makes the tag at that moment, at the tested commit. So
a tag always means that the tests passed, and "latest", which `install.sh` and
`hm update` read, always has its files.

### Trial versions

A trial version comes from the branch `trial`, while `main` and normal updates stay where they are. Run the same
`packaging/release.sh` there. CI publishes it as a pre-release: "latest" does not change, so `hm update` and
`install.sh` do not offer it. People get it with its number, as in `docs/migrating.md`. The next one gets a new number.

- `main` can release lower numbers after it, for example 0.2.6 after the trial 0.3.0, but only with a `publish.sh` that leaves
  trials out when it looks for the newest number. **So bring this `publish.sh` to `main` before the first trial.** The older one
  says that 0.2.6 is older than what is released, and publishes nothing.
- When the trial is good, merge `trial` into `main` and release a new number there. A trial does not turn into a normal release.

### When something fails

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

Harnesses, Git CLIs, Node and Docker are not pinned. `hm tools update` takes the newest, checks that it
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
- **The package needs the tag in `v02` of `build-deb.sh`.** In a shallow clone, run `git fetch --tags` before `build-deb.sh`.
- **`iptables -F`, or `ufw` and `netfilter-persistent` when they load rules,** can remove the lines that lead to `HM-FORWARD`. New
  projects then have no internet. `hm setup --check` sees it, and `systemctl restart hm-docker` repairs it.
- **A server in the tests** that keeps its files in a host folder needs `--userns=host` to find them
  under the same user after the remap. Never use that for a project. Only the container that fills
  `hm-tools` has it too, so that no project owns those files.
- **Read-only mounts** can be made writable by root in a project. Owners and modes protect shared
  files, not `:ro`.
- **Antigravity's installer** takes only `--dir`, and always installs the newest version.
- **`fj`** needs glibc 2.39 or newer and OpenSSL 3, and its version command is `fj version`. `setup.sh`
  leaves it out where glibc is older, such as in Debian 12.
- **Codeberg has outages.** Then `fj` is missing until the next `hm tools update`. The Forgejo test
  image comes from there too.
- **`gt`** needs Gitea 28 or newer.
- **`postinst` cannot install Docker**: apt is locked while it runs.
- **`x | head -1` and `x | grep -q` under `pipefail`** can fail with exit code 141, because the
  reader closes the pipe early. Use `sed -n 1p`, or `grep` with its output thrown away.
- **An `EXIT` trap does not change the exit code** unless it calls `exit`.
- **Do not make a release on the GitHub website, or push a `v*` tag.** Nothing adds the files, so
  `install.sh` and `hm update` would find a "latest" without them. v0.1.0 has no files.
