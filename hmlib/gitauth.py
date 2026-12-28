"""Logs a project in to GitHub, Gitea or Forgejo, and keeps logins you want to use again.
What happens inside the project is in guest/git-login, which also handles SSH addresses."""
import getpass
import json
import os
import re
import sys

from . import config, docker, plan, project
from .errors import HmError

KINDS = ("github", "gitea", "forgejo")
GITHUB = "https://github.com"
# Git reads this file also when HOME is another folder, as it is for Antigravity, if
# GIT_CONFIG_GLOBAL names it. 0.2 used the same path, so moved projects keep one file.
GIT_CONFIG = "/home/dev/.config/git/config"

LOGIN = "/opt/hm/git-login"


# --- checks. hm init calls them before it makes anything.

def check_server(kind, url):
    """The address in the one spelling that hm uses, so a second login replaces the first."""
    if kind not in KINDS:
        raise HmError(f"Unknown Git server '{kind}': use {', '.join(KINDS)}.")
    if kind == "github":
        if url and url.rstrip("/") != GITHUB:
            raise HmError(f"For GitHub, leave out the address {url}.")
        return GITHUB
    m = re.fullmatch(r"(https?)://([A-Za-z0-9.-]+)(:[0-9]{1,5})?(/[A-Za-z0-9._/-]+)?", (url or "").rstrip("/"))
    if not m:
        raise HmError("Give the server address, such as https://git.example.com")
    port = "" if m[3] in (None, {"https": ":443", "http": ":80"}[m[1]]) else m[3]
    return f"{m[1]}://{m[2].lower()}{port}{m[4] or ''}"


def check_token(token):
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", token):
        raise HmError("That does not look like a token.")   # and do not show it
    return token


def get_token(kind, url):
    """From HM_GIT_TOKEN, or asked for. None means: sign in to GitHub with the browser."""
    token = os.environ.get("HM_GIT_TOKEN")
    if not token:
        if not sys.stdin.isatty():
            raise HmError(f"Put the {kind} token in the environment variable HM_GIT_TOKEN to log in without a terminal.")
        if kind == "github":
            return None
        print(f"Create a token at {url}/user/settings/applications with read:user and write:repository.", file=sys.stderr)
        token = getpass.getpass("Token (hidden): ").strip()
    return check_token(token)


# --- logging in

def auth(p, kind, url=None, label=None, token=None):
    """Logs the project in. With a label the login is also saved on this machine; with only
    a label and no kind, it is the saved login to use."""
    if kind is None:
        if not label:
            raise HmError(f"Say which Git server: {', '.join(KINDS)}, or --use with a saved login.")
        login = saved(label)
        kind, url, token, label = login["kind"], login["url"], login["token"], None
    url = check_server(kind, url)
    if label:
        check_label(label)
        _check_folder()
    token = token or get_token(kind, url)
    project.ensure_running(p)
    if token is None:
        token = _browser(p)
    try:   # the token goes in on stdin, so it never shows in a list of processes
        user = project.clean(docker.run(_exec(p, [LOGIN, "login", kind, url]), input=token + "\n")).strip()
    except HmError:   # the reason is on the terminal already
        raise HmError(f"{p.name} is not logged in to {url}, see above.") from None
    print(f"Logged in {p.name} to {url} as {user}")
    if label:
        _save(label, {"kind": kind, "url": url, "user": user, "token": token})


def _exec(p, cmd, tty=False):
    env = {"GIT_CONFIG_GLOBAL": GIT_CONFIG}
    return plan.exec_args(p, cmd, tty=tty, cwd="/home/dev", env={**env, **plan.terminal_env(os.environ)} if tty else env)


def git_config(p, key, value):
    """A setting such as user.name, in the project's own Git settings."""
    docker.run(_exec(p, ["sh", "-c", 'mkdir -p "${GIT_CONFIG_GLOBAL%/*}" && git config --global "$1" "$2"', "hm", key, value]))


def get_config(p, key):
    """The same setting as it is now, or ""."""
    code, out = docker.try_run(_exec(p, ["git", "config", "--global", "--get", key]))
    return "".join(c for c in out.strip() if c.isprintable()) if code == 0 else ""


def _browser(p):
    """gh shows a code and an address. Returns the token that it got."""
    if docker.call(_exec(p, ["gh", "auth", "login", "--hostname", "github.com", "--git-protocol", "https", "--web"], tty=True)) != 0:
        raise HmError(f"The GitHub login did not finish. To try again: hm auth {p.name} github")
    return check_token(docker.run(_exec(p, ["gh", "auth", "token", "--hostname", "github.com"])).strip())


# --- saved logins: DATA/git/LABEL.json. Never mounted into a project.

def check_label(label):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,40}", label):
        raise HmError(f"Bad name '{label}' for a saved login: use letters, digits, - and _.")
    return label


def _folder():
    return config.paths().data_dir / "git"


def labels():
    return sorted(f.stem for f in _folder().glob("*.json") if not f.name.startswith("."))


def saved(label):
    file = _folder() / f"{check_label(label)}.json"
    try:
        login = json.loads(file.read_text(encoding="utf-8"))
        url = check_server(login["kind"], login["url"])
        return {"kind": login["kind"], "url": url, "user": str(login.get("user", "")), "token": check_token(login["token"])}
    except FileNotFoundError:
        raise HmError(f"No saved login called '{label}'. Saved: {', '.join(labels()) or 'none'}. "
                      "Save one with: hm auth PROJECT KIND URL --save NAME") from None
    except (OSError, ValueError, KeyError, TypeError):
        raise HmError(f"{file} is damaged. Save the login again with: hm auth PROJECT KIND URL --save {label}") from None


def _check_folder():
    """No project may mount the saved logins: with them its agents could get into every other server.
    config refuses such a folder too, but XDG_DATA_HOME can have changed since the project was made."""
    folder = os.path.realpath(_folder())
    for file in (config.paths().config_dir / "projects").glob("*.json"):
        try:   # not config.load, which leaves out the very projects this is about
            mounted = json.loads(file.read_text(encoding="utf-8")).get("dir")
        except (OSError, ValueError, AttributeError):
            continue
        if isinstance(mounted, str) and mounted and config.inside(folder, os.path.realpath(mounted)):
            raise HmError(f"Logins cannot be saved: {folder} is inside the folder of {file.stem}, where its agents could read them. Nothing was changed.")


def _save(label, login):
    config.write_private(_folder() / f"{label}.json", json.dumps(login, indent=2) + "\n")
    print(f"Saved this login as {label}. Use it in another project: hm auth PROJECT --use {label}")
