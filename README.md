# agent-vm

One container per project with Claude Code, Qwen Code and Antigravity CLI
installed. Run the same tool twice on different accounts, build Docker images
inside, and connect editors over ACP.

## Setup

Needs Docker with Compose on Linux. Run as a normal user who can use Docker.

```bash
sudo ln -sf "$PWD/agent" /usr/local/bin/agent
agent build
agent up ~/code/myproject
```

## Use

```bash
agent run myproject claude@personal
agent run myproject claude@work
agent run myproject qwen
agent run myproject agy
agent accounts myproject     # accounts used so far
agent shell myproject        # plain shell
agent down myproject         # remove containers; code, logins and images stay
```

The name after `@` is up to you. Each account keeps its own login, settings and
history, and asks you to log in the first time.

Give agents that work at the same time separate git worktrees, or they will
overwrite each other's edits.

## Docker inside

`agent up` also starts a private rootless Docker daemon for the project. The
VM's own Docker socket is never mounted. Ports published by an agent are
reachable from the project container at `docker:PORT`. Skip the daemon with
`agent up DIR --no-docker`.

## Editors

`zed-settings.json` has example ACP entries for Zed. Replace `myproject`.

## Settings

| Variable | Default | Effect |
|---|---|---|
| `AGENT_MEM` | `8g` | Memory cap for the agent container |
| `DOCKER_MEM` | `8g` | Memory cap for the Docker daemon and its containers |

## Limits

- All projects share the `agent-accounts` volume, so code in one container can
  read every saved login. Do not use this for code you do not trust.
- The Docker sidecar needs `privileged: true`, although its daemon is not root.
- The sidecar runs as UID 1000. With another UID, inner containers may not be
  able to write to the project folder.
- Ubuntu 24.04+ may need `kernel.apparmor_restrict_unprivileged_userns=0`.

## Update

Change the versions in `Dockerfile`, run `agent build`, then `agent up` again.
Antigravity has no pinned version; each day's first build takes the latest.
