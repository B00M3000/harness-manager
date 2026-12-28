# Status and roadmap

Written on 2026-12-28, last changed for 0.2.3. Check the releases page and the
latest CI run for the current state. Ignore v0.1.0: it has no files.

## Verified by CI

On Ubuntu 24.04, across the runs before 0.2.0:

- Image build and tool versions
- Two Claude accounts side by side (`--version` only, no login)
- ACP `initialize` reply from Claude, Qwen and Antigravity
- Docker build, run and bind mount inside a project
- `install.sh` on clean Ubuntu 24.04 and Debian 13
- `hm init`, with questions and with options
- Private clones from GitHub, Gitea and Forgejo 10; pushes to Gitea and Forgejo
- `hm enter`
- Node, Python, Go, Rust and Java bases

The plain `ubuntu` base is in the test, but the last completed run stopped before it.
Check that a later `init` run passed.

Added in 0.2.1, on Ubuntu 26.04:

- `install.sh` in a clean container, with `sudo-rs` as `sudo`, and `hm` from a
  session without the `docker` group
- The `package` job on a 26.04 runner: image build, accounts, ACP, and Docker inside a
  project. Nobody checked that this runner restricts user namespaces, which is when the
  AppArmor profile is used. `hm init` and Git logins are tested on 24.04 only

Added in 0.2.2:

- `hm update` in clean containers, against a made-up newer release: damaged, missing
  and mismatched downloads, no terminal, and a new version that refuses
- A running 0.1.0 project upgraded to the current build

Added in 0.2.3:

- Clone, fetch and push on Gitea and Forgejo over `https://`, `git@HOST:`, `ssh://git@HOST/` and
  `ssh://git@HOST:2222/` addresses, logged in with `hm` and with only `gt` or `fj`
- With a stand-in server: an `fj` login for https is never sent over http, a server cannot
  claim another's SSH addresses, and removed address settings stay removed

Changed after 0.2.3: a release is published by the CI run that tested it, and gets its
tag last. `packaging/release-test.sh` covers `release.sh` and `publish.sh` with a
stand-in for `gh`: failures half way, a second run, left-over drafts, two commits with one
number, and taking a number back.

Added after 0.2.4, on Fedora 44 and 45 in a virtual machine with SELinux enforcing and firewalld on:

- In the regular CI, on 44 with Fedora's `moby-engine` and on 45 with Docker from get.docker.com:
  installing the `.rpm` with `install.sh`; Tab completion; `hm setup`; image build; tool versions;
  ACP `initialize`; Docker inside a project; `hm enter`; ports; `hm down` and `hm up`; `hm update`
  and going back next to a running project; a reboot
- By hand: the two the other way around, get.docker.com's Docker with its SELinux support on, a login
  to Gitea, `init-test.sh` and `smoke-test.sh`
- SELinux denied nothing, except reading a file that was moved into the project, which is
  described in the README

Added after 0.2.4, in clean containers of Ubuntu 24.04 and 26.04, Debian 13, Fedora 44 and 45: a missing
checksum, a package that cannot be installed, going back to an older version, and (not on
Fedora) an update from the published 0.2.2.

## Not verified

- The first release published this way on GitHub itself. Remove this line once a
  `release` job has passed for a new number
- Real harness logins and prompts. CI has no accounts
- `gh` login in the browser, and pushes to GitHub
- Git with a browser login of `fj` or `gt` (OAuth). `fj auth login` needs a browser that
  can reach port 26218 inside the container, so use `fj --host URL auth add-token`
- Zed, or any other real editor
- Systems other than Ubuntu (24.04, 26.04) and Fedora (44, 45). They are not supported.
  Debian 13 is tested for `install.sh` and `hm update` only, and not promised
- A published release with an `.rpm`. CI tests the same files and scripts before they are published
- Fedora Workstation and Server: the tests use the Cloud image. Atomic is not supported
- arm64
- The sidecar writing to the project with a UID other than the CI runner's

First manual test: log in to two accounts of one tool, send a prompt in each, run
`hm down` and `hm up`, and check that both are still logged in. Then try Zed.

## Known bugs

None open. After upgrading to a version that sets `GH_PATH`, projects that already
had a GitHub login need `hm auth PROJECT github` once.

Limits of Git logins made with `fj` itself; `hm auth` has neither: `git` cannot use them for
a server under a path, such as `https://example.com/git`, or for an `http://` server if the
login was made before 0.2.3. With any login, an SSH address with a port works only if the
login could see a repository when it was made, and only if its host is the website's host or
below it.

