"""hm update PROJECT moves one project of hm 0.2 to the new setup. hm update --undo PROJECT takes it back.

One file decides which side a project is on: with projects/NAME.json it is new, without it old. A move
writes that file last, and going back sets it aside first. So wherever this is cut off, the project is on
one side, and running the same command again finishes it. Both sides use the same folder, so before one of
them starts, the other one is stopped.

Nothing old is deleted or changed: containers, volumes and the .env file stay, for the way back. This is the
only module that may stop or start something in the machine's Docker, and only the two containers of the
project that you said yes to."""
import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import time

from . import accounts, config, disk, docker, old, plan, project, setup, tools, ui, versions
from .errors import HmError
from .ui import clean, say

OLD_IMAGE = "node:24-trixie"      # what 0.2 used when nothing was chosen
SMALL_IMAGE = "debian:13-slim"    # only when no image of 0.2 is left to read a volume with
ACCOUNTS = "hm-accounts"
LOOKS = "harness-manager.looks-for"   # label of the short-lived containers that read a volume, with the name of the project
STOP_SECONDS = "60"               # Docker's own 10 are short for a database in the private Docker
WAIT = 90                         # seconds that the private Docker gets to answer
LOOK = 10                         # seconds for looking through the project folder
TOOL = re.compile(r"(^|/|\s)(claude|claude-agent-acp|qwen|agy)(\s|$)")
SHELL = re.compile(r"-?(/\S*/)?(bash|zsh|fish)(\s|$)")
# A sign-in is renewed while it is used, and that ends every copy of it. So these never leave the old side,
# not even for a moment. API keys, such as in Qwen's .env, are not like that. As TOOL: names in an account.
SIGN_INS = {"claude": (".credentials.json*",),
            "qwen": ("oauth_creds*", "subscription_credentials*", "mcp-oauth-tokens*"),
            "agy": (".gemini/oauth_creds*", ".gemini/mcp-oauth-tokens*", ".gemini/antigravity-cli/*oauth-token*")}
CACHES = {"agy": (".cache", ".npm")}   # agy has the account as its home folder
runner = subprocess.run   # for the scripts of hm 0.2; tests replace it


# --- from the old settings to the new ones

def convert(name, values):
    """(Project, notes) from the settings of 0.2. Raises HmError when the project cannot be moved.
    A bad port, package or memory size is only left out, and the notes say so."""
    config.check_name(name)
    folder, notes = values.get("PROJECT_DIR", ""), []
    if not os.path.isabs(folder):
        raise HmError("its settings do not name a project folder.")
    real = config.check_folder(folder)
    if real != folder:
        raise HmError(f"its folder {folder} is a link to {real} now. Put the folder back, or change PROJECT_DIR in {old.env_file(name)}.")
    if not os.path.isdir(real):
        raise HmError(f"its folder {real} does not exist.")
    p = config.Project(name, real, config.check_image(values.get("HM_BASE_IMAGE") or OLD_IMAGE), extra={"from": "0.2"})
    p.docker = (values.get("HM_DOCKER") or "1") == "1"
    for word in values.get("HM_PACKAGES", "").split():
        try:
            p.packages.append(config.check_package(word))
        except HmError as e:
            notes.append(f"Package left out: {e}")
    inside = {}
    for word in values.get("HM_PORTS", "").split():
        try:
            port = _port(word)
            address, outside, number = config.port_parts(port)
            if number in inside:
                if port != inside[number]:
                    notes.append(f"Port {word} is left out: port {number} of the project can be open only once, and is so as {inside[number]}.")
                continue
            inside[number] = port
            p.ports.append(port)
            if address != "127.0.0.1":
                notes.append(f"Port {outside} is open to your network, as in 0.2. To close it later: hm set {name} port-={number}" + (
                    f". This machine has {_firewall()} on, and in the new setup that counts: {ALLOW[_firewall()].format(outside)}" if _firewall() else ""))
        except HmError as e:
            notes.append(f"Port {word} is left out: {e}")
    try:
        p.memory = _memory(values, p.docker)
    except HmError as e:
        notes.append(f"No memory cap: {e}")
    return p, notes


def _port(word):
    word = word.removesuffix("/tcp")
    if word.count(":") == 1:   # 0.2 opened 8080:3000 on every address. In 0.3 that form is for this machine only.
        word = f"0.0.0.0:{word}"
    address, outside, inside = config.port_parts(word)
    return inside if address == "127.0.0.1" and outside == inside else config.check_port(word)


def _memory(values, with_docker):
    """The project and its Docker had a cap each, and now share one container."""
    caps = [values.get("HM_MEM") or "none"] + ([values.get("DOCKER_MEM") or "none"] if with_docker else [])
    sizes = [config.memory_bytes(c) for c in caps]
    if None in sizes:
        return "none"
    total = sum(sizes)
    return f"{total >> 30}g" if total % (1 << 30) == 0 else f"{total >> 20}m"


ALLOW = {"ufw": "sudo ufw allow {}/tcp",
         "firewalld": "sudo firewall-cmd --add-port={0}/tcp, and the same with --permanent"}


def _firewall():
    """Docker's own rules, which 0.2 used, go around ufw and firewalld. A port of a new project does not."""
    with contextlib.suppress(OSError):
        if re.search(r"(?m)^ENABLED=yes", open("/etc/ufw/ufw.conf").read()):
            return "ufw"
    return "firewalld" if setup._systemd() and setup._is_active("firewalld") else ""


