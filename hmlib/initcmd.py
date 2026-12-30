"""hm init: asks for what was not given, checks all of it, shows a summary, and only then makes anything."""
import contextlib
import os
import shlex
import sys

from . import config, disk, docker, gitauth, gitcmd, old, project, ui, versions
from .ui import ask, menu, yes_no
from .errors import HmError

# In the order of the menu. The first one is the default.
IMAGES = (("node", "Node 24"), ("python", "Python 3.14"), ("go", "Go"), ("rust", "Rust"), ("java", "Java 21"),
          ("ubuntu", "Plain Ubuntu 24.04"), ("fedora", "Plain Fedora 45"), ("", "Your own (Debian, Ubuntu or Fedora based)"))


# --- checks

def check_dir(folder, repo=""):
    folder = config.check_folder(folder)
    for p in config.all_projects():
        if p.dir == folder:
            raise HmError(f"{folder} is already the project {p.name}. Open it with: hm window {p.name}")
    config.check_apart(folder)
    if os.path.lexists(folder) and not os.path.isdir(folder):
        raise HmError(f"{folder} is a file, not a folder.")
    if repo and os.path.isdir(folder) and os.listdir(folder):
        raise HmError(f"{folder} is not empty, so {repo} cannot be cloned there.")
    return folder


def check_new_name(name, isolated):
    config.check_new_name(name)
    old.check_name(name)
    if config.exists(name):
        other = config.load(name)
        raise HmError(f"There is already a project '{name}' ({other.dir or 'isolated'}). Pick another name with --name. To open that one: hm window {name}")
    if docker.inspect(f"hm-{name}"):
        problem = project.lost(name)
        if problem:
            raise HmError(f"{problem}\nFor a new project, pick another name with --name.")
        raise HmError(f"Something in Docker that is not a project uses the name '{name}' already. Pick another name with --name.")
    # Volumes without settings: these were lost, or hm rm was cut off. Untrusted code could have changed
    # the home folder of an isolated project, so a normal one must not take it over, or the other way round.
    if docker.inspect(f"hm-{name}-home", "volume") and bool(docker.inspect(f"hm-{name}-code", "volume")) != isolated:
        raise HmError(f"An earlier project '{name}' left its data behind. Pick another name with --name.")
    return name


def check_packages(text):
    return [config.check_package(word) for word in text.replace(",", " ").split()]


def check_ports(text):
    ports = [config.check_port(word) for word in text.replace(",", " ").split()]
    inside = [config.port_parts(port)[2] for port in ports]
    for port in ports:
        if inside.count(config.port_parts(port)[2]) > 1:
            raise HmError(f"Port {config.port_parts(port)[2]} is there twice.")
        project.check_free(port)
    return ports


# --- hm init

