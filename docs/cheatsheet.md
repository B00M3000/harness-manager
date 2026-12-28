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
| Open a shell in the project | `hm enter app` |
| Run one command inside | `hm enter app -- npm test` |
| See all projects | `hm ls`, or `hm ls --isolated` |

## In hm window

Press `Ctrl-\`, let go, then:

| Key | Does |
|---|---|
| `c` | New window |
| <code>&#124;</code> or `-` | Split side by side, or one above the other |
| `m` | The chooser, on top of what you see |
| `d` | Leave; everything keeps running |
| `x` | Disconnect your other devices |

| With the mouse | Does |
|---|---|
| Click | Goes to that part, or to that window in the list at the bottom |
| Right-click on a window in the list | A menu for it |
| Wheel | Scrolls back |
| Drag over text | Copies it to your clipboard |
| Drag a border | Changes the size |
| `Shift` and drag (`Option` in iTerm2) | Your terminal's own selection |

- **Copying does not arrive while you use your own tmux outside?** Put
  `set -s set-clipboard on` in the `~/.tmux.conf` of that machine. `hm` never edits it.
- **Two devices:** windows are as small as the smaller screen. A device without a key press for
  five minutes stops counting while you use the other one, until its next key press.

## Projects

| I want to | Command |
|---|---|
| Set one up | `hm init` |
| Set one up without questions | `hm init ~/ws/app --yes --repo URL --image python` |
| Set one up for code I do not trust | `hm init --isolated --repo URL` |
| Start, stop or restart it | `hm start app`, `hm stop app`, `hm restart app` |
| Limit its memory, or not | `hm memory app 8g`, `hm memory app none` |
| Remove it | `hm rm app`. Your project folder stays; the code of an isolated project does not |

`hm stop`, `hm restart` and `hm rm` ask first. In scripts, add `--yes`.

## Git

| I want to | Command |
|---|---|
| Set up login, name and repository | `hm auth app` |
| Only log in | `hm auth app github`, `hm auth app gitea URL`, `hm auth app forgejo URL` |
| Keep that login for other projects | Add `--save work` |
| Use it in another project | `hm auth other --use work` |
| Only set the repository | `hm auth app --repo URL` |
| Only set the commit name | `hm auth app --git-name NAME --git-email EMAIL` |

GitHub signs you in through your browser; the others ask for a token. Never put a token on the
command line. Scripts pass it in `HM_GIT_TOKEN`. Run the same command again to replace a login.

Logging in inside the project with `gh auth login`, `gt auth login` or
`fj --host URL auth add-token` works as well. After any of these, `git` can clone, fetch and push,
with `https://` and with SSH addresses.

## Services and ports

| From | How to reach it |
|---|---|
| Inside, a server or container that an agent started | `localhost:3000` |
| This machine | `hm port app add 3000` |
| Your network | `hm port app add 0.0.0.0:3000:3000` |
| Your laptop | `hm port app add 3000`, then `ssh -L 3000:localhost:3000 your-server` |

`hm port app` lists open ports, and `hm port app rm 3000` closes one.

## Accounts

| I want to | Command |
|---|---|
| See them | `hm account ls` |
| Keep an API key or endpoint in one | `hm account set claude@router ANTHROPIC_API_KEY` |
| Take all of them to another machine | `hm account export FILE`, then `hm account import FILE` there |
| Remove one | `hm account rm claude@work` |

## This machine

| I want to | Command |
|---|---|
| See if there is a new version | `hm update --check` |
| Upgrade `hm` | `hm update` |
| Get newer harnesses and Git CLIs | `hm tools update` |
| See their versions, or that of `hm` | `hm tools`, `hm version` |
| Check that everything is in order | `hm doctor` |
| Add `hm`'s own Docker service, or repair it | `hm setup` |
| Turn it off; projects and data are kept | `hm setup --undo` |
| Look at it with Docker's own commands | `docker -H unix:///run/hm-docker.sock ps` |
| Connect an editor over ACP | `hm acp app claude`; see [zed-settings.json](../zed-settings.json) |
| Get help | `hm help`, `hm run --help`, `hm help migrate` |

## Projects from hm 0.2

They are under "Old setup (0.2)" in `hm ls`, and keep the commands of 0.2: `up`, `down`, `run`, `enter`, `auth`,
`acp`, `accounts`, `config` and `build`. The guide: `hm help migrate`.

| I want to | Command |
|---|---|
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
| The project's home folder, with its Git logins | Docker volume `hm-app-home` |
| The project's own Docker images and data | Docker volume `hm-app-docker` |
| Volumes, images and containers of all new projects | `/var/lib/hm-docker` |
| Old files that differed from new ones at a move | `~/.local/share/harness-manager/from-0.2` |
| Settings of a project from `hm` 0.2 | `~/.config/harness-manager/app.env` |
