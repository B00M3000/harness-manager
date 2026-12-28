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
| Continue the last Claude conversation | `hm run app claude -c` |
| Open a shell in the project | `hm enter app` |
| Run one command inside | `hm run app -- npm test` |
| See all projects | `hm ls`, or `hm ls --isolated` |
| See one in full: ports, memory, accounts, what runs | `hm ls app` |
| Not type names | Press Tab. It knows projects, tools, accounts and options |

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
- **Copying does not arrive while you use your own tmux outside?** Put
  `set -s set-clipboard on` in the `~/.tmux.conf` of that machine. `hm` never edits it.
- **After an update of `hm`,** run `hm window app` once more. Open windows get the new look then, on every
  device, and what runs in them goes on.
- **Two devices:** windows are as small as the smaller screen. A device without a key press for
  five minutes stops counting while you use the other one, until its next key press.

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
| Remove it | `hm rm app`. Your project folder stays; the code of an isolated project does not |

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
| Your laptop | `hm set app port+=3000`, then `ssh -L 3000:localhost:3000 your-server` |

`hm ls app` shows the open ports, and `hm set app port-=3000` closes one.

**`docker run --privileged` does not start in a project?** Add `-v /sys:/sys`. In a Compose file, add
`/sys:/sys` to the `volumes` of that service.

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
| Get newer harnesses and Git CLIs | `hm update tools`, or one: `hm update tools claude` |
| See the version of `hm`, or of the tools too | `hm --version`, `hm --version --verbose` |
| Check that everything is in order | `hm setup --check` |
| Prepare Docker, or repair that | `hm setup` |
| Connect an editor | See [editors](editors.md) |
| Get help | `hm --help`, `hm run --help`, `hm help migrate` |

## Where things are

| What | Where |
|---|---|
| Your code | The project folder on the machine, `~/ws/NAME` by default |
| Settings | `~/.config/harness-manager/projects/app.json` |
| Tool logins, all normal projects | `~/.local/share/harness-manager/accounts` |
| Git logins kept with `--save` | `~/.local/share/harness-manager/git` |
| The project's home folder, Git logins, Docker images and data | In the project. They stay until `hm rm` |
