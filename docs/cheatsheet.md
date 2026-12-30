# Cheat sheet

`app` is your project's name. Inside the project's folder you can leave it out. New here? See the
[quick start](quickstart.md).

## Every day

| I want to | Command |
|---|---|
| Open the project's windows, which survive a lost connection | `hm window app` |
| Start a tool in a new window | `hm window app claude@work` |
| Start a tool in this terminal | `hm run app claude`, or `qwen`, or `agy` |
| Use another account | `hm run app claude@work` |
| Make a new account | `hm run --new app claude@work` |
| Get new models of your own server in Qwen | Start Qwen, wait a few seconds, then `/model` |
| Continue the last Claude conversation | `hm run app claude -c` |
| Open a shell in the project | `hm enter app` |
| Run one command inside | `hm run app -- npm test` |
| See all projects: what runs, since when, and whether its Docker is ready | `hm ls`, or `hm ls --isolated` |
| See one in full: ports, memory, accounts, version, what runs | `hm ls app` |
| Not type names | Press Tab. It knows projects, tools, accounts and options |

**Over SSH, start tools with `hm window`.** If the connection breaks during `hm run` or `hm enter`, the tool goes on in the project,
but you cannot get back to it. In `hm window` you can.

## In hm window

Press `Ctrl-\`, let go, then:

| Key | Does |
|---|---|
| `c` | New window |
| <code>&#124;</code> or `-` | Split side by side, or one above the other |
| `m` | The chooser, on top of what you see |
| `d` | Leave; everything keeps running |
| `x` | Disconnect your other devices |
| `t` | Another skin: One Dark, Harbor, Arcade, Paper (light), Native (your terminal's colours) |
| `i` | Icons on or off |
| `z` | Zoom a part, and back |
| `Space`, `?` | The menu; all keys |

| With the mouse | Does |
|---|---|
| Click | Goes to that part, or to that window in the list at the bottom |
| Click on `menu`, or on the project's name | The menu |
| Right-click on a window in the list, or in a part | A menu for it |
| Wheel | Scrolls back |
| Drag over text | Copies it to your clipboard |
| Drag a border | Changes the size |
| `Shift` and drag (`Option` in iTerm2) | Your terminal's own selection |

- **Boxes or question marks at the bottom?** The icons need a [Nerd Font](https://www.nerdfonts.com) in
  the terminal you sit at. `Ctrl-\`, then `i` turns them off. Wrong colours? Take the skin Native.
- **CPU and memory** are those of the project. `of 8G` is its cap, `of host` means it has none.
- **The other accounts in the usage line:** `12%+ 3h00m ago` was used again since, for example by a worker,
  which reports no numbers. `used 5m ago` has no limits to show. `~$1.23` is the cost of the conversation
  you look at.
- **A tool was killed or failed?** The chooser ignores what you type until you stop for a second.
- **Copying does not arrive while you use your own tmux outside?** Put
  `set -s set-clipboard on` in the `~/.tmux.conf` of that machine. `hm` never edits it.
- **After an update of `hm`,** the windows of `app` look as before: a project keeps the look of the `hm` that made it.
- **Two devices:** windows are as small as the smaller screen. A device without a key press for
  five minutes stops counting while you use the other one, until its next key press.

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

"Authentication required" means that nobody has logged in to that account yet: run
`hm run app claude@work` once and log in. Ignore the hint about `auth`.

## Long work

| I want to | How |
|---|---|
| Keep Claude's conversations for a year | `"cleanupPeriodDays": 365` in `~/.local/share/harness-manager/accounts/claude/NAME/settings.json`, for each account |
| Give a running project more memory, without a restart | `hm set app memory=12g` |
| The same for a project of 0.2 | `docker update --memory 12g --memory-swap 12g hm-app`; for its private Docker the same with `hm-app-docker` |
| Stop a project, and go on later | `hm stop app`. Then `hm window app`, and Enter on each conversation. If a workflow was running, say "relaunch the workflow" |
| Update Ubuntu, but Docker later | `sudo apt-mark hold docker-ce docker-ce-cli containerd.io` before `sudo apt upgrade` |
| Update Fedora, but Docker later | `sudo dnf upgrade --exclude='docker*,moby*,containerd*'` |
| Go on with a conversation under another account | `hm run app claude@personal --resume FILE --fork-session` |

- **Claude Code deletes conversations that nobody used for 30 days**, in all projects of that account, some minutes after you
  start it. It does not say so. If the settings file does not exist yet, make it with `{"cleanupPeriodDays": 365}` in it. In a project of 0.2
  or an isolated one, the file is `/home/dev/.accounts/claude/NAME/settings.json`, inside the project.
- **More memory for a project of 0.2:** write the same into its `app.env` too (`HM_MEM=12g`, and `DOCKER_MEM=12g` for the private Docker).
  It counts from the next restart. Until then [`up`](#projects-from-hm-02) asks if it may restart the project, and you can say no.
- **An update of Docker ends all agents in projects of 0.2.** Those in new projects go on, and only their open ports are closed for some
  seconds. Docker promises that for small updates, such as from 29.1.2 to 29.1.3. Before a larger one, let your agents finish. With
  Ubuntu's own Docker, the names to hold are `docker.io containerd`. When your agents are done: `sudo apt-mark unhold` with
  the same names, then update. On Fedora, update without the option.
- **Before you stop a project,** let workers finish: jobs that wait in a queue are lost. In a new conversation instead of the same one,
  a workflow starts from the beginning.
- **Another account,** for example at a limit: FILE is the first line of
  `hm run app -- sh -c 'ls -t /home/dev/.accounts/claude/work/projects/$(pwd | tr -c "A-Za-z0-9\n" -)/*.jsonl'`.
  The old account keeps its conversation as it was.

## Projects

| I want to | Command |
|---|---|
| Set one up | `hm init` |
| Set one up without questions | `hm init ~/ws/app --yes --repo URL --image python` |
| Set one up for code I do not trust | `hm init --isolated --repo URL` |
| Start it | Use it: `hm window`, `hm run` and `hm enter` start it |
| Stop it | `hm stop app` |
| See what can be changed | `hm set app` |
| Limit its memory, or not | `hm set app memory=8g`, `hm set app memory=none` |
| Remove it | `hm rm app`. Its databases and Git logins are deleted. Your project folder stays; the code of an isolated project does not |
| Free disk space, and lose nothing | `hm run app -- docker builder prune` |
| Go on after I moved its folder, also to another disk | `hm enter app` says how. It keeps everything, so do not use `hm rm` for this |
| Get it back when `hm` does not know it any more | `hm enter app` says how, if Docker still has it |

`hm stop` and `hm rm` ask first. In scripts, add `--yes`, and read `hm ls --json`.

## Git

| I want to | Command |
|---|---|
| Set up login, name and repository | `hm git app` |
| Only log in | `hm git app github`, `hm git app gitea URL`, `hm git app forgejo URL` |
| Keep that login for other projects | Add `--save work` |
| Use it in another project | `hm git other --use work` |
| Only set the repository | `hm git app --repo URL` |
| Only set the commit name | `hm git app --git-name NAME --git-email EMAIL` |

GitHub signs you in through your browser; the others ask for a token. Never put a token on the
command line. Scripts pass it in `HM_GIT_TOKEN`. Run the same command again to replace a login.
When a token has expired or was removed, Git says "The login for ... does not work any more" and which command to run.

Logging in inside the project with `gh auth login`, `gt auth login` or
`fj --host URL auth add-token` works as well. After any of these, `git` can clone, fetch and push,
with `https://` and with SSH addresses.

