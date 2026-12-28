"""hm ls, hm set, hm stop and hm rm."""
import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

from . import config, docker, plan, project, ui
from .errors import HmError

SIGNS = {"running": "on", "unfinished": "half", "stopped": "off"}
COLOURS = {"running": "green", "unfinished": "yellow", "stopped": "dim"}
DOCKER_COLOURS = {"ready": "green", "starting": "yellow", "not answering": "red"}


def add_yes(parser):
    parser.add_argument("-y", "--yes", action="store_true", help="do not ask")


# --- hm ls

# Everything that is only known inside. The project can answer what it likes, so all of it is checked.
INSIDE = """
echo "memory $(cat /sys/fs/cgroup/memory.current 2>/dev/null) $(sed -n 's/^inactive_file //p' /sys/fs/cgroup/memory.stat 2>/dev/null)"
for f in /home/dev/.hm/used/*; do echo "account ${f##*/}"; done
! command -v docker >/dev/null || timeout 5 docker ps --format 'service {{.Names}}' 2>/dev/null
true"""


def states():
    """Two functions that say of a project: "running", "stopped", or "unfinished" when its setup failed; and since
    when it runs, for example "3 hours", or None."""
    code, text = docker.try_run(["ps", "-a", "--filter", "label=hm.role=project", "--format", "{{.Names}}\t{{.State}}\t{{.Status}}"])
    if code != 0:
        docker.info()   # says what to do when Docker cannot be reached
        raise HmError(f"Docker does not list the projects. {docker.reason(text)}")
    found = {name: status.partition(" (")[0].removeprefix("Up ").lower() for name, state, status in
             (line.split("\t", 2) for line in text.splitlines()) if state == "running"}
    return (lambda p: "unfinished" if project._unfinished(p).exists() else "running" if p.container in found else "stopped",
            lambda p: found.get(p.container))


def docker_states(shown, state, since):
    """{name: state of the project's own Docker}, None for a project without one. Asks all at once, as one that hangs
    takes seconds. Only the exit code counts, because a project can answer what it likes."""
    def ask(p):
        if not p.docker:
            return None
        if state(p) != "running":
            return "stopped"
        code, _ = docker.try_run(plan.exec_args(p, ["docker", "version", "--format", "{{.Server.Version}}"], tty=False, cwd="/", interactive=False), timeout=5)
        return "ready" if code == 0 else "starting" if "second" in since(p) else "not answering"
    with ThreadPoolExecutor(16) as pool:
        return dict(zip([p.name for p in shown], pool.map(ask, shown)))


def _facts(p, state, since, inner):
    return {"name": p.name, "state": state(p), "isolated": p.isolated, "docker": p.docker, "folder": None if p.isolated else p.dir,
            "running_for": since(p) if state(p) == "running" else None, "docker_state": inner[p.name]}


def _more(p, state):
    """What hm ls PROJECT adds."""
    more = {"path_inside": p.code_dir, "image": p.image, "packages": p.packages, "memory": p.memory,
            "ports": [dict(zip(("address", "port", "port_inside"), config.port_parts(port))) for port in p.ports]}
    if state != "running":
        return more
    _, text = docker.try_run(plan.exec_args(p, ["sh", "-c", INSIDE], tty=False, cwd="/", interactive=False))
    memory = re.search(r"(?m)^memory (\d{1,18}) (\d{1,18})$", text)
    accounts = re.findall(rf"(?m)^account ((?:{'|'.join(config.TOOLS)})@[A-Za-z0-9][A-Za-z0-9_-]{{0,63}})$", text)
    services = re.findall(r"(?m)^service ([A-Za-z0-9][A-Za-z0-9_.-]{0,100})$", text)
    return {**more, "memory_used": max(0, int(memory[1]) - int(memory[2])) if memory else None, "accounts": sorted(accounts),
            "sessions": project.sessions(p), "services": sorted(services)}


def ls_parser():
    ap = ui.Parser(prog="hm ls", usage="hm ls [PROJECT] [--isolated] [--json] [-q]", description="Lists your projects. With PROJECT it shows that one in full: "
                   "settings, ports, memory, and what is running in it.", examples=(("hm ls app", "one project in full"), ("hm ls --json", "for scripts")))
    ap.add_argument("project", nargs="?", metavar="PROJECT", help="show only this one, in full")
    ap.add_argument("--isolated", action="store_true", help="only isolated projects")
    ap.add_argument("--json", action="store_true", help="for scripts: everything as JSON")
    ap.add_argument("-q", "--quiet", action="store_true", help="only the names")
    return ap


