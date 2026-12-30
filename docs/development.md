# Development

## Local checks

No Docker needed:

```bash
for f in hm harness git-login claude-worker bring *.sh *.bash packaging/*.{sh,bash}; do bash -n "$f"; done
shellcheck -s bash -S error hm harness git-login claude-worker bring *.sh *.bash packaging/*.{sh,bash}
python3 -c 'import ast,sys; [ast.parse(open(f).read(), f) for f in sys.argv[1:]]' acpx qwen-models hm-msg packaging/*.py
packaging/docs-test.sh
packaging/release-test.sh   # needs only git
packaging/qwen-models-test.py   # QWEN=FILE also tests with the real Qwen Code, FILE is its cli-entry.js
packaging/git-login-test.sh   # needs jq and python3; TOOLS=DIR uses the real fj and gt in DIR
packaging/acpx-test.sh        # needs node 22.13 or newer, npm and python3; ACPX=FILE skips the download
packaging/hm-msg-test.py
packaging/build-deb.sh   # needs dpkg-deb and rpmbuild: the package rpm on Ubuntu, rpm-build and dpkg on Fedora
dpkg-deb -c dist/latest/harness-manager.deb
rpm -qlp dist/latest/harness-manager.rpm
```

`-s bash` is needed because `init.sh` has no `#!` line. Without `-S error`,
shellcheck 0.9 reports known noise: SC1007 (`local x= y=`), SC2034 and SC2154
(variables shared between `hm` and `init.sh`), SC2155, SC1091, SC2015, SC2016 and
SC2086 (`$sudo` in `install.sh`). Look at any other code, or a new place for these.
CI runs `docs-test.sh`, `release-test.sh`, `git-login-test.sh`, `acpx-test.sh` and
`qwen-models-test.py`, but not the first three commands, so run those yourself.

With Docker, `./hm` runs from the checkout; it finds its files beside itself. On
Ubuntu, the sidecar also needs the AppArmor profile from the `.deb`, or use
`--no-docker`.

To run the CI tests, use a throwaway machine with Docker:

```bash
packaging/build-deb.sh
sudo apt-get install -y ./dist/*.deb
packaging/install-test.sh ubuntu:24.04   # or fedora:45; in a container, with made-up releases
packaging/smoke-test.sh
packaging/init-test.sh
packaging/acpx-image-test.sh   # and hm-msg-image-test.sh, which also runs alone after "hm build"
packaging/upgrade-test.sh 0.2.4   # installs that version first; needs the git tags. Runs additions-test.sh too
```

For Fedora, `packaging/fedora-vm.sh` starts an official Cloud image in a virtual machine, with its own
kernel and SELinux enforcing, installs the `.rpm` with `install.sh`, and runs `packaging/fedora-test.sh`
in it. It needs KVM. A container would not do: it uses the kernel and SELinux of its host.

```bash
packaging/fedora-vm.sh 45-1.4 moby install build project enter tools acp agents inner port git_login downup update moved reboot kept
packaging/fedora-vm.sh 45-1.4 ce-selinux install init   # or smoke
```

The numbers such as `45-1.4` are a release and its compose, from the file names in
`fedora/linux/releases/45/Cloud/x86_64/images` on dl.fedoraproject.org. Fedora supports a
release for about 13 months and later moves it to an archive, so the job then fails to
download it, and no release is published until that is changed. Change the numbers in `package.yml` for each new release, and the supported
ones in the README, quick start, cheat sheet and `AGENTS.md`.

`init-test.sh` starts Gitea and Forgejo on ports 3101 and 3102, and uses projects
named `tty1`, `gh1`, `gitea1`, `gitea2`, `forgejo1`, `forgejo2` and `base-*`. It removes containers but
leaves volumes, `~/ws/demo` and some files in `~/.config/harness-manager`. The GitHub part runs only
if `GITHUB_REPO` and `GITHUB_REPO_TOKEN` are set.

`acpx-image-test.sh` uses a project named `agents` and writes made-up accounts into `hm-accounts`.
It stops if real ones are there. `hm-msg-image-test.sh` uses `msg-one` and `msg-two`.

## CI

`.github/workflows/package.yml`, on Ubuntu 24.04; `package` and one `upgrade` also run on 26.04. The token is read-only except in
`release`. `build` makes one `.deb` and one `.rpm`; the other jobs install those files, and `release`
publishes them.

`next.yml` and `break-out.yml` belong to hm 0.3 and run only on its branches. They are on `main` because GitHub
refuses to publish a commit whose workflow files are not those of `main`. A change to one of them, or to `package.yml`,
goes to both sides.