def _new_settings(name, there):
    """(Project, notes, whether it was in the new setup before)"""
    file = old.env_file(name)
    if file.is_file():
        values = old.read_env(file)
    else:   # hm up DIR made it, without saving anything
        main = there.get(f"hm-{name}")
        if not main:
            raise HmError(f"{name} has no settings file and is not in Docker, so hm does not know its folder. Nothing was changed.")
        values = {"PROJECT_DIR": main["folder"], "HM_DOCKER": str(int(f"hm-{name}-docker" in there))}
    try:
        p, notes = convert(name, values)
        if config.aside_file(name).is_file():
            back = config.load(name, config.aside_file(name))
            if back.dir != p.dir:
                raise HmError(f"it was in the new setup before with the folder {back.dir}, and has {p.dir} now. hm cannot change that. "
                              f"Put the folder back, and that name into {file}.")
            return back, [], True
        for q in config.all_projects():
            if not q.isolated and q.dir == p.dir:
                raise HmError(f"the new project {q.name} has the same folder.")
            for port in p.ports:
                clash = next((o for o in q.ports if config.port_parts(o)[1] == config.port_parts(port)[1]), None)
                if clash is not None:
                    notes.append(f"Port {config.port_parts(port)[1]} of this machine belongs to the new project {q.name}, so {name} cannot open it. "
                                 f"To close it there first: hm set {q.name} port-={config.port_parts(clash)[2]}")
    except HmError as e:
        raise HmError(f"{name} cannot move: {e}\nIt goes on in the old setup. Nothing was changed.") from None
    if not file.is_file():
        notes.append(f"0.2 did not save which image it was made from, so it gets {p.image}")
    around = [n for n, folder in {**{q.name: q.dir for q in config.all_projects() if not q.isolated}, **old.folders()}.items()
              if n != name and folder != p.dir and config.inside(p.dir, folder)]
    if around:
        notes.append(f"It is inside the folder of {around[0]}. Agents there could put a link in its place, and get at a folder of yours through it. "
                     "Move one of the two folders if you can. The project does not start by itself when this machine starts")
    return p, notes, False


# --- what there is

def _old_side(name):
    there = old.sides(name)
    if there is None:
        raise HmError("This machine's own Docker does not answer, and the old project is in it. Try: sudo systemctl start docker. Nothing was changed.")
    return there


def _working(name, there):
    """["claude", "bash"]: what runs in the old project. One that Docker cannot look into counts as busy."""
    if not there.get(f"hm-{name}", {}).get("running"):
        return []
    found = []
    code, out = docker.old_try(["top", f"hm-{name}", "-eo", "pid,args"])
    for line in out.splitlines()[1:] if code == 0 else ["0 something"]:
        command = line.strip().partition(" ")[2].strip()
        m, shell = TOOL.search(command), SHELL.match(command)
        found += [m[2].removesuffix("-agent-acp")] if m else [shell[2]] if shell else ["something"] if code else []
    return sorted(set(found))


def _old_volumes(name, there):
    """Names of the volumes in its private Docker; None when hm cannot look, because that does not run."""
    if not all(there.get(c, {}).get("running") for c in (f"hm-{name}", f"hm-{name}-docker")):
        return None
    code, out = docker.old_try(["exec", f"hm-{name}", "timeout", "10", "docker", "volume", "ls", "-q"])
    return [v for v in out.split() if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,80}", v) and not re.fullmatch(r"[0-9a-f]{64}", v)] if code == 0 else None


def _strangers(folder):
    """(files, whether hm looked at all of them): files in the project folder that do not belong to you, such as ./pgdata.
    Containers of a project made them, as a user that the other side does not have, so nothing there can open them."""
    found, until, me = [], time.monotonic() + LOOK, os.getuid()
    for at, dirs, files in os.walk(folder):
        if len(found) > 100 or time.monotonic() > until:
            return sorted(found), False
        for name in list(dirs) + files:
            path = os.path.join(at, name)
            with contextlib.suppress(OSError):
                if os.lstat(path).st_uid != me:
                    found.append(os.path.relpath(path, folder))
                    if name in dirs:
                        dirs.remove(name)   # the folder says it for all that is in it
    return sorted(found), True


def _some(names, most=5):
    return ", ".join(names[:most]) + (f" and {len(names) - most} more" if len(names) > most else "")


def _nobody_can_open(folder, where="here"):
    found, whole = _strangers(folder)
    return ([f"  These in the project folder, because containers of the other side made them: {_some(found)}",
             f"  They stay where they are, but nothing {where} can open them. Export a database first, and use that. "
             "Of other files, sudo chown makes them yours."] if found else []) + (
        [] if whole else ["  hm did not look at the whole project folder, because it is large. There may be more files that nothing "
                          f"{where} can open."])


# --- hm update PROJECT

def move(name, yes=False, stop_running=False):
    if old.is_name(name) and old.is_new(name):
        return _is_there(config.load(name), yes)
    if not old.is_old(name):
        raise HmError(f"No project called '{name}'. See: hm ls")
    if not old.can_move(name):
        raise HmError(f"{old.stays(name)} Nothing was changed.")
    there = _old_side(name)
    p, notes, again = _new_settings(name, there)
    info = docker.info()
    if not docker.remapped(info):
        raise HmError("hm's own Docker service is not ready. Run: hm setup")
    versions.own_guest()
    project.check_profile(p, project.this_host(info))
    disk.check()
    working = _working(name, there)
    volumes = _old_volumes(name, there)
    lines = _lines(p, notes, again, there, working, volumes)
    if working and yes and not stop_running:
        for line in lines:
            say(line)
        raise HmError(f"In {name} now: {', '.join(working)}. Wait until that is finished, or add --stop-running. Nothing was changed.")
    ui.confirm(lines, yes)
    with setup.hangups():
        size = _get_ready(p, there)
        with project.lock(p):
            moved = None
            if not config.exists(name):
                _ask_again(name, working, yes, stop_running)
                moved = _move(p, again, size)
    if moved is None:   # another hm did it while this one waited
        return _is_there(config.load(name), yes)
    _done(p, *moved, *([] if again or not p.docker else [_import_first(volumes)]))


