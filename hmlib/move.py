"""Carries projects and logins over from hm 0.2, once. hm update calls carry() before Docker's
settings change, because Docker then no longer shows the old volumes. Nothing old is deleted.

Every copy is made and checked first. Only then are files put in their place, so a crash or a full
disk leaves either the old state or one that a second run completes."""
import io
import os
import re
import shutil
import tarfile
from dataclasses import dataclass, field

from . import config, docker, ui
from .errors import HmError

IMAGE = "debian:13-slim"          # only for tar and find
OLD_IMAGE = "node:24-trixie"      # what 0.2 used when nothing was chosen
ACCOUNTS = "hm-accounts"
KEYS = ("PROJECT_DIR", "HM_BASE_IMAGE", "HM_PACKAGES", "HM_MEM", "DOCKER_MEM", "HM_DOCKER", "HM_PORTS")
COMPOSE = "com.docker.compose.project"
TOOL = re.compile(r"(^|/|\s)(claude|claude-agent-acp|qwen|agy)(\s|$)")


@dataclass
class Old:
    """A project of hm 0.2. problem says why it cannot be carried over."""
    name: str
    project: config.Project | None = None
    problem: str = ""
    notes: list = field(default_factory=list)


def old_dir():
    return config.paths().config_dir / "projects" / "old-0.2"


def moving_dir():
    return config.paths().data_dir / "moving"


def moved():
    """True once everything was carried over, or a run came far enough that the rest is .env files."""
    return old_dir().is_dir()


def git_tar(name):
    """The project's old ~/.config, for project.create."""
    return moving_dir() / f"{name}.tar"


# --- reading the old settings

def read_env(file):
    """KEY=value lines, as data. Like 0.2, the last line for a key wins and unknown keys are ignored."""
    values = {}
    for line in file.read_text(encoding="utf-8", errors="surrogateescape").split("\n"):
        key, _, value = line.partition("=")
        if key in KEYS:
            values[key] = value
    return values


def convert(name, values):
    """(Project, notes) from old settings. Raises HmError when the project cannot be carried over.
    A bad port, package or memory size is only left out, and the notes say so."""
    config.check_name(name)
    folder, notes = values.get("PROJECT_DIR", ""), []
    if not os.path.isabs(folder):
        raise HmError("its settings do not name a project folder.")
    real = config.check_folder(folder)
    if real != folder:
        notes.append(f"its folder is now {real}")
    if not os.path.isdir(real):
        notes.append("its folder does not exist right now")
    p = config.Project(name, real, config.check_image(values.get("HM_BASE_IMAGE") or OLD_IMAGE))
    p.docker = (values.get("HM_DOCKER") or "1") == "1"
    for word in values.get("HM_PACKAGES", "").split():
        try:
            p.packages.append(config.check_package(word))
        except HmError as e:
            notes.append(f"package left out: {e}")
    for word in values.get("HM_PORTS", "").split():
        try:
            port = _port(word)
            if word.count(":") == 1:
                notes.append(f"port {word} is open to your network, as in 0.2. To close it: hm set {name} port-={port.rpartition(':')[2]}")
            if port not in p.ports:
                p.ports.append(port)
        except HmError as e:
            notes.append(f"port left out: {e}")
    try:
        p.memory = _memory(values, p.docker)
    except HmError as e:
        notes.append(f"no memory cap: {e}")
    return p, notes


def _port(word):
    word = word.removesuffix("/tcp")
    if word.count(":") == 1:   # Docker opened 8080:3000 on every address. In 0.3 that form is for this machine only.
        word = f"0.0.0.0:{word}"
    address, outside, inside = config.port_parts(word)
    if address == "127.0.0.1" and outside == inside:
        return inside
    return config.check_port(word)


def _memory(values, with_docker):
    """The project and its Docker had a cap each, and now share one container."""
    caps = [values.get("HM_MEM") or "none"] + ([values.get("DOCKER_MEM") or "none"] if with_docker else [])
    sizes = [config.memory_bytes(c) for c in caps]
    if None in sizes:
        return "none"
    total = sum(sizes)
    return f"{total >> 30}g" if total % (1 << 30) == 0 else f"{total >> 20}m"


# --- what there is