| Job | Runs on | Covers |
|---|---|---|
| `build` | `main`, pull requests | Docs match the code; `release.sh` and `publish.sh`; `git-login` and `qwen-models` against stand-in servers; `VERSION` has notes in `CHANGELOG.md`; whether `VERSION` is new; both packages build |
| `package` | same, after `build` | The `.deb` installs; image build; tool versions; two Claude accounts (`--version` only); ACP `initialize` for all three; new models reach a running Qwen and an ACP session; nested Docker build, run and bind mount; no memory cap, and a 2g one; a new image has all that is in the list `additions` |
| `install` | same | In clean containers of Ubuntu 24.04 and 26.04, Debian 13, Fedora 44 and 45: `install.sh`, with a damaged download, a missing checksum, a package that cannot be installed, and a second run; Tab completion is found; `hm` without a new login; `hm update`, with the same failures and a new version that refuses; back to an older version; and from the published 0.2.2 to 0.2.5 (`.deb` only) |
| `fedora` | same | The `.rpm` in a virtual machine with SELinux enforcing: Fedora 44 with its own `moby-engine`, Fedora 45 with Docker from get.docker.com. Image build, `hm init` with options, `hm enter`, tools, ACP, the three tools giving work to each other as in `acpx`, new models for Qwen, Docker inside, ports and the firewall, `hm down` and `hm up`, `hm update` and back next to a running project, and one that 0.2.2 made gets what is new without a restart; a reboot |
| `init` | same | Refused bad input; `hm init` with questions and with options; `hm enter`; private GitHub clone; private clone and push on Gitea and Forgejo 10, over HTTPS and every kind of SSH address, logged in with `hm` and with `gt` or `fj` only; a second, a refused and a removed login; an image without `fj`; logins stay in their project and survive `down`/`up`; the Python, Go, Rust, Java and Ubuntu bases |
| `acpx` | same | The `acpx` command with a made-up agent. In the image, the three tools give work to each other in all nine directions, with a made-up model; the right key for each account; reviews and writes with and without `--approve-all`; conversations after a restart and in a new container; a Qwen worker gets new models with its own key. Messages between Claude Code sessions of two accounts and two projects. A problem with Antigravity is only a warning |
| `upgrade` | same | A running project from 0.1.0, 0.2.2, 0.2.4, 0.2.5 and 0.2.6 keeps its settings, code, logins and Docker data, and is not restarted by the upgrade; `hm auth` runs in its old container; what is new is in the running projects without a restart, next to an agent, an open terminal and a real Claude Code session that is at work, and works there (the nine directions of `acpx`, new models for Qwen, and a new session of another account sends that Claude Code session a message, which it answers); a stopped project gets it at its start, and a new container from the old image too; from 0.2.2 on, the same without network, with a damaged download, a broken addition, several `hm` commands at once, Ctrl-C at 13 moments, a killed `hm`, almost no memory left, an SSH key of the project, and (0.2.2 only) the Python and Ubuntu bases; `hm up` without `hm build` raises the process limit and touches no container or open session, also for a project without settings; after `hm init` of another project, with other settings, or for a private Docker with other settings, it asks first, and a no keeps the running agent; memory raised with `docker update`; `acpx` and `qwen-models` are there after `hm build` and `hm up`. From 0.2.2 on, the upgrade is `hm update` |
| `release` | `main`, if `VERSION` is new and every job above passed | If the commit is still the newest on `main`: publishes the release, then installs from it |

Forks and other branches never publish.

`v*` tags start nothing on commits that have this workflow. GitHub reads the workflow from
the tagged commit, so on an older commit, or a branch that was not updated since, a tag
still starts the old `release` job. That one waits for `package` only and publishes before
the files are there. To close this for a branch, merge `main` into it.

## Release

Versions follow semantic versioning. Breaking means a change to `hm` commands and
options, saved settings, or stored logins that existing users would have to fix.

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
`harness-manager_VERSION_all.deb`, `harness-manager-VERSION-1.noarch.rpm`,
`harness-manager.deb`, `harness-manager.rpm` and `SHA256SUMS`, and publishes the draft last.
GitHub makes the tag at that moment, at the tested commit. So
a tag always means that the tests passed, and "latest", which `install.sh` and
`hm update` read, always has its files.

To check all of a release's files at once: `sed 's/^# //' SHA256SUMS | sha256sum --check`.
Only `harness-manager.deb` has a plain line, because `hm update` in 0.2.2 to 0.2.5 accepts no other.

