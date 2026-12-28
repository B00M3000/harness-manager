"""The commands. The modules for the bigger ones are imported where they are used,
so a problem in one of them does not break the others."""
import argparse
import contextlib
import json
import os
import sys
from pathlib import Path

from . import config, docker, plan, project
from .errors import HmError
from .project import say

ROOT = Path(__file__).resolve().parent.parent


def version():
    return (ROOT / "VERSION").read_text().strip()


# --- which project, folder and terminal

def find(name=None):
    """The named project, or the one that the current folder belongs to."""
    if name:
        return config.load(name)
    try:
        p = config.find_here(os.getcwd())
    except FileNotFoundError:   # the folder was deleted
        p = None
    if p is None:
        raise HmError("This folder is not in a project. Name a project (see hm ls), or create one with: hm init")
    return p


def workdir(p):
    """The same folder as outside when that is inside the project. Never for an isolated
    project: a folder on this machine with the same path has nothing to do with it."""
    with contextlib.suppress(FileNotFoundError):
        here = os.path.realpath(os.getcwd())
        if not p.isolated and config.inside(here, p.dir):
            return here
    return p.code_dir


def is_tool(word):
    return word.partition("@")[0] in config.TOOLS


def is_project(word):
    with contextlib.suppress(HmError):
        return config.exists(word)
    return False


def project_and_tool(args):
    """Reads [PROJECT] TOOL[@ACCOUNT] [ARGS]. PROJECT can be left out inside a project folder."""
    if not args:
        raise HmError("Say which tool to start, such as: hm run PROJECT claude")
    if is_tool(args[0]) and not (len(args) > 1 and is_tool(args[1]) and is_project(args[0])):
        p, rest = find(), args
    else:
        p, rest = find(args[0]), args[1:]
    if not rest:
        raise HmError(f"Say which tool to start, such as: hm run {p.name} claude")
    config.check_account(rest[0])
    return p, rest


@contextlib.contextmanager
def messages_on_stderr():
    """Until the command itself starts, nothing may reach stdout: an editor or a pipe reads it."""
    sys.stdout.flush()
    saved = os.dup(1)
    os.dup2(2, 1)
    try:
        with contextlib.redirect_stdout(sys.stderr):
            yield
    finally:
        os.dup2(saved, 1)
        os.close(saved)


def execute(p, cmd, acp=False):
    """Becomes `docker exec`, so the exit code, keys and signals are those of the command."""
    with messages_on_stderr():
        project.ensure_running(p)
    tty = not acp and sys.stdin.isatty() and sys.stdout.isatty()
    env = plan.terminal_env(os.environ) if tty else {}
    docker.replace(plan.exec_args(p, cmd, tty=tty, cwd=workdir(p), env=env))


# --- commands that pass the rest of the line on, so argparse must not read it

def cmd_setup(argv):
    from . import setup
    return setup.setup(argv)


def cmd_init(argv):
    from . import initcmd
    return initcmd.init(argv)


def cmd_window(argv):
    from . import window
    return window.window(argv)


def cmd_auth(argv):
    from . import gitcmd
    return gitcmd.auth(argv)


def cmd_account(argv):
    from . import accounts
    return accounts.account(argv)


def cmd_update(argv):
    from . import update
    return update.update(argv)


def cmd_run(argv):
    new = argv[:1] == ["--new"]
    p, rest = project_and_tool(argv[1:] if new else argv)
    execute(p, ["/opt/hm/launch", *(["--new"] if new else []), *rest])


def cmd_acp(argv):
    p, rest = project_and_tool(argv)
    execute(p, ["/opt/hm/launch", "--acp", *rest], acp=True)


def cmd_enter(argv):
    name = None
    if argv and argv[0] != "--":
        name, argv = argv[0], argv[1:]
    if argv[:1] == ["--"]:
        argv = argv[1:]
    # Not a login shell: Debian's /etc/profile would drop the PATH of images such as golang.
    execute(find(name), argv or ["bash"])


# --- the other commands

