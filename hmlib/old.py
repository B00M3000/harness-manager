"""Projects of hm 0.2. They go on in the machine's own Docker, and hm hands every command for them to the
unchanged scripts of 0.2, in the folder v02 of the package. So one hm works for both kinds, with the same
commands: what 0.2 calls differently is translated here. The old commands for new projects are in oldcommands.py.

This is asked before anything else, and it never needs hm's own Docker: old projects have to work before
hm setup, and while the new service is down. Nothing in here changes an old project by itself. The scripts of 0.2 do,
when you give a command: they also bring what is new in 0.2 into a running project, without a restart. And move.py
does, for one project at a time and only after you said yes."""
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple

from . import config, docker, ui
from .errors import HmError

V02 = Path(__file__).resolve().parent.parent / "v02" / "hm"
execv = os.execv
runner = subprocess.run
PASSED_ON = ("up", "down", "build", "run", "acp", "auth", "enter", "shell", "accounts", "config")   # 0.2 has these
TRANSLATED = ("window", "git", "stop", "rm", "set")   # and not these. For some of them it has another name
GIT = ("github", "gitea", "forgejo")
VALUES = {"window": ("-n", "--name"), "git": ("--repo", "--git-host", "--git-url", "--use", "--save", "--git-name", "--git-email")}   # the word after these is no project
# What hm up of 0.2 does when the settings are not those that the container was made with. It asks since 0.2.9.
MADE_AGAIN = ("its container is made again: what runs in it ends, and programs that you installed by hand are lost. Code, logins and databases stay. "
              "In a terminal, hm asks first if it is running.")
KEYS = ("PROJECT_DIR", "HM_BASE_IMAGE", "HM_PACKAGES", "HM_MEM", "DOCKER_MEM", "HM_DOCKER", "HM_PORTS")


# --- what there is

def env_file(name):
    return config.paths().config_dir / f"{name}.env"


def read_env(file):
    """KEY=value lines, as data. Like 0.2, the last line for a key wins and unknown keys are ignored."""
    values = {}
    for line in file.read_text(encoding="utf-8", errors="surrogateescape").split("\n"):
        key, _, value = line.partition("=")
        if key in KEYS:
            values[key] = value
    return values


def is_name(text):
    """0.2 allowed more names than 0.3 does, such as tools, or longer ones."""
    return bool(re.fullmatch(r"[a-z0-9][a-z0-9_-]*", text))


def is_new(name):
    try:
        return config.exists(name)
    except HmError:   # a name that 0.3 does not allow
        return False


def saved():
    """{name: settings} of the old projects with a settings file. One that was moved is a new project."""
    found = {}
    for file in config.old_settings():
        name = file.name.removesuffix(".env")
        if is_name(name) and not is_new(name):
            try:
                found[name] = read_env(file)
            except OSError:
                found[name] = {}
    return found


def containers():
    """{name: Found} of the projects that have a container from 0.2"""
    return _look() or {}


def _look():
    """containers(), or None when the machine's Docker does not answer."""
    try:
        code, out = docker.old_try(["ps", "-a", "--filter", "name=^hm-", "--format", '{{.Names}}\t{{.State}}\t{{.Label "com.docker.compose.project"}}\t{{.Status}}\t{{.Label "harness-manager.version"}}'])
    except HmError:   # there is no Docker
        return None
    if code != 0:
        return None
    rows = [line.split("\t") for line in out.splitlines()]
    rows = [row for row in rows if len(row) == 5]
    states = {row[0]: (row[1], row[3]) for row in rows if row[0] == row[2] and is_name(row[0][3:]) and not is_new(row[0][3:])}
    private = {row[2]: (row[1], row[3]) for row in rows if row[0] == f"{row[2]}-docker"}
    if not states:
        return {}
    made_by = {row[0]: row[4] for row in rows}   # its image says that since 0.2.2
    folders = dict(line.split("\t", 1) for line in docker.old_try(
        ["inspect", "-f", '{{slice .Name 1}}\t{{.Config.WorkingDir}}', *states])[1].splitlines() if "\t" in line)
    return {name[3:]: Found(folders.get(name, ""), *_since(*state), _docker_state(state[0], private.get(name)),
                            made_by[name] if re.fullmatch(r"0\.\d{1,6}\.\d{1,6}", made_by[name]) else "") for name, state in states.items()}


class Found(NamedTuple):
    folder: str
    state: str           # running or stopped
    since: str | None    # "3 hours", when it runs
    docker: str | None   # how its private Docker does, None without one
    version: str = ""    # 0.2.5, or "" when that is not known


def _since(state, status):
    """As hm ls of 0.2 says it"""
    return ("running", status.partition(" (")[0].removeprefix("Up ").lower()) if state == "running" else ("stopped", None)


