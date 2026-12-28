"""hm init: asks for what was not given, checks all of it, shows a summary, and only then makes anything."""
import argparse
import errno
import os
import shlex
import socket
import sys

from . import config, disk, docker, gitauth, gitcmd, old, project
from .ask import ask, menu, yes_no
from .errors import HmError

# In the order of the menu. The first one is the default.
IMAGES = (("node", "Node 24"), ("python", "Python 3.14"), ("go", "Go"), ("rust", "Rust"), ("java", "Java 21"),
          ("ubuntu", "Plain Ubuntu 24.04"), ("fedora", "Plain Fedora 45"), ("", "Your own (Debian, Ubuntu or Fedora based)"))


# --- checks

def check_dir(folder, repo=""):
    folder = config.check_folder(folder)
    for p in config.all_projects():
        if p.dir == folder:
            raise HmError(f"{folder} is already the project {p.name}. Open it with: hm enter {p.name}")
    config.check_apart(folder)
    if os.path.lexists(folder) and not os.path.isdir(folder):
        raise HmError(f"{folder} is a file, not a folder.")
    if repo and os.path.isdir(folder) and os.listdir(folder):
        raise HmError(f"{folder} is not empty, so {repo} cannot be cloned there.")
    return folder


def check_new_name(name, isolated):
    config.check_name(name)
    old.check_name(name)
    if config.exists(name):
        other = config.load(name)
        raise HmError(f"There is already a project '{name}' ({other.dir or 'isolated'}). Pick another name with --name, or remove it with: hm rm {name}")
    if docker.inspect(f"hm-{name}"):
        raise HmError(f"There is already a container called hm-{name}. Pick another name with --name.")
    # Volumes without settings: these were lost, or hm rm was cut off. Untrusted code could have changed
    # the home folder of an isolated project, so a normal one must not take it over, or the other way round.
    if docker.inspect(f"hm-{name}-home", "volume") and bool(docker.inspect(f"hm-{name}-code", "volume")) != isolated:
        raise HmError(f"An earlier project '{name}' left its Docker volumes, such as hm-{name}-home. Pick another name with --name.")
    return name


def check_packages(text):
    return [config.check_package(word) for word in text.split()]


def check_ports(text):
    ports = [config.check_port(word) for word in text.split()]
    inside = [config.port_parts(port)[2] for port in ports]
    for port in ports:
        if inside.count(config.port_parts(port)[2]) > 1:
            raise HmError(f"Port {config.port_parts(port)[2]} is there twice.")
        check_free(port)
    return ports


def check_free(port):
    """Now, because Docker would only complain when everything else is made."""
    address, outside, inside = config.port_parts(port)
    for p in config.all_projects():
        for other in p.ports:
            its, number, _ = config.port_parts(other)
            if number == outside and (its == address or "0.0.0.0" in (its, address)):
                raise HmError(f"Port {outside} of this machine belongs to the project {p.name}. Use another one, such as {outside + 1}:{inside}")
    for name, its, number in old.ports():   # also when it does not run now
        if number == outside and (its == address or "0.0.0.0" in (its, address)):
            raise HmError(f"Port {outside} of this machine belongs to {name}, a project of your old setup (hm 0.2). "
                          f"Use another one, such as {outside + 1}:{inside}")
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)   # a closed connection does not count
        try:
            s.bind((address, outside))
        except OSError as e:
            if e.errno == errno.EADDRINUSE:
                raise HmError(f"Port {outside} of this machine is in use. Use another one, such as {outside + 1}:{inside}") from None
            if e.errno == errno.EADDRNOTAVAIL:
                raise HmError(f"This machine does not have the address {address}.") from None
            # Below 1024 only root may try. Docker can still open it.


# --- hm init