def cmd_ls(args):
    code, out = docker.try_run(["ps", "-a", "--filter", "label=hm.role=project", "--format", "{{.Names}}\t{{.State}}"])
    if code != 0:
        docker.info()   # says what to do when Docker cannot be reached
        raise HmError(out.strip())
    states = dict(line.split("\t", 1) for line in out.splitlines())
    normal, isolated = [], []
    for p in config.all_projects():
        row = (p.name, states.get(p.container, "no container"), " ".join(map(str, p.ports)) or "-",
               "in a Docker volume" if p.isolated else p.dir)
        (isolated if p.isolated else normal).append(row)
    if not args.isolated:
        table(normal, "No projects yet. Create one with: hm init")
    if isolated and not args.isolated:
        print("\nIsolated")
    if isolated or args.isolated:
        table(isolated, "No isolated projects. Create one with: hm init --isolated")


def table(rows, nothing):
    if not rows:
        print(nothing)
        return
    rows = [("NAME", "STATUS", "PORTS", "CODE"), *rows]
    wide = [max(len(row[i]) for row in rows) for i in range(3)]
    for row in rows:
        print("  ".join([*(text.ljust(n) for text, n in zip(row, wide)), row[3]]))


def cmd_start(args):
    p = find(args.project)
    project.ensure_running(p)
    say(f"{p.name} is running.")


def running_lines(p):
    now = project.sessions(p)
    return [f"Running in it now, and cut off by this: {', '.join(now)}"] if now else ["No harness or shell is running in it."]


def cmd_stop(args):
    p = find(args.project)
    project.confirm([f"This stops {p.name}, with everything that runs in it.", *running_lines(p)], args.yes)
    project.stop(p)
    say(f"{p.name} is stopped. Start it again with: hm start {p.name}")


def cmd_restart(args):
    p = find(args.project)
    project.confirm([f"This restarts {p.name}, with everything that runs in it.", *running_lines(p)], args.yes)
    project.restart(p)
    say(f"{p.name} is running.")


def cmd_rm(args):
    p = find(args.project)
    gone = "its container, home folder, Git logins" + (", and the images and data of its Docker" if p.docker else "")
    if p.isolated:
        lines = [f"This removes the isolated project {p.name} for good: ITS CODE, its accounts, {gone}.",
                 "The code exists only there. Push or copy out what you want to keep first."]
    else:
        lines = [f"This removes {p.name}: {gone}.", f"Your code in {p.dir} and the shared accounts stay."]
    project.confirm([*lines, *running_lines(p)], args.yes)
    project.remove(p)
    say(f"{p.name} is removed.")


def cmd_port(args):
    words = list(args.words)
    if len(words) > 3 or (len(words) > 1 and words[-2] not in ("add", "rm")):
        raise HmError("Use: hm port [PROJECT] [add PORT | rm PORT]")
    p = find(words.pop(0) if len(words) in (1, 3) else None)
    if not words:
        for port in p.ports:
            address, outside, inside = config.port_parts(port)
            print(f"{address}:{outside} -> {inside}")
        if not p.ports:
            say(f"No ports are open. Open one with: hm port {p.name} add 3000")
        return
    action, port = words
    if action == "add":
        project.add_port(p, port)
        address, outside, inside = config.port_parts(port)
        say(f"Port {inside} of {p.name} is open at {address}:{outside}.")
    else:
        project.remove_port(p, port)
        say(f"Port {port} of {p.name} is closed.")


def cmd_memory(args):
    words = list(args.words)
    if len(words) > 2:
        raise HmError("Use: hm memory [PROJECT] [8g | none]")
    alone = len(words) == 1 and not is_project(words[0]) and (words[0] == "none" or words[0][0].isdigit())
    size = config.check_memory(words.pop()) if len(words) == 2 or alone else None
    p = find(words[0] if words else None)
    if size is None:
        print(p.memory)
        return
    if size != "none":   # the kernel stops programs until the rest fits
        used = project.memory_in_use(p)
        if used is None or used > config.memory_bytes(size):
            now = (f"hm cannot see how much memory {p.name} uses now. If it is more than {size}," if used is None else
                   f"{p.name} uses {used / (1 << 30):.1f} GB of memory now, which is more than {size}. If you go on,")
            project.confirm([f"{now} programs in it are cut off until the rest fits.", *running_lines(p)], args.yes)
    project.set_memory(p, size)
    say(f"{p.name} has no memory cap now." if size == "none" else f"{p.name} can use {size} of memory now.")


def cmd_tools(args):
    from . import tools
    return tools.update(args.names) if args.action else tools.versions()


def cmd_version(args):
    print(version())


