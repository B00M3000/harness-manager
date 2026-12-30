# Cheat sheet

`app` is your project's name. New here? See the [quick start](quickstart.md).

**Press Tab** to complete commands, project names, tools and accounts.

## Every day

| I want to | Command |
|---|---|
| Start an agent | `hm run app claude`, `hm run app qwen`, `hm run app agy` |
| Use another account | `hm run app claude@work` |
| Get new models of your own server in Qwen | Start Qwen, wait a few seconds, then `/model` |
| Continue the last Claude conversation | `hm run app claude --continue` |
| Open a shell in the project | `hm enter app`, or just `hm enter` in its folder |
| Run one command inside | `hm enter app -- npm test` |
| See your projects, and which are running | `hm ls` |
| See the accounts used | `hm accounts app` |

## Agents that work together

Tell an agent "ask qwen to review this", and it does the rest. To do it yourself, open a
shell in the project with `hm enter app`. `NAME` is what you call the conversation.

| I want to | Command |
|---|---|
| Start a conversation | `acpx claude-work sessions ensure --name NAME` |
| Ask, and ask again | `acpx --approve-reads claude-work -s NAME "Review the last commit"` |
| Let it change files | `acpx --approve-all claude-work -s NAME "Fix it"` |
| Give it a long job, and get your prompt back | `acpx --approve-all claude-work -s NAME --no-wait -f job.md` |
| Follow it live, or see how it ended. Ctrl+C ends that, not the job | `acpx claude-work sessions watch -s NAME` |
| See your conversations with a worker | `acpx claude-work sessions list` |
| Read the conversation, each text up to 8000 characters | `acpx claude-work sessions history NAME` |
| Stop the current job. The next one in the queue starts at once | `acpx claude-work -s NAME cancel` |
| Stop all its jobs and end the conversation | `acpx claude-work sessions close NAME` |
| Delete ended ones after 30 days | `acpx claude-work sessions prune --older-than 30 --include-history` |

The worker is `claude`, `qwen` or `agy` for the `default` account, and `claude-work` or
`claude@work` for another one. Always call `acpx` from the same folder.

After `--no-wait`, nothing tells you that a job failed, and `acpx claude-work status` says "running" even then. Look with
`sessions watch`: its last line says `completed`, `failed` with the reason, `cancelled`, or `Session owner ended` if the
worker was stopped halfway, for example by a restart.

With `--approve-reads`, Antigravity may not run any command, not even `git show`. Give it the text:
`git show | acpx --approve-reads agy -s NAME -f -`.

To reach a Claude Code session that is already open in the project, under any account, tell yours
"tell the session api that ...". Name a session with `/rename api`. To see who is there: `hm-msg ls` in the
project. If only one of the two skips permission questions, the one that gets the message asks you first.

"acpx: command not found" means that a project from before 0.2.5 did not get it yet, for example because there was
no network. Run `hm update` again; it restarts nothing. The same goes for "hm-msg: command not found".

"Authentication required" means that nobody has logged in to that account yet: run
`hm run app claude@work` once and log in. Ignore the hint about `auth`.

## Long work

| I want to | How |
|---|---|
| Keep Claude's conversations for a year | `"cleanupPeriodDays": 365` in `/home/dev/.accounts/claude/NAME/settings.json`, for each account |
| Give a running project more memory, without a restart | `docker update --memory 12g --memory-swap 12g hm-app`; for its private Docker the same with `hm-app-docker` |
| Update Ubuntu, but Docker later | `sudo apt-mark hold docker-ce docker-ce-cli containerd.io` before `sudo apt upgrade` |
| Update Fedora, but Docker later | `sudo dnf upgrade --exclude='docker*,moby*,containerd*'` |
| Go on after a restart | `hm run app claude --continue`. If a workflow was running, say "relaunch the workflow" |
| Go on with a conversation under another account | `hm run app claude@personal --resume FILE --fork-session` |

- **Claude Code deletes conversations that nobody used for 30 days**, in all projects of that account, some minutes after you
  start it. It does not say so. If the settings file does not exist yet, make it with `{"cleanupPeriodDays": 365}` in it.
- **More memory:** write the same into `app.env` too (`HM_MEM=12g`, and `DOCKER_MEM=12g` for the private Docker). It counts from the
  next restart. Until then `hm up app` asks if it may restart the project, and you can say no.