def _lines(p, notes, again, there, working, volumes):
    ports = " ".join(map(str, p.ports)) or "none"
    lines = [f"This moves {p.name} from the old setup (hm 0.2) to the new one.", "",
             f"  Folder {p.dir}, image {p.image}{' plus ' + ' '.join(p.packages) if p.packages else ''}",
             f"  Docker {'yes' if p.docker else 'no'}, memory {'no cap' if p.memory == 'none' else p.memory}, ports {ports}",
             *(f"  Note: {n}" for n in notes), "", "Comes along:", "  Your code. It is the same folder.",
             "  Settings, API keys and conversations of Claude, Qwen and Antigravity. Nothing that you have in the new setup is replaced."]
    if again:
        lines += [f"  It was in the new setup before, and goes on there as you left it: Git logins, databases, programs. What you changed in its "
                  "settings, Git logins, conversations with workers of acpx and databases in the old setup since then does not come along."]
    else:
        lines += ["  Its Git logins and Git settings.", "  Conversations with workers of acpx, and your settings for it.", "  Claude's notes about it."]
    lines += ["", "Does not come along:", "  Sign-ins of Claude, Qwen and Antigravity. Sign in once in the new setup; all new projects share that."]
    if p.docker or f"hm-{p.name}-docker" in there:
        lines.append("  Databases, images and containers in its private Docker" + (f". It has these volumes: {_some(volumes, 10)}" if volumes else "") + ".")
        lines.append("  Save what you need before you go on: hm help migrate, step 3")
    lines += ["  Programs and files in it that are outside of the project folder.", *_nobody_can_open(p.dir), "",
              f"The old {p.name} stops" + (f", and with it what runs in it now: {', '.join(working)}." if working else ". No tool is running in it."),
              *([] if there else ["  (Nothing of it is set up in Docker now.)"]),
              f"Nothing of it is deleted. To go back at any time: hm update --undo {p.name}"]
    if p.docker and not again:
        lines.append("Services of docker compose are at localhost then, no longer at docker.")
    return lines


def _get_ready(p, there):
    """What takes long, while the old project goes on and all its commands work. Returns the size of the old accounts."""
    ui.step(f"Getting what the new {p.name} needs. The old one goes on meanwhile.")
    try:
        tools.ensure_tools()
        project.get_image(p.image)
        with ui.busy("Looking how much there is to copy"):
            size = _size(p.name, ACCOUNTS, _image(p.name, there)) if _has_volume(ACCOUNTS) else 0
        disk.check()   # again, after the downloads
        disk.check(2 * size, config.paths().data_dir)   # packed and unpacked at the same time
        return size
    except (HmError, KeyboardInterrupt) as e:
        _no_leftovers(p.name)
        problem = str(e).removesuffix("Nothing was changed.").rstrip() or "Interrupted."
        raise HmError(f"{problem}\n{p.name} did not move, and goes on in the old setup as before.") from None


def _size(name, volume, image):
    leave_out = [f"--exclude=./{tool}/*/{path}" for tool in CACHES for path in CACHES[tool]]
    out = _look_into(name, volume, image, 'du -sk "$@" .', leave_out)[1]   # it also fails when a file goes away meanwhile
    m = re.search(r"(?m)^(\d+)\s+\.$", out)
    if not m:
        raise HmError(f"hm could not see how large the volume {volume} is: {out.strip()}")
    return int(m[1]) << 10


def _ask_again(name, asked, yes, stop_running):
    """The downloads can take minutes. What was started since the question is not cut off without another one."""
    new = [tool for tool in _working(name, _old_side(name)) if tool not in asked]
    if not new or stop_running:
        return
    if yes or not sys.stdin.isatty():
        raise HmError(f"In {name} since then: {', '.join(new)}. Wait until that is finished, or add --stop-running. Nothing was changed.")
    ui.confirm([f"This was started in {name} since you were asked: {', '.join(new)}. It stops as well, now."], False)


def _is_there(p, yes):
    """It is in the new setup by its settings. Only the old side can be wrong, when someone started it by hand."""
    if not p.extra.get("from"):
        say(f"{p.name} is a project of the new setup. There is nothing to move.")
        return
    if old.running(p.name):
        project.ensure_reachable(p)   # before the question: without hm's Docker, neither side would run
        working = _working(p.name, old.sides(p.name) or {})
        ui.confirm([f"{p.name} is in the new setup, but the old one runs as well. Someone started it by hand.",
                         "This stops the old one" + (f", and with it: {', '.join(working)}." if working else ".")], yes)
        with setup.hangups(), project.lock(p):
            _stop_old(p.name)
    _forget(p.name)
    project.ensure_running(p)
    ui.done(f"{p.name} is in the new setup, and runs. To take it back: hm update --undo {p.name}")


def _before(name, there):
    """How the old side was: the containers that ran, and those that hm began to stop. From now, and from the file of
    a move that was cut off. A private Docker is in it also when only its container is gone."""
    was = {"running": [c for c in there if there[c]["running"]], "stopping": []}
    with contextlib.suppress(OSError, ValueError, TypeError, AttributeError):
        saved = json.loads(old.cut_off(name).read_text())
        for key in was:
            was[key] += [c for c in saved.get(key) or [] if (c in there or c == f"hm-{name}-docker") and c not in was[key]]
    return was