def _docker_state(project, private):
    if private is None:
        return None
    state, status = private
    if (project, state) != ("running", "running"):
        return "stopped"
    return "ready" if "(healthy)" in status else "starting" if "starting" in status else "not answering"


def sides(name):
    """{container: {"running", "image", "folder"}} of this one project, also when it is a new one by now. None when
    the machine's Docker does not answer."""
    found, wanted = {}, (f"hm-{name}", f"hm-{name}-docker")
    try:
        code, out = docker.old_try(["ps", "-a", "--filter", f"name=^hm-{name}(-docker)?$", "--format", '{{.Names}}\t{{.Label "com.docker.compose.project"}}'])
        if code != 0:
            return None
        for container, _, owner in (line.partition("\t") for line in out.splitlines()):
            if container in wanted and owner == wanted[0]:
                code, out = docker.old_try(["inspect", "-f", "{{.State.Running}}\t{{.Image}}\t{{.Config.WorkingDir}}", container])
                if code != 0:
                    return None
                running, image, folder = out.rstrip("\n").split("\t", 2)
                found[container] = {"running": running == "true", "image": image, "folder": folder}
    except HmError:   # there is no Docker
        return None
    return found


def elsewhere(name):
    """What to say when an old project that runs works in another folder than the one you see, else nothing."""
    from .project import other_folder, where
    try:
        code, out = docker.old_try(["inspect", "-f", "{{.State.Pid}}\t{{.Config.WorkingDir}}", f"hm-{name}"])
    except HmError:   # there is no Docker
        return None
    pid, _, folder = out.rstrip("\n").partition("\t")
    there = other_folder(pid, folder) if code == 0 and pid.isdigit() and folder else None
    return there and (f"{name} still works in {where(there)} To use {ui.home(folder, sys.stderr)}: "
                      f"hm down {name}, then hm up {name}\nThat ends what runs in it, and removes programs that you installed by hand. Code, logins and databases stay.")


def running(name):
    """True when a container of this old project runs. Without the machine's Docker none does."""
    return any(c["running"] for c in (sides(name) or {}).values())


def names():
    return sorted({**saved(), **containers()})


def is_old(name):
    if not is_name(name) or is_new(name):
        return False
    return env_file(name).is_file() or name in containers()


def folders():
    """{name: folder} of every old project"""
    found = {name: its.folder for name, its in containers().items()}
    found |= {name: values["PROJECT_DIR"] for name, values in saved().items() if values.get("PROJECT_DIR")}
    return {name: os.path.realpath(folder) for name, folder in found.items() if folder}


def find_here():
    """The old project that the current folder is in, unless a new one is nearer. None if there is none."""
    try:
        return _around(os.path.realpath(os.getcwd()))
    except FileNotFoundError:   # the folder was deleted
        return None


def named(word):
    """The old project that a folder such as . or ~/ws/app stands for, None if there is none. As project.find() does it
    for new ones: only a word that cannot be a name."""
    folder = os.path.expanduser(word)
    return _around(os.path.realpath(folder)) if ("/" in word or word in (".", "..")) and os.path.isdir(folder) else None


def _around(here):
    new = config.find_here(here)
    if new and new.dir == here:
        return None   # without asking the machine's Docker
    found = {name: folder for name, folder in folders().items() if config.inside(here, folder)}
    name = max(found, key=lambda n: len(found[n]), default=None)
    return None if name is None or (new and len(new.dir) >= len(found[name])) else name


# --- passing commands on

def _with_folder(word):
    """The old project of exactly this folder, for the commands of 0.2 that take one."""
    if not os.path.isdir(word):
        return None
    here = os.path.realpath(word)
    if any(p.dir == here for p in config.all_projects()):
        return None
    return next((name for name, folder in folders().items() if folder == here), None)


def _project(command, args):
    """(old project, arguments without its name) when this command is about one, otherwise (None, args)."""
    first = next((i for i, a in enumerate(args) if not a.startswith("-") and (i == 0 or args[i - 1] not in VALUES.get(command, ()))), None)
    if "--" in args and first is not None and args.index("--") < first:
        first = None   # hm run -- ls
    word = args[first] if first is not None else None
    tool = word is not None and command in ("run", "acp", "window") and config.is_tool(word)
    if tool and args[first + 1:] and config.is_tool(args[first + 1]) and is_old(word):
        tool = False   # a project that is called claude
    if word is not None and not tool:
        rest = args[:first] + args[first + 1:]
        if is_old(word):
            return word, rest
        name = _with_folder(word) if command in ("up", "build", "enter", "shell") and not is_new(word) else None
        if command in ("up", "build"):   # a folder inside of an old project is not that project
            return name, rest if name else args
        name = name or named(word)
        if name:
            return name, rest
        # hm set memory=8g and hm git github have no name in them either.
        if not (command == "set" and "=" in word or command == "git" and word in GIT):
            return None, args
    if command in ("up", "down", "accounts", "config", "build"):   # these need a name
        name = find_here() if command in ("down", "accounts", "config") else None
        if name:
            raise HmError(f"{name} is a project of your old setup (hm 0.2). " + (_answer("stop", name) if command == "down" else f"This command needs its name: hm {command} {name}"))
        return None, args
    return find_here(), args