def parser():
    ap = ui.Parser(
        prog="hm init", usage="hm init [FOLDER] [options]",
        description="Makes a project, step by step. What you give as an option is not asked. With --yes nothing is asked.",
        examples=(("hm init", "asks for everything"), ("hm init ~/ws/app --yes --image python --ports 8000", "asks nothing"),
                  ("hm init --isolated --repo URL", "for code you do not trust")),
        epilog="Tokens are never options, because those end up in the shell's history. With --yes, put the token in the environment variable HM_GIT_TOKEN.")
    add = ap.add_argument
    add("dir", nargs="?", metavar="FOLDER", help="project folder (default: this one; with --repo ~/ws/REPO)")
    add("--repo", metavar="URL", help="clone this repository into the project")
    add("--isolated", action="store_true", help="for code you do not trust: it stays inside the project, which sees no folder "
                                                "of this machine and no shared tool logins. Takes no FOLDER")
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
    a = parser().parse_args(argv)
    if a.isolated and a.dir:
        raise HmError(f"An isolated project keeps its code inside, not in a folder. Leave out {a.dir}, or leave out --isolated.")
    gitcmd.check_options(a)
    if not a.yes and not sys.stdin.isatty():
        raise HmError("There is no terminal to ask questions on. Add --yes and give options. Nothing was changed.")
    if not docker.remapped(docker.info()):
        raise HmError("Docker is not ready for hm yet. Run: hm setup")
    versions.own_guest()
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
    ui.say("")
    ui.fields([("Project", (p.name, "bold")), ("Code", f"only inside, in {p.code_dir}" if p.isolated else ui.home(p.dir, sys.stderr)), ("Clone", repo or "nothing"),
               ("Image", p.image + (f" plus {' '.join(p.packages)}" if p.packages else "")), ("Git login", login),
               ("Commits", f"{name or 'no name'} <{email or 'no email'}>" if name or email else "no name and email set"), ("Docker", "yes" if p.docker else "no"),
               ("Memory", "no cap" if p.memory == "none" else f"{p.memory} cap"), ("Ports", " ".join(map(str, p.ports)) or "none")], sys.stderr)
    ui.say("")
    if p.isolated:
        ui.note("Isolated: it sees no folder of this machine, and tool logins are its own. The network stays open, "
                "including your local network. The code exists only inside, and hm rm deletes it.")
    if not a.yes and not yes_no("Create it?", True):
        raise HmError("Nothing was changed.")
    _make(p, repo, name, email, (kind, url, a.use or a.save, token) if kind or a.use else None)
    ui.done(f"{p.name} is ready.")
    ui._write(ui.block("Next", [(f"hm window {p.name}", "its windows, which keep running when you leave"), (f"hm run {p.name} claude", "or qwen, or agy"),
                                (f"hm run --new {p.name} claude@work", "a second account"), (f"hm enter {p.name}", "a shell")], sys.stderr), sys.stderr)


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
    if not a.dir and not a.yes:
        default = _free_folder(default, repo)
    folder = check_dir(a.dir or default, repo) if a.dir or a.yes else ask("Project folder", ui.home(default, sys.stderr), lambda text: check_dir(text, repo))
    try:
        name = check_new_name(a.name or config.slug(folder), False)
    except HmError as e:   # often only because two folders have the same name
        if a.name or a.yes:
            raise
        ui.warn(str(e))
        name = ask("Project name", check=lambda text: check_new_name(text, False))
    return config.Project(name, folder, "")


def _free_folder(default, repo):
    """What to offer as the folder. Not one that hm would refuse, such as the home folder: then Enter asks the same again."""
    try:
        check_dir(default, repo)
        return default
    except HmError as e:
        if os.path.realpath(default) != os.path.realpath(os.path.expanduser("~")):   # there, most people did not mean that folder
            ui.note(str(e))
    base = os.path.expanduser(default if repo else "~/ws/myproject")
    for folder in (base, *(f"{base}-{n}" for n in range(2, 100))):
        with contextlib.suppress(HmError):
            if not os.path.lexists(folder):
                return check_dir(folder, repo)
    return default


def _make(p, repo, name, email, login):
    """Everything after the summary. When a step fails, says what is left to do."""
    git = ["git", "config", "--global"]
    steps = [("project", f"hm run {p.name} -- true", lambda: project.create(p))]
    for key, value in (("user.name", name), ("user.email", email)):
        if value:
            steps.append((key, f"hm run {p.name} -- {shlex.join([*git, key, value])}",
                          lambda key=key, value=value: gitauth.git_config(p, key, value)))
    if login:
        kind, url, label, token = login
        again = ["hm", "git", p.name, *([kind, *([url] if kind != "github" else [])] if kind else []),
                 *([("--save" if kind else "--use"), label] if label else [])]
        steps.append(("Git login", shlex.join(again), lambda: gitauth.auth(p, kind, url, label, token=token)))
    if repo:
        steps.append(("repository", f"hm run {p.name} -- git clone {shlex.quote(repo)} .", lambda: gitcmd.clone(p, repo)))

    try:   # before anything is saved: with a wrong name the project could never start, and the image cannot change later
        project.get_image(p.image)
    except (HmError, KeyboardInterrupt) as e:
        raise HmError(f"{str(e) or 'Interrupted.'}\nNothing was changed.") from None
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