def _parser():
    ap = argparse.ArgumentParser(
        prog="hm init", description="Creates a project, step by step. What you give as an option is not asked. With --yes nothing is asked.",
        epilog="Tokens are never options, because those end up in the shell's history. With --yes, put the token in the environment variable HM_GIT_TOKEN.")
    add = ap.add_argument
    add("dir", nargs="?", metavar="DIR", help="project folder (default: this one; with --repo ~/ws/REPO)")
    add("--repo", metavar="URL", help="clone this repository into the project")
    add("--isolated", action="store_true", help="for code you do not trust: it stays in a Docker volume, no folder of this machine "
                                                "is mounted, and tool logins are not shared with it. Takes no DIR")
    add("--name", help="project name (default: the name of the folder or the repository)")
    add("--image", help=f"{', '.join(name for name, _ in IMAGES if name)}, or any image based on Debian, Ubuntu or Fedora (default: node)")
    add("--packages", metavar='"A B"', help="extra packages, by their apt name (dnf name on Fedora)")
    gitcmd.options(add)
    add("--memory", metavar="SIZE", help="memory cap, such as 8g, or none (default: none)")
    add("--ports", metavar='"P P"', help="ports to open: 3000 (this machine only), 8080:3000, or 0.0.0.0:8080:3000")
    group = ap.add_mutually_exclusive_group()
    group.add_argument("--docker", action="store_true", default=None, help="agents can build and run containers inside (default; not with --isolated)")
    group.add_argument("--no-docker", dest="docker", action="store_false", default=None, help="no Docker inside")
    add("-y", "--yes", action="store_true", help="do not ask anything")
    return ap


def _repo_name(repo):
    return os.path.basename(repo.rstrip("/")).removesuffix(".git")


def init(argv):
    a = _parser().parse_args(argv)
    if a.isolated and a.dir:
        raise HmError(f"An isolated project keeps its code in a Docker volume, not in a folder. Leave out {a.dir}, or leave out --isolated.")
    gitcmd.check_options(a)
    if not a.yes and not sys.stdin.isatty():
        raise HmError("There is no terminal to ask questions on. Add --yes and give options. Nothing was changed.")
    if not docker.remapped(docker.info()):
        raise HmError("Docker is not ready for hm yet. Run: hm setup")
    disk.check()

    def want(given, question, check, default=""):
        """The option; without one the answer, or with --yes the default."""
        if given is None and not a.yes:
            return ask(question, default, check)
        return check(default if given is None else given)

    repo = want(a.repo, "Repository to clone (blank for none)", gitcmd.check_repo)
    p = _where(a, repo)
    if a.image is None and not a.yes:
        a.image = menu("Base image:", IMAGES) or ask("Image name", check=config.check_image)
    p.image = config.check_image(a.image or "node")
    p.packages = want(a.packages, "Extra packages, by apt or dnf name (blank for none)", check_packages)
    kind, url, token = gitcmd.server(a, repo)
    if repo:
        repo = gitcmd.final_url(repo, url or (gitauth.saved(a.use)["url"] if a.use else ""))
    name = want(a.git_name, "Commit author name", gitcmd.check_text, gitcmd.own("user.name"))
    email = want(a.git_email, "Commit author email", gitcmd.check_text, gitcmd.own("user.email"))
    if a.docker is None and not a.yes:
        p.docker = yes_no("Let agents build and run containers inside?" + (
            " This gives them root in the project, so better not for untrusted code." if p.isolated else ""), not p.isolated)
    else:
        p.docker = not p.isolated if a.docker is None else a.docker
    p.memory = want(a.memory, "Memory cap, such as 8g (blank for none)", lambda text: config.check_memory(text or "none"))
    p.ports = want(a.ports, "Ports to open, such as 3000 (blank for none)", check_ports)

    login = f"saved login {a.use}" if a.use else f"{kind}{f' ({url})' if kind != 'github' else ''}" if kind else "none"
    print(f"""
  Project    {p.name}
  {'Code       Docker volume hm-' + p.name + '-code, at ' + p.code_dir + ' in the container' if p.isolated else 'Folder     ' + p.dir}
  Clone      {repo or 'nothing'}
  Image      {p.image}{' plus ' + ' '.join(p.packages) if p.packages else ''}
  Git login  {login}
  Commits    {name or 'not set'} <{email or 'not set'}>
  Docker     {'yes' if p.docker else 'no'}
  Memory     {'no cap' if p.memory == 'none' else p.memory + ' cap'}
  Ports      {' '.join(map(str, p.ports)) or 'none'}
""")
    if p.isolated:
        print("Isolated: no folder of this machine is mounted, and tool logins are its own. The network stays open,\n"
              "including your local network. The code exists only in the volume, and hm rm deletes it.\n")
    if not a.yes and not yes_no("Create it?", True):
        raise HmError("Nothing was changed.")
    _make(p, repo, name, email, (kind, url, a.use or a.save, token) if kind or a.use else None)
    print(f"""
{p.name} is ready.
  hm window {p.name}            (its terminal workspace)
  hm run {p.name} claude        (or qwen, agy; --new and @work for another account)
  hm enter {p.name}             (a shell)""")