def ls(argv):
    a = ls_parser().parse_args(argv)
    found = [project.find(a.project)] if a.project else [p for p in config.all_projects() if p.isolated or not a.isolated]
    if a.quiet:
        for p in found:
            ui.out(p.name)
        return
    state, since = states()
    inner = docker_states(found, state, since)
    if a.json:
        facts = [_facts(p, state, since, inner) | (_more(p, state(p)) if a.project else {}) for p in found]
        ui.out(json.dumps(facts[0] if a.project else facts, indent=2))
    elif a.project:
        show(found[0], state(found[0]), since(found[0]), inner[found[0].name])
    elif not found:
        ui.say("No isolated projects. Make one with: hm init --isolated" if a.isolated else "No projects yet. Make one with: hm init")
    else:
        normal, isolated = [p for p in found if not p.isolated], [p for p in found if p.isolated]
        if normal:
            _table(normal, isolated, state, since, inner)
        if normal and isolated:
            ui.out()
        if isolated:
            if not a.isolated:
                ui.title("Isolated")
            _table(isolated, normal, state, since, inner)


def _running(state, since):
    return (f"running ({since})" if state == "running" and since else state, COLOURS[state])


def _table(shown, others, state, since, inner):
    rows, beside = ([[p.name, _running(state(p), since(p)), (inner[p.name] or "no", DOCKER_COLOURS.get(inner[p.name], "dim")), "(inside)" if p.isolated else ui.home(p.dir)] for p in these]
                    for these in (shown, others))
    ui.table(("PROJECT", "STATE", "DOCKER", "FOLDER"), rows, signs=[SIGNS[state(p)] for p in shown], beside=beside)


def show(p, state, since, inner):
    more = _more(p, state)
    ui.title(p.name)
    memory = "no cap" if p.memory == "none" else f"{p.memory} at most"
    if more.get("memory_used") is not None:
        memory += f", {more['memory_used'] / (1 << 30):.1f} GB in use"
    services = more.get("services")
    rows = [("State", _running(state, since)),
            ("Code", f"only inside, in {p.code_dir}" if p.isolated else ui.home(p.dir)),
            ("Image", p.image + (f" plus {' '.join(p.packages)}" if p.packages else "")),
            ("Docker", (inner or "no") + (f", running: {', '.join(services)}" if services else "")),
            ("Memory", memory),
            ("Ports", ", ".join(f"{x['address']}:{x['port']} -> {x['port_inside']}" for x in more["ports"]) or "none")]
    if "accounts" in more:
        rows += [("Accounts", ", ".join(more["accounts"]) or "none used yet"), ("Running", ", ".join(more["sessions"]) or "nothing")]
    ui.fields(rows)
    if state == "unfinished":
        ui.warn(f"{p.name} is not ready: its setup did not finish. To try again: hm enter {p.name}")
    elif state == "stopped" and not docker.inspect(p.container):
        ui.note(f"Its next start sets {p.name} up, which takes a few minutes: hm window {p.name}")
    elif state == "stopped":
        ui.note(f"{p.name} starts by itself when you use it: hm window {p.name}")


# --- hm set

FIXED = {"name": "Make a new project for that", "folder": "Make a new project for that", "image": "To use another one, make a new project",
         "docker": "Make a new project for that", "isolated": "Make a new project for that"}


def set_parser():
    ap = ui.Parser(prog="hm set", usage="hm set [PROJECT] [SETTING=VALUE...] [--yes]", description="Changes settings of a project. Nothing in it is restarted. "
                   "Without a setting it shows the ones that you can change.",
                   examples=(("hm set app memory=8g", "the project and its Docker get at most 8 GB; none takes that away"),
                             ("hm set app port+=3000", "opens port 3000, only for this machine"), ("hm set app port+=8080:3000", "the same, as port 8080 here"),
                             ("hm set app port+=0.0.0.0:3000:3000", "open to your network"), ("hm set app port-=3000", "closes it")),
                   epilog="With less memory than the project uses now, programs in it are cut off, so hm asks first.")
    ap.add_argument("words", nargs="*", metavar="SETTING")
    add_yes(ap)
    return ap


def set_(argv):
    a = set_parser().parse_args(argv)
    words = list(a.words)
    p = project.find(words.pop(0) if words and "=" not in words[0] else None)
    if not words:
        used = {n for port in p.ports for n in config.port_parts(port)[1:]}
        ui.table(("SETTING", "NOW", "TO CHANGE IT"), [["memory", p.memory, f"hm set {p.name} memory=8g"],
                                                       ["port", " ".join(map(str, p.ports)) or "none", f"hm set {p.name} port+={next(n for n in range(3000, 65536) if n not in used)}"]])
        return
    if len(set(words)) < len(words) or sum(word.startswith("memory=") for word in words) > 1:
        raise HmError("The same setting is there twice. Nothing was changed.")
    after = replace(p, ports=list(p.ports))
    changes = [_change(after, word) for word in words]   # all are checked before the first one is made
    for key, _, size in changes:
        if key == "memory" and size != "none":
            _ask_about_memory(p, size, a.yes)
    for key, sign, value in changes:
        if key == "memory":
            project.set_memory(p, value)
            ui.done(f"{p.name} has no memory cap now." if value == "none" else f"{p.name} can use {value} of memory now.")
        elif sign == "+=":
            project.add_port(p, value)
            address, outside, inside = config.port_parts(value)
            where = "" if address == "127.0.0.1" else ", also from other machines"
            ui.done(f"Port {inside} of {p.name} is open at {address}:{outside}{where}.")
        else:
            project.remove_port(p, value)
            ui.done(f"Port {value} of {p.name} is closed.")