def _move(p, again, size):
    """Everything after the questions, inside the lock. When a step fails, the old project starts again."""
    name, file = p.name, old.cut_off(p.name)
    there = _old_side(name)
    was, new_runs = _before(name, there), file.exists()

    def remember(stopping=None):
        was["stopping"] += [stopping] if stopping else []
        config.write_private(file, json.dumps(was))
    try:
        remember()
        if new_runs:   # its setup may even go on: a kill ends only hm itself
            _stop_new(name)
        with ui.busy(f"Stopping the old {name}"):
            _stop_old(name, remember)
        fresh = not again and (docker.inspect(p.container) is None or project._unfinished(p).exists())
        with ui.busy("Copying settings and conversations" + (f", {size / disk.GB:.1f} GB. The old {name} is stopped meanwhile" if size > disk.GB else "")):
            differ, sign_in = _copy(name, there, fresh)
        new_runs = True
        project._ensure(p)
        if not again:
            _copy_notes(p)
        if old.running(name):
            raise HmError(f"Someone started the old {name} meanwhile.")
        if again:
            config.rename(config.aside_file(name), config.settings_file(name))
        else:
            config.save(p)   # from here on it is a new project
    except (Exception, KeyboardInterrupt) as e:
        with setup.finishing(f"hm is starting the old {name} again. Please wait, this can take two minutes."):   # first of all: a second Ctrl-C can come at once
            if not config.exists(name):
                _back_out(name, was, new_runs, e)
        say(f"{name} has moved. To see that all of it is done: hm update {name}")
        raise
    _forget(name)
    return differ, sign_in


def _back_out(name, was, new_runs, e):
    problem = "Interrupted." if isinstance(e, KeyboardInterrupt) else str(e).replace(f"hm enter {name}", f"hm update {name}")
    if isinstance(e, tarfile.TarError):
        problem = f"The copy could not be read: {e}"
    ui.warn(problem)
    ui.step(f"Going back to the old {name}")
    try:
        if new_runs:
            _stop_new(name)
        _start_again(name, was)
    except (HmError, KeyboardInterrupt) as second:
        raise HmError(f"{name} did not move, and the old one does not run as before: {str(second) or 'this was interrupted.'}\nNothing is lost. To start it when that is solved: hm up {name}") from None
    _forget(name)
    if not isinstance(e, (HmError, OSError, ValueError, tarfile.TarError, KeyboardInterrupt)):
        raise e   # a mistake in hm
    raise HmError(f"{problem}\n{name} did not move. " + ("The old one runs again, as before." if was["running"] else "It stays in the old setup, stopped as before.")
                  + f" To try again: hm update {name}") from None


def _import_first(volumes):
    """An app that starts before the import makes its own tables, and then both get mixed."""
    had = f" The old one had: {_some(volumes, 10)}." if volumes else ""
    when = "Before" if volumes else "Did the old one have databases? Then, before"
    return "" if volumes == [] else f"Its private Docker is empty.{had} {when} the app runs, start only the database and import your export: hm help migrate, step 4."


def _claude_has(file):
    """{what: its entries} in a file of Claude's. None if hm cannot read it: agents write these files, so they can hold anything."""
    try:
        data = json.loads(accounts.read_some(str(file)))
        if str(file).endswith("/settings.json"):
            return {"hooks": dict(data.get("hooks") or {}), "permission rules": dict(data.get("permissions") or {})}
        places = {"": data, **(data.get("projects") or {})}
        return {"MCP servers": {(place, name): its for place, there in places.items() for name, its in (there.get("mcpServers") or {}).items()}}
    except (OSError, ValueError, TypeError, AttributeError, RecursionError):
        return None


def _claude_differs(differ):
    """What is in these files does not work after the move, and a list of names does not tell that. Only what is missing now:
    after a sign-in on both sides, .claude.json is always different."""
    for account in dict.fromkeys(path.split("/")[1] for path in differ if path.startswith("claude/")):
        files, what = [], []
        for file, all_of_it in ((".claude.json", ["MCP servers"]), ("settings.json", ["hooks", "permission rules"])):
            if f"claude/{account}/{file}" in differ:
                had, has = _claude_has(_kept_dir() / "claude" / account / file), _claude_has(f"{accounts._root()}/claude/{account}/{file}") or {}
                missing = all_of_it if had is None else [name for name, its in had.items() if any(has.get(name, {}).get(k) != v for k, v in its.items())]
                files, what = files + [file] * bool(missing), what + missing
        if what:
            ui.note(f"From the old setup, these of Claude are not active in claude@{account}, because it has files of its own already: {', '.join(what)}. Nothing is lost: "
                    f"copy what you miss from {' and '.join(files)} in {_kept_dir()}/claude/{account} into the same file in {accounts._root()}/claude/{account}")


def _done(p, differ, sign_in, docker_note=""):
    ui.done(f"{p.name} is in the new setup now, and runs.")
    if differ:
        ui.note(f"These are in both setups and are not the same: {_some(differ)}. The new setup keeps its own. The old ones are in {_kept_dir()}")
        _claude_differs(differ)
    if docker_note:
        ui.note(docker_note)
    if sign_in:
        ui.note(f"Sign in once more, in the new setup: {', '.join(f'hm run {p.name} {account}' for account in sign_in)}")
    say(f"To work in it: hm window {p.name}\n"
        f"If something is wrong: hm update --undo {p.name}. The old one stays for that, stopped. Do not run docker volume prune -a: "
        "it would delete the old databases. docker network prune and docker container prune make going back harder.")


def _forget(name):
    _no_leftovers(name)
    for file in (old.cut_off(name), _git_tar(name)):
        file.unlink(missing_ok=True)