def old_containers():
    """{container name: docker inspect} of everything hm 0.2 started, stopped ones too."""
    found = {}
    for name in docker.run(["ps", "-a", "--format", "{{.Names}}"], quiet=True).split():
        if name.startswith("hm-"):
            data = docker.inspect(name) or {}
            owner = _labels(data).get(COMPOSE, "")
            if owner.startswith("hm-") and name in (owner, owner + "-docker"):
                found[name] = data
    return found


def _labels(data):
    return data.get("Config", {}).get("Labels") or {}


def _volumes():
    return set(docker.run(["volume", "ls", "--format", "{{.Name}}"], quiet=True).split())


def needed():
    """True when something of hm 0.2 was not carried over yet. Asks Docker, unlike config.old_settings()."""
    if config.old_settings():
        return True
    return not moved() and bool(ACCOUNTS in _volumes() or old_containers())


def find_old(containers):
    """Every old project: those with saved settings, then those that only have a container ("hm up DIR")."""
    found = []
    for file in config.old_settings():
        old = Old(file.name.removesuffix(".env"))
        found.append(old)
        try:
            old.project, old.notes = convert(old.name, read_env(file))
        except (HmError, OSError) as e:
            old.problem = str(e)
    known = {old.name for old in found}
    for data in containers.values():
        name = _labels(data)[COMPOSE].removeprefix("hm-")
        if name in known:
            continue
        known.add(name)
        old = Old(name)
        main = containers.get(f"hm-{name}", {}).get("Config", {})
        try:
            old.project, old.notes = convert(name, {"PROJECT_DIR": main.get("WorkingDir", ""),
                                                    "HM_DOCKER": "1" if f"hm-{name}-docker" in containers else "0"})
            if main.get("Image", "harness-manager:latest") != "harness-manager:latest":
                old.notes.append(f"0.2 did not save which image it was made from, so it gets {OLD_IMAGE}")
        except HmError as e:
            old.problem = str(e)
        found.append(old)
    for old in (o for o in found if o.project):
        around = next((o for o in found if o.project and o is not old and o.project.dir != old.project.dir
                       and config.inside(old.project.dir, o.project.dir)), None)
        if around:
            old.notes.append(f"it is inside the folder of {around.name}. Agents there could replace it with a link to a folder of yours, and get at "
                             "that through this project. Move one of the two folders if you can. It does not start by itself when this machine starts")
    for old in found:
        if old.project and config.exists(old.name) and config.load(old.name).dir != old.project.dir:
            old.problem, old.project = f"a new project with this name exists for {config.load(old.name).dir}.", None
    return found


def running_tools(containers):
    """["claude in app"]. A container Docker cannot look into counts as busy: better one question too many."""
    busy = []
    for name, data in containers.items():
        if not data.get("State", {}).get("Running") or name != _labels(data)[COMPOSE]:
            continue
        code, out = docker.try_run(["top", name, "-eo", "pid,args"])
        tools = {m[2].removesuffix("-agent-acp") for m in map(TOOL.search, out.splitlines()[1:]) if m} if code == 0 else {"something"}
        busy += [f"{tool} in {name.removeprefix('hm-')}" for tool in sorted(tools)]
    return busy


# --- the move

def _find():
    containers, volumes = old_containers(), _volumes()
    projects = find_old(containers)
    # A project without its tar was made already and unpacked it: its own Git settings are newer.
    git = [o.name for o in projects if o.project and f"hm-{o.name}_git-auth" in volumes
           and (git_tar(o.name).exists() or not config.exists(o.name))]
    return containers, volumes, projects, git


def preview():
    """(lines that say what is carried over and what is not, tools that run now). Changes nothing."""
    containers, volumes, projects, git = _find()
    return _summary(projects, volumes, git), running_tools(containers)