def cmd_doctor(args):
    from . import migrations
    problems = 0

    def check(good, text, fix):
        nonlocal problems
        problems += not good
        print(f"ok       {text}" if good else f"PROBLEM  {text}: {fix}")

    info = docker.info()
    print(f"hm {version()}, Docker {info.get('ServerVersion', 'unknown')}")
    check(docker.remapped(info), "root in a container is not root here (userns-remap)", "run hm setup")
    check(info.get("LiveRestoreEnabled"), "projects survive a restart of Docker (live-restore)", "run hm setup")
    host = project.this_host(info)
    if host.apparmor:
        check(os.path.exists(project.APPARMOR_PROFILE), "AppArmor profile", "install hm from its .deb package")
    check(os.access(host.seccomp_path, os.R_OK), "hm's own files", "install hm again")
    for device in ("/dev/net/tun", "/dev/fuse"):
        check(os.path.exists(device), device, f"Docker inside a project needs it; try: sudo modprobe {Path(device).name}")
    check(migrations.layout() in (None, migrations.current()), "your data fits this hm", "run hm update")
    if migrations.strays():
        check(False, f"settings of hm 0.2 that are not used: {migrations.stray_names()}", "run hm update to carry them over")
    projects = config.all_projects()
    made = {p.name: docker.inspect(p.container) for p in projects}
    if docker.inspect("hm-tools", "volume") or any(made.values()):
        check(docker.inspect("hm-tools", "volume"), "shared tools", "run hm tools update")
    else:
        print("note     shared tools: hm gets them when the first project starts")
    for p in projects:
        if made[p.name]:
            check(True, f"project {p.name}, {made[p.name]['State']['Status']}", "")
        else:   # normal after hm update has carried it over
            print(f"note     project {p.name} has no container yet: hm start {p.name} makes it")
        if not p.isolated:
            check(os.path.isdir(p.dir), f"folder of {p.name}", f"{p.dir} does not exist")
    return 1 if problems else 0


def cmd_help(args):
    if args.topic == "migrate":
        print((ROOT / "docs/migrating.md").read_text(encoding="utf-8").rstrip())
    else:
        parser().parse_args([args.topic, "--help"] if args.topic else ["--help"])


# --- commands of 0.2.1

def cmd_up(args):
    if is_project(args.project):
        p = config.load(args.project)
    elif os.path.isdir(args.project):
        folder = config.check_folder(args.project)
        p = next((q for q in config.all_projects() if q.dir == folder), None)
        if p is None:
            config.check_apart(folder)
            name = config.check_name(config.slug(folder))
            if config.exists(name):
                raise HmError(f"There is already a project called {name}. Use: hm init {folder} --name OTHER-NAME")
            p = config.Project(name, folder, config.PRESETS["node"], docker=not args.no_docker)
            config.save(p)
            project.create(p)
    else:
        raise HmError(f"No project or folder called '{args.project}'. Create one with: hm init")
    if args.no_docker and p.docker:
        say(f"Note: {p.name} was made with its own Docker, and keeps it.")
    project.ensure_running(p)
    say(f"Ready: hm run {p.name} claude")


def cmd_build(args):
    say("hm does not build images any more. This updates the shared tools, like: hm tools update")
    from . import tools
    return tools.update([])


def cmd_accounts(args):
    p = find(args.project)
    return cmd_account(["ls", *(["-p", p.name] if p.isolated else [])])


def cmd_config(args):
    p = find(args.project)
    file = config.settings_file(p.name)
    say(f"# {file}")
    print(json.dumps(json.loads(file.read_text()), indent=2))


# --- the command line

RAW = {"setup": cmd_setup, "init": cmd_init, "window": cmd_window, "run": cmd_run, "acp": cmd_acp,
       "enter": cmd_enter, "shell": cmd_enter, "auth": cmd_auth, "account": cmd_account, "update": cmd_update}
# These read their own --help.
OWN_HELP = ("setup", "init", "window", "auth", "account", "update")