## Services and ports

| From | How to reach it |
|---|---|
| Inside, a server or container that an agent started | `localhost:3000` |
| This machine | `hm set app port+=3000` |
| This machine, on another port because 3000 is taken here | `hm set app port-=3000 port+=3001:3000` |
| Your network | `hm set app port+=0.0.0.0:3000:3000` |
| Your network, when this machine has a firewall | Also `sudo ufw allow 3000/tcp`, or on Fedora `sudo firewall-cmd --add-port=3000/tcp`, and again with `--permanent` |
| The other way: new projects should reach port 5432 of this machine, on Fedora | `sudo firewall-cmd --permanent --zone=hm-projects --add-port=5432/tcp && sudo firewall-cmd --reload` |
| Your laptop | `hm set app port+=3000`, then `ssh -L 3000:localhost:3000 your-server` |

`hm ls app` shows the open ports, and `hm set app port-=3000` closes one.

**`docker run --privileged` does not start in a project?** Add `-v /sys:/sys`. In a Compose file, add
`/sys:/sys` to the `volumes` of that service.

## Accounts

| I want to | Command |
|---|---|
| See them | `hm account ls` |
| Keep an API key or endpoint in one | `hm account set claude@router ANTHROPIC_API_KEY`. It makes the account if it is not there. A worker gets a new key 5 minutes after its last job |
| Take all of them to another machine | `hm account export FILE`, then `hm account import FILE` there |
| Remove one | `hm account rm claude@work` |
| Stop adding models to a Qwen account | `hm run app -- touch /home/dev/.accounts/qwen/default/.hm-keep-models` |
| See why Qwen has no new models | `hm run app -- /opt/hm/qwen-models --now`; for another account put `env QWEN_HOME=/home/dev/.accounts/qwen/work` after `--` |

## Backup, and another machine

If this machine is a virtual one, a snapshot of it has everything. Without one, push your code and save the rest like this, while no
agent works:

<!-- packaging/it.sh runs the blocks of this section as they are here. -->

```bash
umask 077   # the files hold your logins, so nobody else may read them
mkdir -p ~/backup && cd ~/backup
hm account export accounts.gpg   # logins, settings and conversations of the tools, for all projects
hm run app -- tar -C /home/dev --exclude=./.accounts -cf - . > app-home.tar   # this and the next one for each project
hm ls app > app.txt
```