def carry():
    """Stops the old containers, copies and checks everything, then puts it in place. Returns the names of
    the projects. The caller has shown preview() and asked. When this fails, Docker must not be changed:
    before the copies are complete it leaves things as they were, and after that a second run finishes."""
    containers, volumes, projects, git = _find()
    running = [n for n, data in containers.items() if data.get("State", {}).get("Running")]
    _clean()
    try:
        # Stopped first: a login copied while its tool still runs can be out of date minutes later.
        for name in running:
            docker.run(["stop", name], quiet=True)
        if ACCOUNTS in volumes:
            _stage_accounts()
        for name in git:
            _copy_git(name)
        os.sync()   # hm update makes Docker hide the originals next
    except BaseException as e:
        _clean()
        for name in running:
            docker.try_run(["start", name])
        if isinstance(e, (OSError, tarfile.TarError)):
            raise HmError(f"Copying failed: {e}. Nothing was moved. Fix this, then run hm update again.") from None
        raise

    # All copies are complete. From here on, a second run finishes what is missing.
    kept = []
    if ACCOUNTS in volumes:
        _merge(_staged(), config.private_dir(config.paths().data_dir / "accounts"), kept)
    _clean()   # before the last step, or a crash could leave copies of logins here
    for old in projects:
        if old.project and not config.exists(old.name):
            config.save(old.project)
    config.private_dir(old_dir().parent)
    old_dir().mkdir(mode=0o700, exist_ok=True)   # from now on, needed() goes by the .env files only
    for file in config.old_settings():
        for f in (file.with_name(file.name.removesuffix(".env") + ".ports.yaml"), file):   # the .env last: it marks unfinished work
            if f.exists():
                _set_aside(f)
    moved = [o.name for o in projects if o.project]
    ui.done(f"Carried over: {', '.join(moved) or 'no projects'}.")
    return moved


def _summary(projects, volumes, git):
    lines = ["hm 0.3 keeps every project in one container of its own. This carries your older setup over, once.", ""]
    for old in (o for o in projects if o.project):
        p = old.project
        lines.append(f"  {p.name}: {p.dir}, {p.image}, Docker {'yes' if p.docker else 'no'}, memory {p.memory}, "
                     f"ports {' '.join(map(str, p.ports)) or 'none'}" + (f", packages {' '.join(p.packages)}" if p.packages else ""))
        lines += [f"      Note: {_printable(n)}" for n in old.notes]
    if ACCOUNTS in volumes:
        lines.append(f"  Logins, settings and history of Claude, Qwen and Antigravity, to {config.paths().data_dir / 'accounts'}")
    else:
        lines.append(f"  No logins: Docker has no volume called {ACCOUNTS}")
    if git:
        lines.append(f"  Git logins and settings of {', '.join(git)}")
    lines += ["", "Not carried over:",
              "  Databases, images and containers in a project's private Docker. Save what you need first.",
              "  Files in a container outside the project folder, such as logins you made in a shell of hm 0.2.0,",
              "  and packages you installed by hand."]
    lines += [f"  Project {_printable(o.name)}: {_printable(o.problem)}" for o in projects if not o.project]
    gone = {v[3:-9] for v in volumes if v.startswith("hm-") and v.endswith("_git-auth")} - {o.name for o in projects}
    if gone:
        lines.append(f"  Git logins of projects that are gone: {', '.join(sorted(gone))}")
    lines += ["", "The old containers are stopped, with every agent and program in them.",
              "Nothing is deleted: the old containers, volumes and images stay, and the old settings go to",
              f"{old_dir()}. To go back to 0.2: hm update --undo"]
    return lines


def _printable(text):
    """Old settings can hold anything, also codes that control a terminal."""
    return "".join(c if c.isprintable() else "?" for c in text)


def _set_aside(file):
    target, n = old_dir() / file.name, 1
    while target.exists():
        target, n = old_dir() / f"{file.name}.{n}", n + 1
    os.rename(file, target)


def put_back():
    """For the way back: the old settings go back to where 0.2 looks for them."""
    if not moved():
        return
    for file in sorted(old_dir().iterdir()):
        target = config.paths().config_dir / file.name
        if file.name.endswith((".env", ".ports.yaml")) and not target.exists():
            os.rename(file, target)
    if not any(old_dir().iterdir()):
        old_dir().rmdir()


# --- copying. Names that start with a dot cannot be project names.

def _staged():
    return moving_dir() / ".accounts"


def _clean():
    config.private_dir(moving_dir())
    shutil.rmtree(_staged(), ignore_errors=True)
    for file in moving_dir().glob(".*.tar"):
        file.unlink()