## Known security limits

Do not use this for code you do not trust.

- **Shared harness logins.** Every project can read all of `hm-accounts`.
- **Git on the host can run agent code.** Agents can edit `.git/hooks` and
  `.git/config`. Use git inside `hm enter` for projects where agents work unattended.
- **Tokens are plain text** in Docker volumes.
- **The sidecar is privileged**, although its daemon is not root. A kernel or
  container escape is easier from there.
- **No outbound firewall.** An agent can send anything it can read to any server.
- **The `docker` group equals root** on the host, and `hm setup` adds the user to it.
- **`agy` and `gh` are not pinned**, so a build trusts whatever is current.

## Roadmap, in order

Fix the known bugs first; they are small.

### 1. Protect `.git/hooks`

Goal: git on the host does not run hooks written by an agent.

- Mount `PROJECT_DIR/.git/hooks` read-only over the project mount in `hm-PROJECT`
  **and** the sidecar. Otherwise an agent can write through a nested
  `docker run -v`. Generate the Compose file in `start_project`, as for ports.
- `hm init` clones after the container starts, so the folder does not exist yet.
  Recreate the container after the clone.
- Handle folders without `.git`, and worktrees and submodules, where `.git` is a file.
- This is only partial: `.git/config` can set `core.hooksPath`, `core.fsmonitor` and
  other commands. Mounting it read-only breaks branch tracking for worktrees and
  `git config`. Consider a warning in `hm` when such keys appear, and document the rest.
- Tools that install hooks, such as husky, will fail or need an opt-out setting.
- Test: writing a hook fails from the container and from a nested one; commit, push
  and `git worktree add` still work.

### 2. Harness logins per project

Goal: a project can keep its logins to itself.

- Add a setting such as `HM_ACCOUNTS=shared|project`, default `shared`, so existing
  logins keep working.
- `compose.yaml` fixes the volume name to `hm-accounts`; make it a variable. Create the
  chosen volume in `start_project`, where `hm-accounts` is created now.
- Test: a login file in one project is absent from another.

### 3. Worktrees in one command

Goal: agents working at the same time do not overwrite each other.

- For example, `hm run PROJECT claude@work --worktree NAME`. `hm run` passes extra
  arguments to the harness now, so choose syntax that cannot clash.
- Keep worktrees inside the project folder, such as `.worktrees/NAME`, so they are
  mounted and Git's absolute paths work on both sides. Exclude them with
  `.git/info/exclude`.
- Start the harness there with `docker exec -w`. Include `hm acp`, a list and a safe
  remove that refuses to drop uncommitted work.

### 4. Outbound allowlist

Goal: an agent reaches only the servers the project needs.

- Put the project container on an internal network with a filtering proxy as the only
  way out. The container has no capabilities, so agents cannot change this from inside.
- Cover the sidecar too, or a nested container bypasses it.
- Needs a default list: model APIs and login pages, the project's Git server, package
  registries. Make it a setting, off at first.
- First check that each harness respects `HTTPS_PROXY`.

### 5. Shared MCP servers and AGENTS.md

Goal: configure MCP servers and personal instructions once for every tool and account.

- Keep one source in `~/.config/harness-manager/`, mounted read-only. `harness` applies
  it to the account folder before it starts the tool.
- Each tool has its own format and file name; check current documentation. Merge with
  existing settings, never overwrite them.
- MCP entries often hold secrets. Decide where those live first.

### 6. Setup command after cloning

Goal: `hm init` can run something like `npm ci` once the clone is done.

- Add `--setup "COMMAND"` and a question. Run it in the container after `git clone` at
  the end of `hm_init`. If it fails, keep the project and say how to retry.
- Take the command from the user only. Do not run one found in the repository without
  asking.

### 7. `hm rm PROJECT`

Goal: remove everything except the code. `hm down` leaves volumes and settings.

- Remove the containers, the volumes `hm-PROJECT_git-auth`, `hm-PROJECT_docker-certs`
  and `hm-PROJECT_docker-data`, and `PROJECT.env` and `PROJECT.ports.yaml`.
- Never remove the project folder or the shared `hm-accounts`.
- List what will go and ask first, with `--yes` to skip. Offer to remove the image only
  if no other project uses it.

### Deferred: automatic updates

The maintainer considered this and put it off. If it is picked up later, use a signed
apt repository with unattended-upgrades. Never restart containers automatically: that
cuts off running agents. `hm update`
(since 0.2.2) is started by hand.
