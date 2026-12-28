"""hm git: the Git questions of hm init, also for a project that exists already.
The login itself is in gitauth.py."""
import argparse
import os
import re
import subprocess
import sys

from . import config, docker, gitauth, plan, project, ui
from .ui import ask, menu, yes_no
from .errors import HmError


# --- the parts that hm init uses too

def options(add):
    """The same options for both. add is the add_argument of a parser."""
    add("--git-host", metavar="HOST", choices=(*gitauth.KINDS, "none"), help="log in to github, gitea or forgejo; or none")
    add("--git-url", metavar="URL", help="server address for gitea or forgejo")
    add("--use", metavar="LABEL", help="log in with a login that --save has kept")
    add("--save", metavar="LABEL", help="keep the new Git login on this machine, for other projects")
    add("--git-name", metavar="NAME", help="commit author name")
    add("--git-email", metavar="EMAIL", help="commit author email")


def check_options(a):
    if a.use and (a.git_host or a.git_url or a.save):
        raise HmError("--use brings the server with it. Leave out the server and --save.")


def _ssh(url):
    """(server, path) of an SSH address, or None."""
    m = re.fullmatch(r"ssh://(?:[^@/]+@)?([^/:]+)(?::[0-9]+)?/(.+)", url) or re.fullmatch(r"[A-Za-z0-9_-]+@([^:/]+):/?(.+)", url)
    return (m[1].lower(), m[2]) if m else None


def https_url(url, server=""):
    """SSH addresses become HTTPS: a project has no SSH keys, only logins from hm git.
    server is the address of the login. Its web port and path are not in an SSH address."""
    found = _ssh(url)
    if not found:
        return url
    host, path = found
    if server and re.sub(r"^https?://|[:/].*$", "", server) == host:
        return f"{server}/{path}"
    return f"https://{host}/{path}"


def check_repo(url):
    if url and not re.fullmatch(r"https?://[^@\s\x00-\x1f\x7f]+", https_url(url)):
        raise HmError("Use an https:// repository address without a login in it.")
    return url


def final_url(url, server):
    """The address to clone from or to set as origin."""
    new = https_url(url, server)
    if new != url:
        ui.note(f"Using {new}, because projects have no SSH keys.")
    return new


def check_text(text):
    if not text.isprintable():
        raise HmError("That has characters in it that cannot be printed.")
    return text


def own(key):
    """Your commit name and email on this machine."""
    try:
        return subprocess.run(["git", "config", "--global", key], capture_output=True, text=True).stdout.strip()
    except FileNotFoundError:
        return ""


def server(a, repo):
    """Which login: (kind, url, token), all None for none or for the saved one in a.use.
    A token of None for GitHub means: with the browser, later."""
    if a.use:
        gitauth.saved(a.use)   # fails now if there is none
        return None, None, None
    if a.save:
        gitauth.check_label(a.save)
    kind, repo = a.git_host, https_url(repo)
    if kind is None:
        if a.yes:
            kind = "github" if repo.startswith("https://github.com/") and os.environ.get("HM_GIT_TOKEN") else "none"
        elif repo.startswith("https://github.com/") and not gitauth.labels():
            kind = "github" if yes_no("Log in to GitHub?", True) else "none"
        else:
            items = [("none", "No"), ("github", "GitHub"), ("gitea", "Gitea"), ("forgejo", "Forgejo")]
            if repo.startswith("https://github.com/"):
                items.insert(0, items.pop(1))
            kind = menu("Log in to a Git server?", items + [("=" + label, f"Saved login: {label}") for label in gitauth.labels()])
            if kind.startswith("="):
                a.use = kind[1:]
                return server(a, repo)
    if kind == "none":
        if a.git_url or a.save:
            raise HmError("Say which server to log in to: --git-host github, gitea or forgejo.")
        return None, None, None
    url = a.git_url
    if kind != "github" and not url:
        guess = (re.match(r"https?://[^/]+", repo) or [""])[0]
        alone = a.yes or not sys.stdin.isatty()
        if alone and not guess:
            raise HmError(f"{kind} needs its server address: --git-url https://git.example.com")
        url = guess if alone else ask("Server address", guess, lambda text: gitauth.check_server(kind, text))
    url = gitauth.check_server(kind, url)
    if a.yes and not os.environ.get("HM_GIT_TOKEN"):
        raise HmError(f"With --yes, put the {kind} token in the environment variable HM_GIT_TOKEN.")
    return kind, url, gitauth.get_token(kind, url)


def clone(p, repo):
    tty = sys.stdin.isatty() and sys.stdout.isatty()   # then git can ask for a password
    env = plan.terminal_env(os.environ) if tty else {"GIT_TERMINAL_PROMPT": "0"}
    if p.isolated and docker.run(plan.exec_args(p, ["ls", "-A"], tty=False, cwd=p.code_dir)).strip():
        raise HmError(f"{p.name} already has files, so nothing was cloned.")
    ui.step(f"Cloning {repo}")
    if docker.call(plan.exec_args(p, ["git", "clone", "--", repo, "."], tty=tty, cwd=p.code_dir, env=env)) != 0:
        raise HmError(f"{repo} could not be cloned, see above.")


# --- a project that exists

STATE = """if [ -e .git ]; then echo git; git config --get remote.origin.url
elif [ -n "$(ls -A)" ]; then echo files; else echo empty; fi; true"""


def look(p):
    """("empty", "files" or "git", address of origin)"""
    lines = docker.run(plan.exec_args(p, ["sh", "-c", STATE], tty=False, cwd=p.code_dir, interactive=False)).splitlines()
    return lines[0], (lines[1] if len(lines) > 1 else "")