def _read_volume(volume, command, target):
    """Runs one command in a throwaway container that sees only this volume, read-only. Root there may
    read every file whoever owns it, and nothing else. No log: Docker would write all of it, logins too, to
    a file of its own."""
    with open(os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as f:
        code = docker.call(["run", "--rm", "--log-driver", "none", "--network", "none", "--cap-drop", "ALL", "--cap-add", "DAC_OVERRIDE",
                            "--security-opt", "no-new-privileges", "--user", "0:0", "-v", f"{volume}:/from:ro", "-w", "/from",
                            IMAGE, *command], stdout=f)
        f.flush()
        os.fsync(f.fileno())
    if code != 0:
        raise HmError(f"Could not copy the volume {volume}. Nothing was moved. Fix this, then run hm update again.")


def _copy_volume(volume, name):
    """Copies a volume to moving/.NAME.tar. Returns that file and {path: (type, size)} as the volume has it."""
    tar, listing = moving_dir() / f".{name}.tar", moving_dir() / f".{name}.list.tar"
    _read_volume(volume, ["find", ".", "(", "-type", "f", "-o", "-type", "l", ")", "-printf", r"%y %s %p\0"], listing)
    _read_volume(volume, ["tar", "-cf", "-", "."], tar)
    files = {}
    for entry in listing.read_bytes().split(b"\0")[:-1]:
        kind, size, path = entry.split(b" ", 2)
        files[os.path.normpath(os.fsdecode(path))] = (kind.decode(), int(size))
    listing.unlink()
    return tar, files


def _check(volume, wanted, got):
    if wanted != got:
        bad = sorted(set(wanted.items()) ^ set(got.items()))[0][0]
        raise HmError(f"The copy of the volume {volume} is not complete ({_printable(bad)}). Nothing was moved. Run hm update again.")


def _stage_accounts():
    tar, wanted = _copy_volume(ACCOUNTS, "accounts")
    staged = config.private_dir(_staged())
    with tarfile.open(tar, "r:") as t:
        t.extractall(staged, filter=_as_owner)
    got = {}
    for folder, dirs, files in os.walk(staged):
        for name in files + [d for d in dirs if os.path.islink(os.path.join(folder, d))]:
            path = os.path.join(folder, name)
            got[os.path.relpath(path, staged)] = ("l" if os.path.islink(path) else "f", os.lstat(path).st_size)
    _check(ACCOUNTS, wanted, got)
    tar.unlink()


def _as_owner(member, folder):
    """tarfile's own checks keep everything inside the folder. A tool's pipes and sockets are not worth keeping."""
    if not (member.isreg() or member.isdir() or member.issym() or member.islnk()):
        return None
    member = tarfile.tar_filter(member, folder)
    return member.replace(mode=0o700 if member.isdir() else member.mode | 0o600, deep=False)


def _merge(source, target, kept):
    """Moves what is missing in target. Never replaces a file, and never follows a link."""
    for name in sorted(os.listdir(source)):
        src, dst = os.path.join(source, name), os.path.join(target, name)
        if not os.path.lexists(dst):
            os.rename(src, dst)
        elif all(os.path.isdir(d) and not os.path.islink(d) for d in (src, dst)):
            _merge(src, dst, kept)
        else:
            kept.append(dst)


def _copy_git(name):
    volume = f"hm-{name}_git-auth"
    tar, wanted = _copy_volume(volume, name)
    done = moving_dir() / f".{name}.new.tar"
    got = {}
    with tarfile.open(tar, "r:") as old, open(os.open(done, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as f, \
            tarfile.open(fileobj=f, mode="w", format=tarfile.GNU_FORMAT) as new:
        for m in old:
            path = os.path.normpath(m.name)
            if m.isreg():
                got[path] = ("f", m.size)
            elif m.islnk():   # a second name for a file that came before
                got[path] = got.get(os.path.normpath(m.linkname))
            elif m.issym():
                got[path] = ("l", len(os.fsencode(m.linkname)))
            data = old.extractfile(m) if m.isreg() else None
            if m.isreg() and path == "git/config":
                # 0.2 kept gh in a place that is gone, so git push would fail for GitHub.
                text = data.read().replace(b"!/opt/hm/bin/gh ", b"!gh ")
                m.size, data = len(text), io.BytesIO(text)
            new.addfile(m, data)
    _check(volume, wanted, got)
    os.replace(done, git_tar(name))
    tar.unlink()