- **An update of Docker can restart every project, and that ends the agents.** On Ubuntu, `docker-ce` is what `hm setup` installs. With
  Ubuntu's own Docker the names are `docker.io containerd`. When your agents are done: `sudo apt-mark unhold` with the same names, then
  update. On Fedora, update without the option.
- **Before a restart,** let workers finish: jobs that wait in a queue are lost. In a new conversation instead of the same one,
  a workflow starts from the beginning.
- **Another account,** for example at a limit: FILE is the first line of
  `hm enter app -- sh -c 'ls -t /home/dev/.accounts/claude/work/projects/$(pwd | tr -c "A-Za-z0-9\n" -)/*.jsonl'`.
  The old account keeps its conversation as it was.

## Projects

| I want to | Command |
|---|---|
| Set one up | `hm init` |
| Set one up without questions | `hm init ~/ws/app --yes --repo URL --image python` |
| See its settings | `hm config app` |
| Change its settings | Edit `~/.config/harness-manager/app.env`, then `hm build app` and `hm up app` |
| Start it, or apply new settings | `hm up app` |
| Remove its containers | `hm down app`. Code, logins and images stay |

`hm down` removes the project's containers, and that ends agents that are running in it. `hm up` has to restart a running
project if its settings have changed, if `hm` or Docker is newer and starts it in another way, or if its image was built
again, by `hm build` or by `hm init` of another project. **It asks first.** If you say no, everything goes on as it is.
In a script, without a terminal, it does not ask, but says that it restarts the project.

A project can have 16384 processes and threads. If programs fail with "Resource temporarily
unavailable" in a project from before 0.2.6, its limit is still 2048. `hm update` raises it, and so does `hm enter app`
after an update, both without a restart.

A project cannot be your home folder or `/`. If you have one there from before 0.2.6, `hm up` says
how to move it.

## Git logins

| Server | Command |
|---|---|
| GitHub | `hm auth app github` |
| Gitea | `hm auth app gitea https://git.example.com` |
| Forgejo | `hm auth app forgejo https://git.example.com` |

GitHub signs you in through your browser; the others ask for a token. Never put a token
on the command line. Scripts pass it in `HM_GIT_TOKEN`. Run the same command again to
replace a login. When a token has expired or was removed, Git says "The login for ... does not work any more" and which command to run.

Logging in inside the project with `gh auth login`, `gt auth login` or
`fj --host URL auth add-token` works as well. After any of these, `git` can clone, fetch and
push, with `https://` and with SSH addresses.

## Services and ports

| From | How to reach it |
|---|---|
| Inside, a server an agent started | `localhost:3000` |
| Inside, a container an agent started | `docker:5432`, not `localhost` |
| The machine | Add `HM_PORTS=127.0.0.1:3000:3000` to the settings, then `hm up app`. That restarts the project, and it asks first |
| Your laptop | The same, then `ssh -L 3000:localhost:3000 your-server` |

## Upgrades

| I want to | Command |
|---|---|
| See if there is a new version | `hm update --check` |
| Upgrade `hm`, and get what is new in it into running projects | `hm update`. It restarts nothing |
| Read how upgrades work | `hm update --help` |
| Get newer coding tools or a newer base image | `hm build` once, then `hm up app`. It asks first, because that ends agents running in it |
| See the version | `hm version` |

## Setup and editors

| I want to | Command |
|---|---|
| Install `hm` on Ubuntu (24.04, 26.04) or Fedora (44, 45) | The [install command](quickstart.md); no other system is supported |
| Install or repair Docker access | `hm setup` |
| Connect an editor over ACP | `hm acp app claude`; see [zed-settings.json](../zed-settings.json) |
| Stop adding models to a Qwen account | `hm enter app -- touch /home/dev/.accounts/qwen/default/.hm-keep-models` |
| See why Qwen has no new models | `hm enter app -- /opt/hm/libexec/qwen-models --now`; for another account put `env QWEN_HOME=/home/dev/.accounts/qwen/work` after `--` |

## Where things are

| What | Where |
|---|---|
| Your code | The project folder on the machine, `~/ws/NAME` by default |
| Settings | `~/.config/harness-manager/app.env` |
| Tool logins, all projects | Docker volume `hm-accounts` |
| Git logins, and conversations with workers, one project | Docker volume `hm-app_git-auth` |
| The project's own Docker images and data | Docker volume `hm-app_docker-data` |