`app-home.tar` is the project's home folder, with its Git logins and the conversations with workers. **It is not encrypted.**
`app.txt` says which image, packages, memory and ports the project has. Save by yourself:

- **Databases** and other volumes of its Docker: with the commands in [step 3 of the guide](migrating.md#3-export-the-databases). They are the same for new projects.
- Files that Git ignores, such as `.env`.
- Not in any of these: programs that were installed with `sudo`, and other changes outside of the home folder.

An isolated project has its code and its accounts only inside, so save them too:

```bash
umask 077; cd ~/backup
hm run app -- tar -C /isolated/app -cf - . > app-code.tar
hm account export -p app app-accounts.gpg
```

**On the other machine,** [install `hm`](quickstart.md) and copy the folder `~/backup` there. Give the project the same path as before, with the
same user name. Otherwise the tools do not find its conversations. Keep this order:

```bash
cd ~/backup
hm account import accounts.gpg
hm init ~/ws/app --yes   # add --image, --packages, --memory and --ports as in app.txt
hm run app -- tar -C /home/dev -xf - < app-home.tar
hm git app --repo https://github.com/you/app   # the login for it was in app-home.tar
```

For an isolated project, instead of the last three:

```bash
cd ~/backup
hm init --isolated --yes --name app
hm run app -- tar -C /home/dev -xf - < app-home.tar
hm run app -- tar -C /isolated/app -xf - < app-code.tar
hm account import -p app app-accounts.gpg
```

Then copy `.env`, and import the databases as in [step 4](migrating.md#4-move-the-project). A tool may ask you to sign in again: when one machine
renews a sign-in, the copy on the other one stops working. When all is well, delete `~/backup`.

## This machine

| I want to | Command |
|---|---|
| See if there is a new version | `hm update --check` |
| Install `hm` on Ubuntu (24.04, 26.04) or Fedora (44, 45) | The [install command](quickstart.md) |
| Upgrade `hm` | `hm update` |
| Get newer harnesses and Git CLIs | `hm update tools`, or one: `hm update tools claude` |
| See the version of `hm`, or of the tools too | `hm --version`, `hm --version --verbose` |
| Check that everything is in order | `hm setup --check` |
| Add `hm`'s own Docker service, or repair it | `hm setup` |
| Turn it off; projects and data are kept | `hm setup --undo` |
| Look at it with Docker's own commands | `docker -H unix:///run/hm-docker.sock ps` |
| Connect an editor | See [editors](editors.md) |
| Get help | `hm --help`, `hm run --help`, `hm help migrate` |

## Projects from hm 0.2

They are under "Old setup (0.2)" in `hm ls`, and keep the commands of 0.2: `up`, `down`, `run`, `enter`, `auth`,
`acp`, `accounts`, `config` and `build`. The guide: `hm help migrate`.

**`down`, and `up` after you changed the settings or ran `build`, end what runs in the project.** Its container is made again, so
programs that you installed by hand are lost. Code, logins and databases stay. `up` asks before it restarts a running project, but
only in a terminal: in a script it restarts at once. If you say no, everything goes on. `down` does not ask.

| I want to | Command |
|---|---|
| Change its settings | Edit `~/.config/harness-manager/app.env`, then `up`, see above. After a change of the image or packages, `build` first |
| Get `acpx`, `hm-msg` and what else is new in 0.2 into it | Any of `enter`, `run`, `acp` and `up` brings it, without a restart |
| `acpx` or `hm-msg` is still "command not found" there | `hm update`. It tries again for all old projects that run, and restarts nothing |
| Programs in it fail with "Resource temporarily unavailable" | `enter`. It raises the limit of a project from before 0.2.6 to 16384 processes, without a restart. `up` does too, also if you say no to a restart |
| Move one to the new setup | `hm update app`. It shows what comes along, and asks. Export databases first |
| The same in a script, also when a tool works in it | `hm update app --yes --stop-running` |
| Take it back | `hm update --undo app` |
| Finish a move that was cut off | `hm update app` again. To leave it in the old setup, start it with `up` instead |

## Where things are

| What | Where |
|---|---|
| Your code | The project folder on the machine, `~/ws/NAME` by default |
| Settings | `~/.config/harness-manager/projects/app.json` |
| Tool logins, all normal projects | `~/.local/share/harness-manager/accounts` |
| Git logins kept with `--save` | `~/.local/share/harness-manager/git` |
| The project's home folder, Git logins, conversations with workers, Docker images and data | In the project. They stay until `hm rm` |
| All of that on the disk, for all new projects | `/var/lib/hm-docker` |
| `hm`'s own scripts, for each version that you installed | `/var/lib/harness-manager/versions` |
| Old files that differed from new ones at a move | `~/.local/share/harness-manager/from-0.2` |
| Settings of a project from `hm` 0.2 | `~/.config/harness-manager/app.env` |