def _change(p, word):
    """(setting, sign, value), checked. Changes only p, which is a copy: the next word can depend on this one."""
    m = re.fullmatch(r"([a-z_-]*[a-z_])(\+=|-=|=)(.*)", word)
    key, sign, value = m.groups() if m else (word, "", "")
    if key in ("packages", "package"):
        raise HmError(f"Install packages in the project, and hm keeps them: hm run {p.name} -- sudo apt-get install NAME\nNothing was changed.")
    if key in FIXED:
        raise HmError(f"The setting '{key}' of a project cannot change later, so nothing was changed. {FIXED[key]}: hm init")
    if key == "memory" and sign == "=":
        return key, sign, config.check_memory(value)
    if key in ("port", "ports") and sign == "+=":
        port, inside = config.check_port(value), config.port_parts(value)[2]
        if any(config.port_parts(old)[2] == inside for old in p.ports):
            raise HmError(f"Port {inside} of {p.name} is already open. Close it first: hm set {p.name} port-={inside}")
        project.check_free(port)
        p.ports.append(port)
        return "port", sign, port
    if key in ("port", "ports") and sign == "-=":
        inside = config.port_parts(value)[2]
        found = [old for old in p.ports if config.port_parts(old)[2] == inside and (":" not in value or value == str(old))]
        if not found:
            raise HmError(f"Port {value} of {p.name} is not open. See: hm set {p.name}")
        p.ports.remove(found[0])
        return "port", sign, value
    if key in ("memory", "port", "ports"):
        raise HmError(f"That is not how to change '{key}'. Use memory=8g, memory=none, port+=3000 or port-=3000. Nothing was changed.")
    raise HmError(f"There is no setting '{key}'. You can change memory and port, see: hm set --help\nNothing was changed.")


def _ask_about_memory(p, size, yes):
    used = project.memory_in_use(p)   # the kernel stops programs until the rest fits
    if used is not None and used <= config.memory_bytes(size):
        return
    now = (f"hm cannot see how much memory {p.name} uses now. If it is more than {size}," if used is None else
           f"{p.name} uses {used / (1 << 30):.1f} GB of memory now, which is more than {size}. If you go on,")
    ui.confirm([f"{now} programs in it are cut off until the rest fits.", *running_lines(p)], yes)


# --- hm stop, hm rm

def running_lines(p):
    now = project.sessions(p)
    return [f"Running in it now, and cut off by this: {', '.join(now)}"] if now else ["No tool or shell is running in it."]


def stop_parser():
    ap = ui.Parser(prog="hm stop", usage="hm stop [PROJECT] [--yes]", description="Stops a project, with everything that runs in it. Nothing is lost: "
                   "it starts again when you use it.")
    ap.add_argument("project", nargs="?", metavar="PROJECT", help="default: the project of this folder")
    add_yes(ap)
    return ap


def stop(argv):
    a = stop_parser().parse_args(argv)
    p = project.find(a.project)
    if not project._running(docker.inspect(p.container)):
        project.stop(p)   # its ports, if only the project itself was stopped
        ui.done(f"{p.name} is not running.")
        return
    ui.confirm([f"This stops {p.name}, with everything that runs in it.", *running_lines(p)], a.yes)
    project.stop(p)
    ui.done(f"{p.name} is stopped. It starts again when you use it: hm window {p.name}")


def rm_parser():
    ap = ui.Parser(prog="hm rm", usage="hm rm [PROJECT] [--yes]", description="Removes a project: its home folder, Git logins, and the images and data of its Docker. "
                   "Your own folder with the code stays. An isolated project keeps its code inside, so that is removed too.")
    ap.add_argument("project", nargs="?", metavar="PROJECT", help="default: the project of this folder")
    add_yes(ap)
    return ap


def rm(argv):
    a = rm_parser().parse_args(argv)
    p = project.find(a.project)
    gone = "its home folder, installed packages, Git logins" + (", and the images and data of its Docker" if p.docker else "")
    if p.isolated:
        lines = [f"This removes the isolated project {p.name} for good: ITS CODE, its accounts, {gone}.",
                 "The code exists only there. Push or copy out what you want to keep first."]
    else:
        lines = [f"This removes {p.name}: {gone}.", f"Your code in {ui.home(p.dir, sys.stderr)} and the shared accounts stay."]
    ui.confirm([*lines, *running_lines(p)], a.yes)
    project.remove(p)
    ui.done(f"{p.name} is removed.")