def _no_leftovers(name):
    """When docker run is cut off before the container starts, --rm does not remove it. Only those: one that runs is not
    removed without -f, and goes away by itself."""
    for container in docker.old_try(["ps", "-aq", "--filter", f"label={LOOKS}={name}", "--filter", "status=created"])[1].split():
        if re.fullmatch("[0-9a-f]+", container):
            docker.old_change(["rm", container])


# --- starting and stopping either side

def _stop_old(name, remember=lambda container: None):
    """remember is told about each container before hm stops it."""
    for container in (f"hm-{name}", f"hm-{name}-docker"):   # what uses the private Docker stops before it
        its = _old_side(name).get(container)
        if its and its["running"]:
            remember(container)
            _stop_container(name, container)
    if any(its["running"] for its in _old_side(name).values()):
        raise HmError(f"The old {name} did not stop.")


def _stop_container(name, container):
    code, out = docker.old_change(["stop", "-t", STOP_SECONDS, container])
    if code != 0:
        raise HmError(f"The old {name} did not stop: {out.strip()}")


def _stop_new(name):
    """Raises when it may still run."""
    try:
        docker.info()
    except HmError:
        if os.path.islink(setup.ENABLED):
            raise HmError(f"hm's own Docker service does not answer, so hm cannot see whether the new {name} runs, and both must not. "
                          "Try: sudo systemctl restart hm-docker") from None
        if setup.still_running():   # hm setup --undo could not stop them, because that Docker did not answer
            raise HmError(f"hm's own Docker service is off, but something in it still runs, maybe the new {name}, and both must not. "
                          "Turn it on again with hm setup, or restart this machine. Then try again.") from None
        return   # hm setup --undo has stopped everything
    names = project._labelled(config.Project(name, "", ""), "container")
    if names:
        docker.run(["stop", "-t", project.STOP_SECONDS, *names], quiet=True)


def stays_old(name, start=True, forget=True):
    """Before an old project is used while cut_off(name) is there. False when it is a new one by now. A move that
    was cut off can have left the new side running, and Docker starts that again with the machine."""
    with project.lock(config.Project(name, "", "")):   # waits for a move that is going on
        if config.exists(name):
            return False
        if old.cut_off(name).exists():
            ui.note(f"Moving {name} was cut off, so it stays in the old setup. To move it: hm update {name}")
            _stop_new(name)
            if start:
                _start_again(name, _before(name, _old_side(name)))
            if forget:
                _forget(name)
            with accounts._staging(None, wait=False):   # removes the copies that were half done
                pass
        return True


# --- hm update --undo PROJECT

def undo(name, yes=False):
    if old.is_name(name) and old.is_new(name):
        p = config.load(name)
        if not p.extra.get("from"):
            raise HmError(f"{name} was made in the new setup, so there is no old one to go back to. Nothing was changed.")
        there = _old_side(name)
        if not there and not old.env_file(name).is_file():
            raise HmError(f"The old {name} is gone: it has no settings file and is not in Docker. Nothing was changed.")
        ui.confirm(_undo_lines(p, there), yes)
        with setup.hangups(), project.lock(p), _going_back(name):
            if config.exists(name):
                _forget(name)
                _stop_new(name)
                try:
                    config.write_private(old.cut_off(name), json.dumps({"running": list(_old_side(name))}))   # so that any command finishes this
                    config.private_dir(config.aside_file(name).parent)
                    config.rename(config.settings_file(name), config.aside_file(name))   # from here on it is an old project
                except OSError as e:
                    _forget(name)
                    raise HmError(f"hm could not write its settings: {e.strerror}. {name} is still in the new setup, stopped. "
                                  f"When that is solved: hm update --undo {name}") from None
    else:
        if not old.is_old(name):
            raise HmError(f"No project called '{name}'. See: hm ls")
        if not _began(name):
            say(f"{name} is in the old setup, and never moved. There is nothing to take back.")
            return
        if not stays_old(name, start=False, forget=False):
            return undo(name, yes)
    with setup.hangups(), project.lock(config.Project(name, "", "")), _going_back(name):
        if not config.exists(name):
            _start_old(name)
            _forget(name)


def _going_back(name):
    return setup.finishing(f"hm is going back to the old {name}. Please wait, this can take two minutes.")


def _began(name):
    """True for an old project that was in the new setup before, or on its way there."""
    try:
        return old.cut_off(name).exists() or config.aside_file(name).exists()
    except HmError:   # a name that 0.3 does not allow
        return False


def _gone(p, there):
    """(what hm looked for in the old one and did not find, more lines about it). docker volume prune -a, for example, takes
    all volumes of a project that has no containers."""
    main, private = f"hm-{p.name}", f"hm-{p.name}-docker"
    with_docker = private in there or (_uses_private_docker(p.name) if main in there else p.docker)
    gone = [what for volume, what in ((f"{main}_docker-data", "databases and images"), (f"{main}_git-auth", "Git logins"),
                                      (ACCOUNTS, "settings, logins and conversations of the tools"))
            if (with_docker or what != "databases and images") and not _has_volume(volume)]
    if main in there:
        return gone, []
    lines, file = ["  Its container is gone, so it is made again. Programs that you installed by hand in it are lost."], old.env_file(p.name)
    values = old.read_env(file) if file.is_file() else {}
    kind = f"{values.get('HM_BASE_IMAGE') or OLD_IMAGE}|{values.get('HM_PACKAGES', '')}"   # as 0.2 names its images
    tag = "latest" if kind == f"{OLD_IMAGE}|" else hashlib.sha256(kind.encode(errors="surrogateescape")).hexdigest()[:12]
    if docker.old_try(["image", "inspect", "-f", "{{.Id}}", f"harness-manager:{tag}"])[0] != 0:
        lines.append(f"  Its image is gone too, so it does not start at once. Run hm build {p.name} after this, then hm update --undo {p.name} again.")
    return gone, lines