def shown(url):
    """Without a password that somebody put into it, or anything that could change the terminal."""
    return "".join(c if c.isprintable() else "?" for c in re.sub(r"^([a-z+]+://)[^/]*@", r"\1", url))


def set_repo(p, state, origin, repo, yes):
    """Asks if it has to, and returns the function that connects the folder to the repository."""
    where = "Its code folder" if p.isolated else p.dir

    def git(*args):
        if docker.call(plan.exec_args(p, ["git", *args], tty=False, cwd=p.code_dir, interactive=False), stdout=sys.stderr) != 0:
            raise HmError(f"{p.name} could not be connected to {repo}, see above.")

    if state == "empty":
        return lambda: (clone(p, repo), ui.done(f"Cloned {repo} into {p.name}"))
    if state == "files":
        ui.confirm([f"{where} has files, but is not a Git repository yet. This runs git init in it and sets origin to {repo}",
                         "Your files stay as they are. Nothing is committed, fetched or pushed."], yes)
        return lambda: (git("init", "-q"), git("remote", "add", "origin", repo), ui.done(f"origin of {p.name} is {repo}"))
    if repo in (origin, https_url(origin)):
        return lambda: ui.done(f"origin of {p.name} is {shown(origin)} already")
    if not origin:
        return lambda: (git("remote", "add", "origin", repo), ui.done(f"origin of {p.name} is {repo}"))
    ui.confirm([f"origin of {p.name} is now   {shown(origin)}", f"This changes it to   {repo}"], yes)
    return lambda: (git("remote", "set-url", "origin", repo), ui.done(f"origin of {p.name} is {repo}"))


def parser():
    ap = ui.Parser(
        prog="hm git", usage="hm git [PROJECT] [github | gitea URL | forgejo URL] [options]",
        description="Sets up Git in a project that exists: the login, your commit name and email, and the repository. "
                    "Without a server and options it asks for all of them; else it does only what you give.",
        examples=(("hm git app", "asks for everything"), ("hm git app github", "only the login"),
                  ("hm git app gitea https://git.example.com --save work", "and keeps it for other projects"), ("hm git other --use work", "such a login, in another project"),
                  ("hm git app --repo https://github.com/me/app", "only the repository")),
        epilog="The token is asked for, or read from the environment variable HM_GIT_TOKEN. Never put it on the command line.")
    ap.add_argument("words", nargs="*", metavar="PROJECT", help="default: the project of this folder")
    ap.add_argument("--repo", metavar="URL", help="clone this into an empty project, or make it the origin of one with files")
    options(ap.add_argument)
    ap.add_argument("-y", "--yes", action="store_true", help="do not ask before origin is set or changed")
    return ap


def _words(a):
    """Reads [PROJECT] [KIND [URL]] and returns the project's name or None."""
    words = list(a.words)
    kinds = gitauth.KINDS
    alone = words and words[0] in kinds and not (len(words) > 1 and words[1] in kinds and config.is_project(words[0]))
    name = words.pop(0) if words and not alone else None
    if words:
        if words[0] not in kinds:
            raise HmError(f"Unknown Git server '{words[0]}': use {', '.join(kinds)}.")
        if len(words) > 2 or a.git_host or a.git_url:
            raise HmError("Name one server, such as: hm git PROJECT gitea https://git.example.com")
        a.git_host, a.git_url = words[0], (words[1:] or [None])[0]
    return name


def git(argv):
    a = parser().parse_args(argv)
    name = _words(a)
    check_options(a)
    p = project.find(name)
    everything = not any((a.git_host, a.git_url, a.use, a.save, a.repo, a.git_name, a.git_email))
    if everything and (a.yes or not sys.stdin.isatty()):
        raise HmError("There is nobody to ask, so say what to set up. See: hm git --help. Nothing was changed.")
    # Everything that can be wrong is checked before the project is started.
    for check, value in ((check_repo, a.repo), (check_text, a.git_name), (check_text, a.git_email)):
        check(value or "")
    kind = url = token = None
    if not everything and (a.git_host or a.git_url or a.save or a.use):
        kind, url, token = server(argparse.Namespace(**{**vars(a), "git_host": a.git_host or "none", "yes": False}), a.repo or "")
    project.ensure_running(p)

    state, origin = look(p) if everything or a.repo else (None, "")
    repo = a.repo or ""
    if everything:
        now = {key: gitauth.get_config(p, key) for key in ("user.name", "user.email")}
        question = {"empty": "Repository to clone (blank for none)", "files": "Repository for the files in it (blank for none)"}.get(
            state, "Repository, called origin in Git" + ("" if origin else " (blank for none)"))
        repo = ask(question, shown(origin), lambda text: text if text == shown(origin) else check_repo(text))
        kind, url, token = server(a, repo)
        a.git_name = ask("Commit author name", now["user.name"] or own("user.name"), check_text)
        a.git_email = ask("Commit author email", now["user.email"] or own("user.email"), check_text)
        repo = "" if repo == shown(origin) else repo   # stays as it is
    connect = None
    if repo:
        repo = final_url(repo, url or (gitauth.saved(a.use)["url"] if a.use else ""))
        connect = set_repo(p, state, origin, repo, a.yes)

    for key, value in (("user.name", a.git_name), ("user.email", a.git_email)):
        if value:
            gitauth.git_config(p, key, value)
    if a.git_name or a.git_email:
        ui.done(f"Commits in {p.name} are by {gitauth.get_config(p, 'user.name') or '(no name)'} <{gitauth.get_config(p, 'user.email') or 'no email'}>")
    if kind or a.use:
        gitauth.auth(p, kind, url, a.use or a.save, token=token)
    if connect:
        connect()