def parser():
    top = argparse.ArgumentParser(prog="hm", description="Runs coding harnesses, each project in its own container.",
                                  epilog="TOOL is claude, qwen or agy, plus an optional account: claude@work. "
                                         "Inside a project folder, PROJECT can be left out.")
    sub = top.add_subparsers(dest="command", metavar="COMMAND", required=True)

    def add(name, func=None, help=None, **kw):
        # Without help the command works but is not listed.
        c = sub.add_parser(name, description=help, **({"help": help} if help else {}), **kw)
        c.set_defaults(func=func)
        return c

    def ask_first(c):
        c.add_argument("-y", "--yes", action="store_true", help="do not ask")

    add("setup", help="prepare this machine: install and set up Docker (hm setup --help)")
    add("init", help="create a project, step by step (hm init --help)")
    add("window", help="open the project's terminal workspace, which keeps running when you disconnect",
        usage="hm window [PROJECT] [TOOL[@ACCOUNT]] [-n NAME]")
    add("enter", help="open a shell in the project, or run CMD", usage="hm enter [PROJECT] [-- CMD...]")
    add("run", help="start a tool in the project", usage="hm run [--new] [PROJECT] TOOL[@ACCOUNT] [ARGS...]",
        epilog="--new creates the account if it does not exist yet.")
    add("acp", help="connect an editor to a tool: ACP on stdin and stdout", usage="hm acp [PROJECT] TOOL[@ACCOUNT]")
    c = add("ls", cmd_ls, "list projects")
    c.add_argument("--isolated", action="store_true", help="only isolated projects")
    c = add("start", cmd_start, "start a project")
    c.add_argument("project", nargs="?")
    for name, func, text in (("stop", cmd_stop, "stop a project"), ("restart", cmd_restart, "restart a project")):
        c = add(name, func, text)
        c.add_argument("project", nargs="?")
        ask_first(c)
    c = add("rm", cmd_rm, "remove a project; your own folder with the code stays")
    c.add_argument("project")
    ask_first(c)
    c = add("port", cmd_port, "list, open or close ports, without a restart", usage="hm port [PROJECT] [add PORT | rm PORT]",
            epilog="PORT is 3000 (only this machine), 8080:3000 (another port here), or 0.0.0.0:8080:3000 (open to the network).")
    c.add_argument("words", nargs="*", metavar="PORT")
    c = add("memory", cmd_memory, "show or change the memory cap, without a restart", usage="hm memory [PROJECT] [8g | none] [--yes]",
            epilog="It asks first if the project uses more than that now, because programs would be cut off.")
    c.add_argument("words", nargs="*", metavar="SIZE")
    ask_first(c)
    add("auth", help="set up Git in a project: login, commit name, repository (hm auth --help)")
    add("account", help="list, change, export and import tool accounts (hm account --help)")
    add("update", help="update hm itself, and your projects if they need it (hm update --help)")
    c = add("tools", cmd_tools, "show the versions of the shared tools, or update them",
            usage="hm tools [update [NAME...]]", epilog="A tool that is running keeps its version until you start it again.")
    c.add_argument("action", nargs="?", choices=("update",))
    c.add_argument("names", nargs="*", metavar="NAME")
    add("doctor", cmd_doctor, "check this machine and the projects")
    add("version", cmd_version, "show the version of hm")
    c = add("help", cmd_help, "show this, or help for a command; hm help migrate: moving from hm 0.2")
    c.add_argument("topic", nargs="?")

    # From 0.2.1, so scripts and editors keep working.
    c = add("up", cmd_up)
    c.add_argument("project")
    c.add_argument("--no-docker", action="store_true")
    c = add("down", cmd_stop)
    c.add_argument("project")
    ask_first(c)
    add("build", cmd_build).add_argument("project", nargs="?")
    add("accounts", cmd_accounts).add_argument("project")
    add("config", cmd_config).add_argument("project")
    add("shell")
    add("versions", cmd_tools).set_defaults(action=None)
    return top


def main(argv):
    try:
        return run(argv) or 0
    except HmError as e:
        say(str(e))
        return 1
    except KeyboardInterrupt:
        say("\nInterrupted.")
        return 130


def run(argv):
    name = argv[0] if argv else None
    if not argv:
        parser().print_help(sys.stderr)
        return 1
    raw = name in RAW and not (argv[1:2] in (["-h"], ["--help"]) and name not in OWN_HELP)
    args = None if raw else parser().parse_args(argv)   # leaves here for --help and mistakes
    if name not in ("version", "help"):
        if os.getuid() == 0:
            raise HmError("Run hm as your normal user, not with sudo.")
        if name != "setup":
            docker.join_group([sys.executable, "-I", str(ROOT / "hm"), *argv])
    from . import migrations
    migrations.gate(name)   # everything after this only knows the newest way to store data
    return RAW[name](argv[1:]) if raw else args.func(args)