def _undo_lines(p, there):
    try:
        now = [*project.sessions(p), *project.services(p)]
    except HmError:
        now = []
    gone, more = _gone(p, there)
    return [f"This takes {p.name} back to the old setup (hm 0.2).", "",
            "  Your code is the same folder, so every change to it stays.",
            f"  These are gone from the old one, and it starts without them: {', '.join(gone)}. The rest is as it was when it moved." if gone
            else "  The old one starts with the databases, logins and settings that it had when it moved.", *more,
            "  What you changed since then in the new one does not come along: settings, Git logins, databases and new conversations. "
            f"It is kept, and hm update {p.name} brings you back to it.",
            *_nobody_can_open(p.dir, "in the old one"), "",
            f"The new {p.name} stops" + (f", and with it what runs in it now: {', '.join(now)}." if now else ". No tool or shell is running in it.")]


def _start_old(name):
    """It was only stopped, so the same containers start again. What was removed since then, 0.2 makes again."""
    there = _old_side(name)
    ui.step(f"Starting the old {name}")
    try:
        if f"hm-{name}" in there:
            was, all_of_it = _before(name, there), {*there, *([f"hm-{name}-docker"] if _uses_private_docker(name) else [])}
            _start_again(name, {**was, "running": sorted({*was["running"], *all_of_it})})
        else:
            _v02("up", name, there)
    except HmError as e:
        raise HmError(f"{name} is in the old setup again, but does not run as it should: {e}\nWhen that is solved: hm update --undo {name}\n"
                      f"Or go to the new one again: hm update {name}") from None
    ui.done(f"{name} is in the old setup again, and runs. To work in it: hm run {name} claude, or hm enter {name}. "
        f"To go to the new setup again: hm update {name}")


def _uses_private_docker(name):
    """hm up --no-docker of 0.2 made a project without one, also when its settings say otherwise."""
    return "DOCKER_HOST=tcp://docker:" in docker.old_try(["inspect", "-f", "{{.Config.Env}}", f"hm-{name}"])[1]


def _start_again(name, was):
    """Starts the old containers that ran, and sees that the private Docker answers. Docker 28.0.4 uses the AppArmor profile
    of a privileged container only when it is made. So on Ubuntu a private Docker that was stopped cannot start there."""
    main, private = f"hm-{name}", f"hm-{name}-docker"
    for container in was["stopping"]:   # when the docker command is cut off, Docker itself goes on stopping it. This waits for that
        if _old_side(name).get(container, {}).get("running"):
            _stop_container(name, container)
    there = _old_side(name)
    stopped = [container for container in (private, main) if not there.get(container, {}).get("running")]
    for container in (private, main):
        if container in was["running"] and container in there and not there[container]["running"]:
            code, out = docker.old_change(["start", container])
            if code != 0:
                raise HmError(f"it does not start: {out.strip()}\nIf that cannot be solved, 0.2 can make its containers again: hm down {name}, then "
                              f"hm up {name if old.env_file(name).is_file() else there[container]['folder']}. Its databases, images and logins stay. "
                              "Programs that you installed by hand in the old container are lost.")
    if main in was["running"] and private in was["running"]:
        if private in there and not _private_docker_answers(name):
            say(f"The private Docker of the old {name} does not start again, so hm makes its container again. That one holds nothing: databases, "
                "images and logins are in volumes, and stay.")
            for args in (["stop", "-t", STOP_SECONDS, private], ["rm", private]):
                code, out = docker.old_change(args)
                if code != 0:
                    raise HmError(f"its private Docker does not answer: {out.strip()}")
            del there[private]
        if private not in there:   # also when this was cut off after the rm
            _make_private_docker(name, there[main]["folder"])
            if not _private_docker_answers(name):
                raise HmError(f"its private Docker does not answer. Its databases are not lost. To see why: docker logs {private}")
        if private in stopped:
            say(f"In the private Docker of the old {name}, only containers with a restart policy started again. For the others: hm enter {name}, then docker compose up -d")
    there = _old_side(name)
    if not all(there.get(container, {}).get("running") for container in was["running"]):
        raise HmError("it stopped again. To see why: docker logs " + (main if there.get(private, {}).get("running") else private))


def _make_private_docker(name, folder):
    """With the files of 0.2, as hm up does it. But hm up could also make the project's own container again, when its image or its
    settings are newer than that, and everything outside of its volumes would be lost."""
    values = old.read_env(old.env_file(name)) if old.env_file(name).is_file() else {}
    files = ["compose.yaml", "compose.docker.yaml"]
    with contextlib.suppress(OSError):
        if open("/proc/sys/kernel/apparmor_restrict_unprivileged_userns").read().strip() == "1":
            files.append("compose.apparmor.yaml")
    limits = {f"{key}_LIMIT": values.get(key) if values.get(key) not in (None, "", "none") else "0" for key in ("HM_MEM", "DOCKER_MEM")}
    code, out = docker.old_change(["compose", "--progress", "quiet", *(word for file in files for word in ("-f", str(old.V02.parent / file))),
                                   "up", "-d", "--no-build", "--no-deps", "docker"], env={"PROJECT_NAME": name, "PROJECT_DIR": folder, **limits})
    if code != 0:
        raise HmError(f"its private Docker could not be made again: {out.strip()}\nIts databases are not lost.")


def _private_docker_answers(name):
    until = time.monotonic() + WAIT
    while True:
        if docker.old_try(["exec", f"hm-{name}", "timeout", "5", "docker", "version"])[0] == 0:
            return True
        restarts = docker.old_try(["inspect", "-f", "{{.RestartCount}}", f"hm-{name}-docker"])[1].strip()
        if time.monotonic() > until or (restarts.isdecimal() and int(restarts) > 3):   # it ends as soon as it starts
            return False
        time.sleep(1)