def _where(a, repo):
    """The project with its name and folder."""
    isolated = a.isolated or (not a.dir and not a.yes and yes_no("Isolate it from this machine (for code you do not trust)?", False))
    if isolated:
        guess = config.slug(_repo_name(repo)) if repo else ""
        if not a.name and not a.yes:
            return config.Project(ask("Project name", guess, lambda text: check_new_name(text, True)), "", "", isolated=True)
        if not (a.name or guess):
            raise HmError("--isolated needs --name or --repo.")
        return config.Project(check_new_name(a.name or guess, True), "", "", isolated=True)
    default = os.path.join("~/ws", _repo_name(repo)) if repo else os.getcwd()
    folder = check_dir(a.dir or default, repo) if a.dir or a.yes else ask("Project folder", default, lambda text: check_dir(text, repo))
    try:
        name = check_new_name(a.name or config.slug(folder), False)
    except HmError as e:   # often only because two folders have the same name
        if a.name or a.yes:
            raise
        print(e)
        name = ask("Project name", check=lambda text: check_new_name(text, False))
    return config.Project(name, folder, "")


def _make(p, repo, name, email, login):
    """Everything after the summary. When a step fails, says what is left to do."""
    git = ["git", "config", "--global"]
    steps = [("container", f"hm start {p.name}", lambda: project.create(p))]
    for key, value in (("user.name", name), ("user.email", email)):
        if value:
            steps.append((key, f"hm enter {p.name} -- {shlex.join([*git, key, value])}",
                          lambda key=key, value=value: gitauth.git_config(p, key, value)))
    if login:
        kind, url, label, token = login
        again = ["hm", "auth", p.name, *([kind, *([url] if kind != "github" else [])] if kind else []),
                 *([("--save" if kind else "--use"), label] if label else [])]
        steps.append(("Git login", shlex.join(again), lambda: gitauth.auth(p, kind, url, label, token=token)))
    if repo:
        steps.append(("repository", f"hm enter {p.name} -- git clone {shlex.quote(repo)} .", lambda: gitcmd.clone(p, repo)))

    if not p.isolated:
        try:
            os.makedirs(p.dir, exist_ok=True)
        except OSError as e:
            raise HmError(f"Cannot make {p.dir}: {e.strerror}. Nothing was changed.") from None
    config.save(p)
    for n, (_, _, run) in enumerate(steps):
        try:
            run()
        except (HmError, KeyboardInterrupt) as e:
            done = ["settings"] + [what for what, _, _ in steps[:n]]
            raise HmError("\n".join([str(e) or "Interrupted.", "", f"{p.name} is not finished. Done: {', '.join(done)}.", "To finish, run:",
                                     *(f"  {command}" for _, command, _ in steps[n:]), f"Or remove it with: hm rm {p.name}"])) from None