def _in_0_2(command, args):
    """(command, arguments) as 0.2 knows them, or None when it has nothing like that."""
    if command in ("run", "acp") and args[:1] == ["--new"]:
        args = args[1:]   # 0.2 always makes a new account
    if command == "run" and args[:1] == ["--"]:
        return "enter", args
    if command == "git":
        return ("auth", args) if args[:1] == ["github"] and len(args) == 1 or args[:1] in (["gitea"], ["forgejo"]) and len(args) == 2 else None
    if command == "window":
        tools = [a for i, a in enumerate(args) if not a.startswith("-") and args[i - 1:i] not in (["-n"], ["--name"])]
        return ("run", tools) if tools else ("enter", [])
    return (command, args) if command in PASSED_ON else None


def _answer(command, name):
    """For what 0.2 cannot do. None when the command is not one of those."""
    file = env_file(name)
    return {
        "stop": f"To stop it: hm down {name}. That also removes programs that you installed by hand in it. Code, logins and databases stay.",
        "rm": f"hm {_version()} deletes nothing of the old setup. To stop it: hm down {name}",
        "set": f"To change its settings, edit {file}, then run: hm up {name}\nThen {MADE_AGAIN}" if file.is_file() else
               f"It has no settings file. hm init of 0.2 makes one: {V02} init FOLDER\nIf they are not the settings that it has now, {MADE_AGAIN}",
        "git": f"To log it in to a Git server: hm git {name} github, or gitea URL, or forgejo URL. The rest you set with git itself, in: hm enter {name}",
    }.get(command)


def cut_off(name):
    """This file is there while hm update moves the project, and stays when that is cut off."""
    return config.paths().data_dir / "moving" / f"{name}.unfinished"


def _version():
    return (Path(__file__).resolve().parent.parent / "VERSION").read_text().strip()


def scripts():
    """Which 0.2 the scripts are from. Nothing when this hm does not run from its package."""
    try:
        return (V02.parent / "VERSION").read_text().strip()
    except OSError:
        return ""


def route(argv):
    """Becomes hm 0.2 when the command is about one of its projects. Otherwise it returns, and the new hm goes on."""
    command, args = (argv[0], argv[1:]) if argv else (None, [])
    if command not in (*PASSED_ON, *TRANSLATED) or set(args[:1]) & {"-h", "--help"}:
        return
    if command == "build" and not args and saved():
        name, args = None, []   # it builds the images of every old project; the new hm has none
    else:
        name, args = _project(command, args)
        if name is None:
            return
        found = _in_0_2(command, args)
        if found is None:
            raise HmError(f"{name} is a project of your old setup (hm 0.2). {_answer(command, name)}\n{_to_move(name)}")
        if command not in ("build", "config") and cut_off(name).exists():
            from . import move
            if not move.stays_old(name, start=command != "down"):
                return   # another hm has moved it while this one waited
        if command == "window":
            if not (sys.stdin.isatty() and sys.stdout.isatty()):
                raise HmError("hm window needs a terminal. Over ssh, add -t: ssh -t HOST hm window PROJECT")
            ui.warn(f"{name} is in your old setup (hm 0.2), which has no windows that keep running. This is only for this terminal, and ends with it.")
        command, args = found
        if command in ("up", "build") and not env_file(name).is_file():
            name = folders().get(name, name)   # without a settings file it only knows the folder
    if command in ("run", "enter", "shell") and name:   # not acp: an editor waits, and nobody would read it
        there = elsewhere(name)
        if there:
            ui.warn(there)
    if not V02.is_file():
        raise HmError("The scripts of hm 0.2 are only in the package, and this hm does not run from it. Install the package, see the README.")
    sys.stdout.flush()
    sys.stderr.flush()
    execv(str(V02), [str(V02), command, *([name] if name else []), *args])


def bring_new():
    """What is new in 0.2 goes into every old project that runs, in the same container. The scripts of 0.2 do that with
    each command for one project. When it did not work, such as without network, they say: To try again: hm update. So
    this is only for hm update when you typed it and it has nothing to install, and never for --plan or --finish."""
    if V02.is_file() and any(its.state == "running" for its in containers().values()):
        ui.out(f"Those that run now get what is new in hm {scripts()} if it is missing, without a restart.")
        # What it says about a project goes to stderr. The rest is about hm 0.2 itself, and would confuse here.
        runner([str(V02), "update", "--finish", scripts()], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)


