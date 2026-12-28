# Development

## Local checks

No Docker needed:

```bash
for f in hm init.sh update.sh harness git-login claude-worker install.sh packaging/*.sh; do bash -n "$f"; done
shellcheck -s bash -S error hm init.sh update.sh harness git-login claude-worker install.sh packaging/*.sh
packaging/docs-test.sh
packaging/git-login-test.sh   # needs jq and python3; TOOLS=DIR uses the real fj and gt in DIR
packaging/acpx-test.sh        # needs node 22.13 or newer, npm and python3; ACPX=FILE skips the download
packaging/build-deb.sh
dpkg-deb -c dist/latest/harness-manager.deb
```

`-s bash` is needed because `init.sh` has no `#!` line. Without `-S error`,
shellcheck 0.9 reports known noise: SC1007 (`local x= y=`), SC2034 and SC2154
(variables shared between `hm` and `init.sh`), SC2155, SC1091, SC2015, SC2016 and
SC2086 (`$sudo` in `install.sh`). Look at any other code, or a new place for these.
CI runs the three tests but not `bash -n` and `shellcheck`, so run those yourself.

With Docker, `./hm` runs from the checkout; it finds its files beside itself. On
Ubuntu, the sidecar also needs the AppArmor profile from the `.deb`, or use
`--no-docker`.

To run the CI tests, use a throwaway machine with Docker:

```bash
packaging/build-deb.sh
sudo apt-get install -y ./dist/*.deb
docker run --rm -v "$PWD:/repo:ro" ubuntu:24.04 bash /repo/packaging/install-test.sh
packaging/smoke-test.sh
packaging/init-test.sh
packaging/acpx-image-test.sh
packaging/upgrade-test.sh 0.1.0   # installs that version first; needs the git tags
```

`init-test.sh` starts Gitea and Forgejo on ports 3101 and 3102, and uses projects
named `tty1`, `gh1`, `gitea1`, `gitea2`, `forgejo1`, `forgejo2` and `base-*`. It removes containers but
leaves volumes, `~/ws/demo` and some files in `~/.config/harness-manager`. The GitHub part runs only
if `GITHUB_REPO` and `GITHUB_REPO_TOKEN` are set.

`acpx-image-test.sh` uses a project named `agents` and writes made-up accounts into `hm-accounts`.
It stops if real ones are there.

## CI

`.github/workflows/package.yml`, on Ubuntu 24.04; `package` also runs on 26.04. The token is read-only except in
`release`.

| Job | Runs on | Covers |
|---|---|---|
| `package` | `main`, pull requests, `v*` tags | Tag matches `VERSION`; `.deb` builds and installs; `install.sh` on clean Ubuntu 24.04, Ubuntu 26.04 and Debian 13, including a damaged download, a second run, `hm` without a new login, and `hm update`; docs match the code; `git-login` against a stand-in server; `acpx` with a made-up agent; image build; tool versions; two Claude accounts (`--version` only); ACP `initialize` for all three; nested Docker build, run and bind mount; no memory cap, and a 2g one |
| `init` | same | Refused bad input; `hm init` with questions and with options; `hm enter`; private GitHub clone; private clone and push on Gitea and Forgejo 10, over HTTPS and every kind of SSH address, logged in with `hm` and with `gt` or `fj` only; a second and a refused login; an image without `fj`; logins stay in their project and survive `down`/`up`; the Python, Go, Rust, Java and Ubuntu bases |
| `acpx` | same | The three tools give work to each other in all nine directions, with a made-up model; the right key for each account; reviews and writes with and without `--approve-all`; conversations after a restart and in a new container |
| `upgrade` | same | A running project from 0.1.0 keeps its settings, code, logins and Docker data, and is not restarted by the upgrade; `hm auth` runs in its old container |
| `release` | `v*` tags, after `package` | Creates or fills in the GitHub release, then installs from it |

`release` does not wait for `init`, `acpx` and `upgrade`, so that slow tests do not hold it up.
Check that all three passed on `main` before you tag.

## Release

Versions follow semantic versioning. Breaking means a change to `hm` commands and
options, saved settings, or stored logins that existing users would have to fix.

| Kind | Use for |
|---|---|
| `patch` | Bug fixes only |
| `minor` | New, compatible features. Before 1.0.0, breaking changes too |
| `major` | Breaking changes |

1. List the changes under `## Unreleased` in `CHANGELOG.md`; they become the release
   notes. Commit and push to `main`.
2. Wait for `package`, `init`, `acpx` and `upgrade` to pass.
3. On a clean `main` that matches GitHub, run `packaging/release.sh minor` (or
   `patch`, `major`). `YES=1` skips the question. It updates `VERSION` and
   `CHANGELOG.md`, commits, tags, and pushes both together.
4. Check that the `release` job passed and that the release has
   `harness-manager_VERSION_all.deb`, `harness-manager.deb` and `SHA256SUMS`.

`release.sh current` releases the number already in `VERSION`, but still needs notes
under `## Unreleased`. If a release commit is on `main` without its tag, tag that
commit by hand instead.

**If you cannot push tags:** the push is atomic, so neither the commit nor the tag
arrives. Run `git push origin main`, then ask the maintainer to run this, with the real
version and commit:

```bash
git fetch origin
git tag -a v1.2.3 -m v1.2.3 COMMIT
git push origin v1.2.3
```

## Updating tools

| Tool | Where | Pinned |
|---|---|---|
| Claude Code, its ACP adapter, Qwen Code, `gt`, `fj` | `ARG *_VERSION` in `Dockerfile` | Yes |
| `acpx` | `ARG ACPX_VERSION` in `Dockerfile` | Yes; small versions change its command line, so run both acpx tests |
| Docker CLI | two `COPY --from=docker:29-cli` lines in `Dockerfile` | Major only |
| Docker daemon | `docker:29-dind-rootless` in `compose.docker.yaml` | Major only; match the CLI |
| `gh` | GitHub's apt repo | No |
| Antigravity (`agy`) | Google's install script | No; `hm build` fetches it at most once a day |
| Default base | `Dockerfile`, `compose.yaml`, `default_base` in `hm`, `preset_image` in `init.sh` | Change all four together |
| Other bases | `preset_image` and the menu in `init.sh` | By tag |

`npm view PACKAGE version` shows the latest npm version. Update Claude Code and its
ACP adapter together, then let the ACP test confirm that they work.

Docker caches layers, so `gh` is refreshed only when its layer is rebuilt. Users get
new tools with `hm update`, then running `hm build` and `hm up PROJECT`.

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
  the pipe early. This caused a false CI failure. Use `sed -n 1p`.
- **Releases made on the GitHub website** work: the workflow adds the files to a
  release that already exists. Before v0.2.0 it did not, so v0.1.0 has no files and
  should be ignored; `upgrade-test.sh` builds it from its tag. Bump `VERSION` and `CHANGELOG.md` on `main` first.
- **A `.env` edited by hand** skips the checks in `hm init`. Write ports in full, such
  as `127.0.0.1:3000:3000`. A bare `3000` gets a random host port on every interface.
- **A project name ending in `-docker`** can clash with another project's sidecar:
  `hm-app-docker` is the sidecar of `app`.