def _v02(command, name, there):
    """The scripts of hm 0.2 know how its containers are made. Without a settings file they know a project by its folder."""
    what = name if old.env_file(name).is_file() else there.get(f"hm-{name}", {}).get("folder", name)
    # Not straight to the terminal: when that is gone, the script would end at its first message.
    done = docker.run_apart(runner, [str(old.V02), command, what], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    say(docker._text(done.stdout).strip())
    if done.returncode != 0:
        raise HmError(f"hm {command} of 0.2 failed, see above.")


# --- copying. Everything is prepared in a folder that no project sees.

def _git_tar(name):
    """The project's old ~/.config. project.py unpacks it in the new container, and removes it then."""
    return config.paths().data_dir / "moving" / f"{name}.tar"


def _kept_dir():
    return config.paths().data_dir / "from-0.2"


def _has_volume(volume):
    """docker run would make it. Any other problem is not the same as no volume: the copy would be empty, and nobody would notice."""
    code, out = docker.old_try(["volume", "inspect", volume])
    if code != 0 and "no such volume" not in out.lower():
        raise HmError(f"This machine's Docker could not look for the volume {volume}: {out.strip()}")
    return code == 0


def _image(name, there):
    """One that is there already, so that nothing has to be downloaded into the machine's Docker."""
    if f"hm-{name}" in there:
        return there[f"hm-{name}"]["image"]
    return (docker.old_try(["image", "ls", "-q", "harness-manager"])[1].split() or [SMALL_IMAGE])[0]


def _look_into(name, volume, image, script, args=(), stdout=None):
    """Runs a shell line in a short-lived container that sees only this volume, and cannot write to it. Root in there
    may read every file, and nothing else. No log: Docker would write what it prints, logins too, to a file."""
    return docker.old_change(["run", "--rm", "--label", f"{LOOKS}={name}", "--log-driver", "none", "--network", "none", "--cap-drop", "ALL", "--cap-add", "DAC_OVERRIDE",
                              "--security-opt", "no-new-privileges", "--user", "0:0", "-v", f"{volume}:/from:ro", "-w", "/from",
                              "--entrypoint", "sh", image, "-c", script, "sh", *args], stdout=stdout)


def _read_volume(name, volume, image, target, leave_out=(), busy=False):
    """Copies a volume to a new tar file. busy: tools may write to it meanwhile, and then tar ends with 1."""
    patterns = [f"--exclude={p}" for p in leave_out]
    with open(os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
        code, out = _look_into(name, volume, image, 'exec tar --anchored --wildcards --no-wildcards-match-slash "$@" -cf - .', patterns, stdout=f)
    with open(target, "rb") as f:   # tar ends with empty blocks. Without them the end is missing
        size = f.seek(0, os.SEEK_END)
        f.seek(max(0, size - 1024))
        whole = size >= 1024 and not f.read().strip(b"\0")
    if code not in ((0, 1) if busy else (0,)) or not whole:
        raise HmError(f"Could not copy the volume {volume}. {out.strip()}".strip())


def _copy(name, there, git):
    """Returns the files that differ on both sides, and the accounts that need a new sign-in."""
    image, differ, signed_in = _image(name, there), [], []
    place = config.private_dir(config.paths().data_dir)
    config.private_dir(_git_tar(name).parent)
    with accounts._staging(None):   # removes what is left in it, also after a crash
        stage = accounts.make_stage(None, str(place))
        try:
            if _has_volume(ACCOUNTS):
                patterns = [f"./{tool}/*/{p}" for group in (SIGN_INS, CACHES) for tool in group for p in group[tool]] + ["./*/*/*.lock"]
                _read_volume(name, ACCOUNTS, image, f"{stage}/accounts.tar", patterns, busy=True)
                differ = _add_accounts(f"{stage}/accounts.tar", stage)
                signed_in = _signed_in(name, image)
            if git and _has_volume(f"hm-{name}_git-auth"):
                _read_volume(name, f"hm-{name}_git-auth", image, f"{stage}/git.tar")
                _change_git(f"{stage}/git.tar", f"{stage}/git-new.tar")
                config.rename(f"{stage}/git-new.tar", _git_tar(name))
        except ValueError as e:   # from accounts.py, for a link where a folder should be
            raise HmError(str(e)) from None
    root, files = accounts._root(), accounts._tools()
    return differ, [f"{tool}@{account}".removesuffix("@default") for tool, account in signed_in
                    if not accounts.has_login(f"{root}/{tool}/{account}", files[tool])]


def _signed_in(name, image):
    """[(tool, account)] that have a sign-in in the old setup. Only the names of the files are read."""
    globs = " ".join(f"./{tool}/*/{p}" for tool in SIGN_INS for p in SIGN_INS[tool])
    code, out = _look_into(name, ACCOUNTS, image, f'for f in {globs}; do [ ! -s "$f" ] || echo "$f"; done')
    if code != 0:
        ui.note("hm could not see which accounts had a sign-in in the old setup. A tool asks for it when you start it.")
        return []
    return sorted({(m[1], m[2]) for m in re.finditer(rf"(?m)^\./({'|'.join(SIGN_INS)})/({accounts.ACCOUNT})/", out)})


def _change_git(source, target):
    """0.2 kept gh in a place that is gone, so git push would fail for GitHub."""
    with tarfile.open(source, "r:") as before, open(os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
        with tarfile.open(fileobj=f, mode="w", format=tarfile.GNU_FORMAT) as after:
            for m in before:
                data = before.extractfile(m) if m.isreg() else None
                if data and os.path.normpath(m.name) == "git/config":
                    text = data.read().replace(b"!/opt/hm/bin/gh ", b"!gh ")
                    m.size, data = len(text), io.BytesIO(text)
                after.addfile(m, data)
        f.flush()
        os.fsync(f.fileno())


def _add_accounts(tar, stage):
    """Unpacks the old accounts and adds what is missing to the new ones. Returns what is different on both sides."""
    unpacked, differ = f"{stage}/accounts", []
    os.mkdir(unpacked, 0o700)
    with tarfile.open(tar, "r:") as t:
        t.extractall(unpacked, filter=_as_owner)
    os.unlink(tar)
    root = accounts._root()
    for tool in sorted(os.listdir(unpacked)):
        for account in sorted(os.listdir(f"{unpacked}/{tool}")):
            source = os.open(f"{unpacked}/{tool}/{account}", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                target = accounts.open_account(root, tool, account, make=True)
                try:
                    _merge(source, target, f"{tool}/{account}", differ)
                finally:
                    os.close(target)
            finally:
                os.close(source)
    for path in differ:   # nobody looks in the old volume, so they get a place where you find them
        kept = _kept_dir() / path
        config.private_dir(kept.parent)
        if kept.is_dir() and not kept.is_symlink():
            shutil.rmtree(kept)
        else:
            kept.unlink(missing_ok=True)
        os.replace(f"{unpacked}/{path}", kept)
    return differ


def _as_owner(member, folder):
    """tarfile's own checks keep everything inside the folder. Pipes and sockets of a tool are not worth keeping."""
    parts = os.path.normpath(member.name).split("/")
    if parts[0] not in SIGN_INS or (len(parts) > 1 and not re.fullmatch(accounts.ACCOUNT, parts[1])) or (len(parts) < 3 and not member.isdir()):
        return None
    if not (member.isreg() or member.isdir() or member.issym() or member.islnk()):
        return None
    member = tarfile.tar_filter(member, folder)
    return member.replace(mode=0o700 if member.isdir() else member.mode | 0o600, deep=False)


def _merge(source, target, path, differ):
    """Both are open folders. Agents can write to target, so nothing in it is reached by its path, and no link is
    followed. A file that is there stays, unless it is an unchanged beginning of the old one: then a
    conversation went on in the old setup, and the longer one replaces it."""
    for name in sorted(os.listdir(source)):
        its = os.stat(name, dir_fd=source, follow_symlinks=False)
        try:
            have = os.stat(name, dir_fd=target, follow_symlinks=False)
        except FileNotFoundError:
            os.rename(name, name, src_dir_fd=source, dst_dir_fd=target)
            continue
        if stat.S_ISDIR(its.st_mode) and stat.S_ISDIR(have.st_mode):
            inner = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=source)
            try:
                there = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=target)
                try:
                    _merge(inner, there, f"{path}/{name}", differ)
                finally:
                    os.close(there)
            except PermissionError:   # a folder that a tool made read-only
                differ.append(f"{path}/{name}")
            finally:
                os.close(inner)
        elif stat.S_ISREG(its.st_mode) and stat.S_ISREG(have.st_mode):
            try:
                how = _compare(name, source, target)
            except PermissionError:
                how = "different"
            if how == "older" and _same(have, os.stat(name, dir_fd=target, follow_symlinks=False)):
                os.rename(name, name, src_dir_fd=source, dst_dir_fd=target)
            elif how != "newer":
                differ.append(f"{path}/{name}")
        elif not (stat.S_ISLNK(its.st_mode) and stat.S_ISLNK(have.st_mode) and os.readlink(name, dir_fd=source) == os.readlink(name, dir_fd=target)):
            differ.append(f"{path}/{name}")


def _same(a, b):
    return (a.st_ino, a.st_size, a.st_mtime_ns) == (b.st_ino, b.st_size, b.st_mtime_ns)


def _compare(name, source, target):
    """The file in target is "newer" when it begins with all of the other one, or is the same; "older" when it is
    the beginning of the other one."""
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with open(os.open(name, flags, dir_fd=source), "rb") as a, open(os.open(name, flags, dir_fd=target), "rb") as b:
        while True:
            one, two = a.read(1 << 20), b.read(1 << 20)
            if one != two:
                return "older" if one.startswith(two) and not b.read(1) else "newer" if two.startswith(one) and not a.read(1) else "different"
            if not one:
                return "newer"


COPY_NOTES = r"""
cd /home/dev/.accounts/claude 2>/dev/null || exit 0
for a in default *; do
  from="$a/projects/$1/memory"
  [ -d "$from" ] && [ ! -L "$from" ] || continue
  mkdir -p /home/dev/.hm/notes/claude && tar -C "$from" -cf - . | tar -C /home/dev/.hm/notes/claude --skip-old-files -xf - || exit 1
  echo "$a"
done
"""


def _copy_notes(p):
    """What Claude remembers about a project. 0.2 left it in each account, and 0.3 has one folder for all of them."""
    folder = re.sub(r"[^A-Za-z0-9]", "-", p.dir)   # as Claude names it
    code, out = docker.try_run(plan.exec_args(p, ["sh", "-c", COPY_NOTES, "sh", folder], tty=False, cwd="/", interactive=False))
    found = sorted({a for a in clean(out).split() if re.fullmatch(accounts.ACCOUNT, a)}) if code == 0 else []
    if code != 0:
        ui.note(f"Claude's notes about {p.name} could not be copied. They are still in its account, in projects/{folder}/memory")
    elif len(found) > 1:
        ui.note(f"The accounts {', '.join(found)} of Claude had notes about {p.name}. They share one folder now. Where two had a file of the same name, that of default counts, or of the first one.")