**Pre-releases** do not get in the way of `main`. The first trials of 0.3.0 will be GitHub
pre-releases, made from another branch. `publish.sh` leaves them out when it looks for the newest
number, so 0.2.7 can come after the trial 0.3.0, and GitHub never makes one "latest". Only the
number itself is taken: with a trial 0.3.0, `release.sh minor` on 0.2.x says that v0.3.0 is
released already.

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

| Tool | Where | Pinned |
|---|---|---|
| Claude Code, its ACP adapter, Qwen Code, `gt`, `fj` | `ARG *_VERSION` in `Dockerfile` | Yes |
| `acpx` | `ARG ACPX_VERSION` in `Dockerfile`, then `packaging/acpx-packages.sh` | Yes; small versions change its command line, so run both acpx tests |
| Docker CLI | two `COPY --from=docker:29-cli` lines in `Dockerfile` | Major only |
| Docker daemon | `docker:29-dind-rootless` in `compose.docker.yaml` | Major only; match the CLI |
| `gh` | GitHub's apt repo | No |
| Antigravity (`agy`) | Google's install script | No; `hm build` fetches it at most once a day |
| Default base | `Dockerfile`, `compose.yaml`, `default_base` in `hm`, `preset_image` in `init.sh` | Change all four together |
| Other bases | `preset_image` and the menu in `init.sh` | By tag |

`npm view PACKAGE version` shows the latest npm version. Update Claude Code and its
ACP adapter together, then let the ACP test confirm that they work. If `hm-msg-image-test.sh` fails
then, Claude Code changed something that `hm-msg` relies on: see [design](design.md#messages-between-claude-code-sessions).

Docker caches layers, so `gh` is refreshed only when its layer is rebuilt. Users get
new tools with `hm update`, then running `hm build` and `hm up PROJECT`. What is in the list `additions` reaches
running projects with `hm update` alone.

## A new feature for running projects

1. Add its files to the `Dockerfile`, for new images, and to `packaging/build-deb.sh`.
2. Add a few lines to `additions`: a title, the files, a skill if it has one, and at least one check that starts it. The file says
   how. `bring` and `additions.sh` stay as they are, unless it needs a new kind of line.
3. Add what it does to `brought` in `packaging/upgrade-test.sh`. `smoke-test.sh` finds out by itself
   if the image and the list differ.

If one does not arrive, look at `~/.cache/harness-manager/PROJECT.log` on the machine and `/opt/hm/additions` in the project.

## Gotchas

- **Antigravity's installer** takes only `--dir`. Third-party guides list other
  flags that do not exist.
- **`tea` was retired** in favour of `gt`, which needs Gitea 28 or newer.
- **`fj`** needs glibc 2.38 or newer, and its version command is `fj version`, not
  `fj --version`.
- **Testing `gh` on your own machine:** `gh` finds your real login through
  `XDG_CONFIG_HOME` and the desktop keyring even if you change `HOME`, and its credential
  helper prints that token. Unset the first and `DBUS_SESSION_BUS_ADDRESS`.
- **Codeberg has outages** (504 errors). Builds continue without `fj`, so a missing
  `fj` may just mean the build ran during one. A cached layer keeps it missing:
  run `docker builder prune -a`, then `hm build`. The Forgejo test image also comes from there.
- **Ubuntu 24.04** blocks rootless Docker without the AppArmor profile.
- **`postinst` cannot install Docker**: apt is locked while it runs.
- **`x | head -1` under `pipefail`** can fail with exit code 141, because `head` closes
  the pipe early. This caused a false CI failure. Use `sed -n 1p`. `x | grep -q` does the
  same. Use `grep -q TEXT <<<"$(x)"`.
- **Do not make a release on the GitHub website, or push a `v*` tag.** Nothing adds the
  files, so "latest" would point to a release that `install.sh` and `hm update` cannot
  download. A tag without a release makes `release` stop, unless it is at the commit
  that was tested. To repair either, delete the release and the tag, then run all jobs
  of the newest CI run on `main` again. v0.1.0 was made this way and has no files; ignore it. `upgrade-test.sh`
  builds it from its tag.
- **Release tags are made by GitHub**, so they are not in your clone until you run
  `git fetch --tags`. `release.sh` does that itself.
- **A `.env` edited by hand** skips the checks in `hm init`. Write ports in full, such
  as `127.0.0.1:3000:3000`. A bare `3000` gets a random host port on every interface.
- **A project name ending in `-docker`** can clash with another project's sidecar:
  `hm-app-docker` is the sidecar of `app`.