def can_move(name):
    """0.2 allowed names that 0.3 needs for itself, such as tools."""
    try:
        return bool(config.check_name(name))
    except HmError:
        return False


def _to_move(name):
    return f"To move it to the new setup: hm update {name}" if can_move(name) else stays(name)


def stays(name):
    return (f"{name} stays in your old setup, and works there as before. It cannot move under that name, because hm 0.3 "
            + ("uses it: hm update tools is for the coding tools." if name == "tools" else "does not allow it."))


# --- for hm ls and hm init

class Row(NamedTuple):
    name: str
    state: str           # running, stopped or unknown
    since: str | None
    docker: str | None   # ready, starting, not answering, stopped, unknown, or None without one
    folder: str
    version: str = ""


def rows():
    """What hm ls shows of the old projects"""
    known, made = saved(), _look()
    there, found = made or {}, []
    for name in sorted({**known, **there}):
        values, its = known.get(name, {}), there.get(name)
        wants = (values.get("HM_DOCKER") or "1") == "1"
        folder = values.get("PROJECT_DIR") or (its.folder if its else "") or "?"
        if its:   # hm up --no-docker makes one without, whatever its settings say
            found.append(Row(name, its.state, its.since, its.docker, folder, its.version))
        else:
            state = "unknown" if made is None else "stopped"
            found.append(Row(name, state, None, state if wants else None, folder))
    return found


def try_command(name):
    """hm init for a second clone of an old project, with the same image and packages."""
    values, more = saved().get(name, {}), []
    image, packages = values.get("HM_BASE_IMAGE", ""), values.get("HM_PACKAGES", "").split()
    try:
        if image and config.check_image(image) != config.PRESETS["node"]:   # that is what hm init takes anyway
            more += ["--image", image]
        if packages:
            more += ["--packages", " ".join(map(config.check_package, packages))]
    except HmError:   # a value that hm init would refuse too
        pass
    return f"hm init ~/ws/{name}-try --repo URL" + "".join(f" {shlex.quote(word)}" for word in more)


def _second_clone(name):
    file = env_file(name)
    return ((f"To change its settings, edit {file}, then run: hm up {name}\nThen {MADE_AGAIN}\n" if file.is_file() else "")
            + f"To try the new setup, use a second clone in another folder: {try_command(name)}\n"
            + _to_move(name))


def check_folder(folder):
    """A folder belongs to one side only: the agents of both would overwrite each other's work."""
    for name, its in folders().items():
        if config.inside(folder, its) or config.inside(its, folder):
            where = "is" if folder == its else "is inside the folder of" if config.inside(folder, its) else "is around the folder of"
            raise HmError(f"{folder} {where} {name}, a project of your old setup (hm 0.2). {_second_clone(name)}")


def check_name(name):
    if is_old(name):
        raise HmError(f"{name} is a project of your old setup (hm 0.2). {_second_clone(name)}")
    if is_name(name) and not is_new(name) and _left_behind(name):
        raise HmError(f"{name} was a project of your old setup (hm 0.2), and its logins and data are still there. To go on with them: "
                      f"{V02} init FOLDER --name {name}\nFor a new project, pick another name with --name.")


def _left_behind(name):
    """hm down of 0.2 removes the containers. Without a settings file, only the volumes still show that there was a project.
    A new one with its name would look like the old one without its logins. hm up of 0.2.6 even says to use that name,
    with hm init, when the project has to leave your home folder."""
    volume = f"hm-{name}_git-auth"
    try:
        code, out = docker.old_try(["inspect", "--type", "volume", "-f", "{{.Name}}", volume])
    except HmError:   # there is no Docker
        return False
    return code == 0 and out.strip() == volume


def ports():
    """[(name, address, port of this machine)], also of projects that do not run now"""
    found = []
    for name, values in saved().items():
        for word in values.get("HM_PORTS", "").split():
            # 3000, 8080:3000, 127.0.0.1:8080:3000 and ranges such as 3000-3005:3000-3005, maybe with /tcp
            m = re.fullmatch(r"(?:(\d+\.\d+\.\d+\.\d+):)?(\d+)(?:-(\d+))?(?::[\d-]+)?(/tcp)?", word)
            if m:
                last = min(int(m[3] or m[2]), 65535)
                address = m[1] or ("0.0.0.0" if ":" in word else "127.0.0.1")
                found += [(name, address, port) for port in range(int(m[2]), last + 1)]
    return found
