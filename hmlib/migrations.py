"""Brings the data of an older hm (settings, logins, Docker's settings) to what this hm needs.

The layout is a number for how that data is stored. state.json has it. `hm update` runs the steps from
the layout it finds to the newest one, in order, so versions can be skipped. The rest of hm only knows
the newest layout: gate() stops every other command until the steps are done.

Rules for a step:
- Never change one that was in a release. Add a new step instead.
- run() can be cut off anywhere and is then run again from the start. ctx.once() skips what was done.
- keep() what you change first. Never delete old data.
- plan() is also shown when an earlier step did not run yet, so it cannot use what that one makes."""
import contextlib
import json
import os
import re
import shutil
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from . import config, docker, project
from .errors import HmError
from .ui import say

ROOT = Path(__file__).resolve().parent.parent
OPEN_COMMANDS = (None, "", "-h", "--help", "help", "update", "setup", "version", "--version")   # work with any layout
TOO_OLD = "Your projects are from an older hm. Nothing is lost. Run: hm update"
TOO_NEW = "This hm is older than your data. Run: hm update"
SYSTEM_FILES = (Path("/etc/docker/daemon.json"), Path("/etc/subuid"), Path("/etc/subgid"))
USER_NAMESPACES = Path("/proc/sys/user/max_user_namespaces")
IMAGES = 5 << 30   # base image, tools and Docker's own files, roughly


@dataclass
class Step:
    old: int                       # from this layout
    new: int                       # to this one
    title: str
    plan: Callable                 # (ctx) -> lines: what is carried over, what is not
    check: Callable                # (ctx) -> problems that must be solved first
    run: Callable                  # (ctx)
    verify: Callable               # (ctx) -> problems; the step only counts when there are none
    restarts: bool                 # stops what runs in the projects
    old_hm: str                    # a release that works with the old layout and has hm update; the way back names it
    undo: Callable | None = None   # (ctx); must also work when run() was cut off
    undo_plan: Callable = lambda ctx: []
    undo_check: Callable = lambda ctx: []   # problems that must be solved before undo()
    running: Callable = lambda ctx: running_tools()


@dataclass
class Context:
    """What a step gets. For plan() and check() there is no backup folder yet."""
    backup: Path | None = None
    done: dict = field(default_factory=dict)
    save: Callable = lambda: None

    def once(self, name, action):
        """Runs action unless an earlier, cut-off run finished it. Cut off between the action and the
        note about it, it runs again, so the action must allow that."""
        if name not in self.done:
            self.done[name] = action()
            self.save()
        return self.done[name]

    def keep(self, file):
        """Copies a file to the backup. The first copy stays: a later one could be of a changed file."""
        copy = self.backup / "system" / str(file).lstrip("/")
        if copy.exists():
            return
        try:
            text = Path(file).read_text(encoding="utf-8")
        except FileNotFoundError:
            return
        except PermissionError:   # Docker's settings can be for root only
            from . import setup
            text = setup._read(file)
        except (OSError, ValueError) as e:
            raise HmError(f"Cannot make a backup of {file}: {e}") from None
        config.write_private(copy, text)


# --- layout 2 -> 3: hm 0.2 to 0.3. The work is in move.py and setup.py.

def _docker_changes():
    """(lines, problems). setup.docker_plan() raises when Docker's settings cannot be changed."""
    from . import setup
    try:
        return setup.docker_plan(), []
    except HmError as e:
        return [], [str(e)]


def _plan_3(ctx):
    from . import move
    changes = _docker_changes()[0]
    if "carry" in ctx.done:
        lines = ["Your projects and logins are copied already. This finishes the rest."]
    else:
        lines = [*move.preview()[0], *_shell_login_lines(), *_again_lines()]
    return [*lines, *(["", "Docker on this machine:", *changes] if changes else [])]


def _check_3(ctx):
    problems = _docker_changes()[1]
    try:
        if int(USER_NAMESPACES.read_text()) == 0:
            problems.append(f"This machine does not allow user namespaces ({USER_NAMESPACES} is 0), and hm 0.3 needs them.")
    except (OSError, ValueError):
        problems.append("The kernel of this machine has no user namespaces, and hm 0.3 needs them.")
    needs = [(config.paths().data_dir, 0 if "carry" in ctx.done else 2 * _old_logins_size(), "copying your logins"),
             (Path(docker.info().get("DockerRootDir") or "/"), IMAGES, "the images that Docker downloads again")]
    for folder, need, what in needs:
        while not folder.exists():
            folder = folder.parent
        free = shutil.disk_usage(folder).free
        if free < need:
            problems.append(f"Too little disk space in {folder}: {what} needs about {_mb(need)} MB, and {_mb(free)} MB is free.")
    return problems


def _mb(size):
    return (size + (1 << 20) - 1) >> 20


def _old_logins_size():
    """Bytes in the volumes that are copied. 0 when Docker does not say: the copy itself is checked too."""
    code, out = docker.try_run(["system", "df", "-v", "--format", "{{json .Volumes}}"])
    total = 0
    try:
        for volume in json.loads(out) if code == 0 else []:
            m = re.fullmatch(r"([0-9.]+)([kMGT]?)B", volume["Size"])
            if m and (volume["Name"] == "hm-accounts" or re.fullmatch(r"hm-.+_git-auth", volume["Name"])):
                total += int(float(m[1]) * 1000 ** " kMGT".index(m[2] or " "))
    except (ValueError, KeyError, TypeError):
        return 0
    return total


def _running_3(ctx):
    from . import move
    return move.preview()[1]


def _run_3(ctx):
    from . import setup
    if "docker" not in ctx.done:   # a wrong password must fail now, not after a long copy
        try:
            setup._sh("sudo", "test", "yes")   # does nothing
        except (HmError, OSError):
            raise HmError("sudo does not work here, and hm needs it to change Docker's settings.") from None
    for file in SYSTEM_FILES:
        ctx.keep(file)
    _note_running(ctx)
    # In this order: once Docker is changed, it no longer shows the old volumes.
    ctx.once("carry", lambda: _carry_3(ctx))
    ctx.once("docker", setup.change_docker)
    ctx.once("settle", lambda: _settle_3(ctx))


def _verify_3(ctx):
    from . import setup
    problems = [f"{file} was not moved" for file in config.old_settings()]
    names = {f.stem for f in _project_files()} | set(ctx.done.get("carry") or [])
    for name in sorted(names):
        try:
            config.load(name)
        except HmError as e:
            problems.append(str(e))
    if not docker.remapped(docker.info()):
        problems.append("Docker does not separate root in a container from root on this machine")
    return problems + [f"Docker still needs this: {line}" for line in setup.docker_plan()]


def _note_running(ctx):
    """The Docker change stops containers that are not hm's, too. Undo tells which ones."""
    from . import move
    file = ctx.backup / "running.json"
    if not file.exists() and not docker.remapped(docker.info()):
        names = set(docker.run(["ps", "--format", "{{.Names}}"], quiet=True).split()) - set(move.old_containers())
        config.write_private(file, json.dumps(sorted(names)) + "\n")


def _were_running(ctx):
    try:
        names = json.loads((ctx.backup / "running.json").read_text(encoding="utf-8"))
        return [n for n in names if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", n)]
    except (OSError, ValueError, TypeError):
        return []


def _docker_answers():
    try:
        docker.info()
        return True
    except HmError:
        return False


def _undo_text(now, before):
    """daemon.json as it is now, with only hm's three settings as they were: the rest may have been
    changed since. None when hm's settings are not in it, or when nobody knows what was before."""
    from . import setup
    now = setup._daemon(now)
    if now.get("userns-remap") != setup.USER or not before.strip():
        return None
    old = setup._daemon(before)
    new = {k: v for k, v in now.items() if k not in ("userns-remap", "live-restore", "features")}
    new.update({k: old[k] for k in ("userns-remap", "live-restore") if k in old})
    features = {k: v for k, v in now.get("features", {}).items() if k != "containerd-snapshotter"}
    features.update({k: v for k, v in old.get("features", {}).items() if k == "containerd-snapshotter"})
    if features or "features" in old:
        new["features"] = features
    return before if new == old else json.dumps(new, indent=2) + "\n"


def _undo_check_3(ctx):
    from . import move, setup
    try:
        now, before = setup._read(setup.DAEMON), setup._read(setup.BEFORE)
        text = _undo_text(now, before)
        if move.moved() and not before.strip() and setup._daemon(now).get("userns-remap") == setup.USER:
            return [f"{setup.BEFORE} is gone, so hm does not know Docker's old settings. Put the copy there that is in the folder "
                    f"system{Path(setup.DAEMON).parent} of the newest backup in {backups()}. If there is none, write {{}} into it."]
    except HmError as e:
        return [str(e)]
    # With hm's settings in place they may be the reason, and undo takes them away.
    if text is None and not _docker_answers():
        return ["Docker does not answer. See why: sudo journalctl -u docker. Start it: sudo systemctl start docker"]
    return []


def _undo_plan_3(ctx):
    from . import setup
    now = setup._read(setup.DAEMON)
    text = _undo_text(now, setup._read(setup.BEFORE))
    lines = ["This gives Docker its old settings back and restarts it, and puts the settings of 0.2 back."]
    if text is not None:
        lines += setup._changes(setup.DAEMON, now, text)
    if _docker_answers():
        lines.append("Everything that runs in your projects stops.")
    else:
        lines += ["Docker does not answer now, so hm cannot see or stop what runs in your projects.",
                  "If something still does, it stops when this machine restarts."]
    lines += ["Projects made with 0.3 are hidden, not deleted: a later hm update shows them again.",
              "Your code stays as it is. Logins and settings changed since the update stay with 0.3,",
              "so with 0.2 you may have to log in to a tool again."]
    others = _were_running(ctx)
    return lines + ([f"Containers of your own that the update stopped stay stopped: {', '.join(others)}"] if others else [])


def _undo_3(ctx):
    from . import move, setup
    if move.moved():   # not when run() was cut off early, or when an earlier undo came this far
        now, before = setup._read(setup.DAEMON), setup._read(setup.BEFORE)
        text = _undo_text(now, before)
        if text is not None:
            copy = ctx.backup / "before-undo" / "daemon.json"
            if not copy.exists():
                config.write_private(copy, now)
            if text != before:   # setup.undo puts this file in place
                setup._put(setup.BEFORE, text, like=setup.DAEMON)
            if not _docker_answers():   # setup.undo wants to ask it what runs
                setup._put(setup.DAEMON, text)
                if not setup._restart_docker():
                    raise HmError("Docker has its old settings back, but still does not answer. See: sudo journalctl -u docker")
                setup._sh("sudo", "rm", "-f", setup.BEFORE)
        setup.undo(True)   # stops what runs, restores Docker's settings, then move.put_back()
    if docker.remapped(docker.info()):   # cut off between the file and the restart, for example
        raise HmError("Docker still runs with the new settings. Run: sudo systemctl restart docker, then: hm update --undo")
    others = [n for n in _were_running(ctx) if docker.inspect(n)]
    if others:
        say(f"These ran before the update and are stopped now: {', '.join(others)}. To start them: docker start {' '.join(others)}")


# Moving again after an undo. Both sides may have changed in between, so hm notes what each file and
# setting was when they were last the same. Where only 0.2 changed something, that is used. Where both
# did, 0.3's is used and 0.2's is listed, never dropped without a word.

FIELDS = ("image", "docker", "memory", "ports", "packages")


def _last_move_file():
    return config.paths().data_dir / "last-move.json"


def _last_move():
    """{"files": {path: [0.2's then, what both had]}, "projects": the same with settings, "git": {name: 0.2's
    then}, "first": True until a first move is complete}. None when there was no move."""
    try:
        last = json.loads(_last_move_file().read_text(encoding="utf-8"))
        if all(isinstance(last[k], dict) for k in ("files", "projects", "git")) and isinstance(last["first"], bool) \
                and all(isinstance(v, list) and len(v) == 2 for k in ("files", "projects") for v in last[k].values()):
            return last
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return {"files": {}, "projects": {}, "git": {}, "first": False}   # then every difference is listed


def _save_last_move(last):
    config.write_private(_last_move_file(), json.dumps(last) + "\n")


def _known(last, kind, key, ours):
    """[0.2's then, what both had]. In a first move that was cut off, nobody can have used 0.3 yet."""
    return last[kind].get(key) or [None, ours if last["first"] else None]


def _digest(path):
    """What a file or link holds; None for anything else, or nothing."""
    if os.path.islink(path):
        return "-> " + os.readlink(path)
    if not os.path.isfile(path):
        return None
    import hashlib   # here, because every command imports this file, and these take time
    try:
        with open(path, "rb") as f:
            return hashlib.file_digest(f, "sha256").hexdigest()
    except PermissionError:   # made with sudo in a project. Counts as changed.
        return "unreadable"


def _digests(folder):
    found = {}
    for where, folders, files in os.walk(folder):
        for name in files + [d for d in folders if os.path.islink(os.path.join(where, d))]:
            path = os.path.join(where, name)
            found[os.path.relpath(path, folder)] = _digest(path)
    return found


def _tar_digest(file):
    """The same for the same files, in whatever order tar found them."""
    import hashlib
    import tarfile
    with tarfile.open(file, "r:") as tar:
        found = sorted([m.name, m.linkname, hashlib.sha256(tar.extractfile(m).read()).hexdigest() if m.isreg() else ""] for m in tar)
    return hashlib.sha256(json.dumps(found).encode()).hexdigest()


def _values(p):
    return {f: getattr(p, f) for f in FIELDS}


def _compare(old, now, known):
    """(settings to take from 0.2, settings where 0.3's stay although 0.2 has changed them)."""
    then, both = known[0] or {}, known[1] or {}
    changed = [f for f in FIELDS if old[f] != now[f] and old[f] != then.get(f)]
    take = [f for f in changed if now[f] == both.get(f)]
    return take, [f for f in changed if f not in take]


def _setting(values, name):
    value = values[name]
    text = " ".join(map(str, value)) if isinstance(value, list) else {True: "yes", False: "no"}.get(value, value)
    return f"{name} {text or 'none'}"


def _carry_3(ctx):
    """move.carry(), which only adds what is missing in 0.3, and then what 0.2 has newer."""
    from . import move
    data = config.paths().data_dir
    last, accounts = _last_move(), data / "accounts"
    # Also when a first try was cut off: 0.2 may have been used since.
    again = last is not None or (accounts.is_dir() and any(accounts.iterdir()))
    if last is None:
        last = {"files": {}, "projects": {}, "git": {}, "first": not again}
        _save_last_move(last)
    # Before carry() moves the settings files away.
    ctx.once("settings", lambda: {o.name: _values(o.project) for o in move.find_old(move.old_containers()) if o.project})
    names, volumes = move.carry(), move._volumes()
    if not again:
        last["files"] = {path: [digest, digest] for path, digest in _digests(accounts).items()}
    elif move.ACCOUNTS in volumes:
        _renew_accounts(last, ctx.backup)
    # By the settings and not by names, which are fewer when carry() runs for the second time.
    git = [n for n in ctx.done["settings"] if f"hm-{n}_git-auth" in volumes]
    # carry() leaves these out, because the project has unpacked its copy already. With what 0.2 had then.
    used = ctx.once("git", lambda: {n: last["git"].get(n) for n in git if not move.git_tar(n).exists()})
    for name in git:
        if name in used:
            move._copy_git(name)
        digest = _tar_digest(move.git_tar(name))
        if name in used and digest == used[name]:
            move.git_tar(name).unlink()   # 0.2 did not change it
        elif name in used:
            _set_up_again(name)
            say(f"{name}: its Git logins and settings were changed in hm 0.2. Those are used from its next start.")
        last["git"][name] = digest
    _save_last_move(last)
    os.sync()   # Docker hides the originals next
    return names


def _renew_accounts(last, backup):
    """Every file that 0.2 has in another version than 0.3. Replaced ones go to the backup."""
    from . import move
    accounts, listed = os.path.realpath(config.paths().data_dir / "accounts"), []
    move._clean()
    try:
        move._stage_accounts()
        for path, theirs in _digests(move._staged()).items():
            source, target = os.path.join(move._staged(), path), os.path.join(accounts, path)
            # A tool in 0.3 could have put a link in the path that leads out of this folder.
            ours = _digest(target) if os.path.realpath(os.path.dirname(target)) == os.path.dirname(target) else None
            then, both = _known(last, "files", path, ours)
            if theirs not in (ours, then):
                if ours is not None and ours == both:
                    old = backup / "replaced" / path
                    config.private_dir(old.parent)
                    if not os.path.lexists(old):
                        shutil.copy2(target, old, follow_symlinks=False)
                    os.replace(source, target)
                    ours = theirs
                else:
                    spare = backup / "from-0.2" / path
                    config.private_dir(spare.parent)
                    os.replace(source, spare)
                    listed.append(path)
            last["files"][path] = [theirs, theirs if theirs == ours else both]
    finally:
        move._clean()
    if listed:
        say("\n".join(["These files were changed in 0.2 and in 0.3. The ones of 0.3 are used:",
                       *(f"  {_plain_text(p)}" for p in sorted(listed)[:20]), *([f"  and {len(listed) - 20} more"] if len(listed) > 20 else []),
                       f"The ones of 0.2 are in {backup / 'from-0.2'}"]))


def _plain_text(text):
    return "".join(c if c.isprintable() else "?" for c in text)


def _set_up_again(name):
    """The next start then unpacks the Git tar and installs packages, also in a container that exists."""
    p = config.load(name)
    config.private_dir(project._unfinished(p).parent)
    project._unfinished(p).touch()


def _settle_3(ctx):
    """The projects' settings. After the Docker change, because only then their containers can be seen."""
    last = _last_move()
    for name, old in ctx.done["settings"].items():
        if not config.exists(name):
            continue
        p = config.load(name)
        known = _known(last, "projects", name, _values(p))
        take, leave = _compare(old, _values(p), known)
        made = bool(take) and docker.inspect(p.container) is not None
        if "memory" in take:
            try:
                project.set_memory(p, old["memory"])   # changes the container too
            except HmError as e:
                say(f"{name}: {e}")
                leave.append("memory")
        for f in take:
            if made and f in ("image", "docker"):   # a container cannot change these
                leave.append(f)
            elif f != "memory":
                setattr(p, f, old[f])
        took = [f for f in take if f not in leave]
        if made and "packages" in took:   # before they are saved: a second run would see no difference
            _set_up_again(name)
        if took:
            config.save(p)
            say(f"{name}: changed in hm 0.2, and used now: {', '.join(_setting(old, f) for f in took)}")
        if leave:
            say(f"{name}: these stay as they are in hm 0.3: {', '.join(_setting(_values(p), f) for f in leave)}. "
                f"Not used from hm 0.2: {', '.join(_setting(old, f) for f in leave)}")
        now, both = _values(p), known[1] or {}
        last["projects"][name] = [old, {f: old[f] if old[f] == now[f] else both.get(f) for f in FIELDS}]
    last["first"] = False
    _save_last_move(last)


def _again_lines():
    """What a second move does with things that exist in 0.3 already."""
    from . import move
    last = _last_move()
    if last is None or last["first"]:
        return []
    lines = ["", "You moved to 0.3 before and went back. What is in 0.3 since then is used, except:",
             "  Logins, settings and history of the tools: files that only 0.2 changed come from 0.2. If both changed a file,",
             "  0.3's is used, 0.2's is saved in the backup folder, and hm lists it.",
             "  Git logins and settings of a project come from 0.2 if you changed them there."]
    for old in move.find_old(move.old_containers()):
        if old.project and config.exists(old.name):
            theirs, now = _values(old.project), _values(config.load(old.name))
            take, leave = _compare(theirs, now, _known(last, "projects", old.name, now))
            if take:
                lines.append(f"  {old.name}, changed in 0.2: {', '.join(_setting(theirs, f) for f in take)}")
            if {"image", "docker"} & set(take):
                lines.append("      The image and Docker can only change if the project was never started in 0.3.")
            same = [f for f in FIELDS if theirs[f] != now[f] and f not in take]
            if same:
                lines.append(f"  {old.name} stays as it is in 0.3: {', '.join(_setting(now, f) for f in same)}. "
                             f"NOT USED FROM 0.2: {', '.join(_setting(theirs, f) for f in same)}")
    return lines


SHELL_LOGIN = re.compile(r"^[AC] /home/dev/(\.claude/\.credentials\.json|\.qwen/(?:oauth_creds\.json|\.env)|\.gemini/\S*oauth\S*)$", re.M)


def _shell_login_lines():
    """hm 0.2.0 and older kept a login in the container when claude, qwen or agy was started in hm enter."""
    from . import move
    names = [name.removeprefix("hm-") for name, data in move.old_containers().items()
             if name == move._labels(data).get(move.COMPOSE) and SHELL_LOGIN.search(docker.try_run(["diff", name])[1])]
    return [f"  Logins that are only in the old container of {', '.join(names)}, because claude, qwen or agy was started",
            "  in a shell of hm 0.2.0 or older. Log in to that tool once more."] if names else []


STEPS = [
    Step(2, 3, "Move your projects and logins from hm 0.2 to 0.3", restarts=True, old_hm="0.2.2", plan=_plan_3, check=_check_3,
         run=_run_3, verify=_verify_3, running=_running_3, undo=_undo_3, undo_plan=_undo_plan_3, undo_check=_undo_check_3),
]


# --- which layout there is

def version():
    return (ROOT / "VERSION").read_text().strip()


def current():
    return STEPS[-1].new


def state_file():
    return config.paths().config_dir / "state.json"


def read_state():
    """The contents of state.json; None if there is none. Unknown keys are kept when it is written again."""
    try:
        state = json.loads(state_file().read_text(encoding="utf-8"))
        layout, pending, history = state["layout"], state.get("pending"), state.setdefault("history", [])
        good = type(layout) is int and layout > 0 and isinstance(history, list)
        good = good and all(type(h["from"]) is int and type(h["to"]) is int and _plain(h["backup"]) for h in history)
        good = good and (pending is None or (type(pending["to"]) is int and _plain(pending["backup"]) and isinstance(pending["done"], dict)))
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        good = False
    if not good:
        copy = _state_copy()
        raise HmError(f"Cannot read {state_file()}, which says how your data is stored. Nothing was changed.\n"
                      + (f"The version before its last change is {copy}. To use it: cp {copy} {state_file()}, then: hm update\n" if copy.exists() else "")
                      + "If no update was cut off, you can also remove the damaged file: hm then looks at your data itself, "
                        "but can no longer take an update back.")
    return state


def _plain(name):
    return isinstance(name, str) and name not in ("", ".", "..") and "/" not in name


def _state_copy():
    return state_file().with_name("state.json.bak")


def write_state(state):
    if state_file().exists():   # read_state() has accepted it
        config.write_private(_state_copy(), state_file().read_text(encoding="utf-8"))
    config.write_private(state_file(), json.dumps(state, indent=2) + "\n")


def _project_files():
    return sorted((config.paths().config_dir / "projects").glob("[!.]*.json"))


def layout(strict=False):
    """The layout of the data on this machine; None on a new one. With strict it fails when Docker,
    which may have logins of 0.2, cannot be asked."""
    state = read_state()
    if state:
        return state["layout"]
    if config.old_settings():
        return 2
    if _project_files():
        return 3   # the first layout with these files; state.json was lost
    from . import move
    try:
        return 2 if move.needed() else None   # "hm up FOLDER" of 0.2 saved no settings
    except HmError:
        if strict:
            raise
        return None


def gate(command):
    """Stops a command that would not understand the data. Changes and prints nothing: hm acp's stdout
    belongs to the editor. The caller prints the error to stderr."""
    if command in OPEN_COMMANDS:
        return
    found = layout()
    if found is not None and found != current():
        raise HmError(TOO_OLD if found < current() else TOO_NEW)


def start_new():
    """For hm setup on a new machine, when Docker can be reached and before its settings are changed."""
    found = layout(strict=True)
    if found is None:
        write_state({"layout": current(), "hm": version(), "history": []})
    elif found != current():
        raise HmError(TOO_OLD if found < current() else TOO_NEW)


def pending():
    """The steps that this machine still needs, in order."""
    at, steps = layout(), []
    if at is None:
        return []
    if at > current():
        raise HmError(TOO_NEW)
    for step in STEPS:
        if step.old == at:
            steps.append(step)
            at = step.new
    if at != current():
        raise HmError(f"This hm does not know how to update data with layout {at}. Nothing was changed.")
    return steps


# --- running them

def running_tools():
    """["claude@work in app"] for every project that runs now."""
    return [f"{tool} in {p.name}" for p in config.all_projects() for tool in project.sessions(p)
            if tool.partition("@")[0] in config.TOOLS]


def plan_lines(steps):
    lines = []
    for n, step in enumerate(steps, 1):
        lines += [f"Step {n} of {len(steps)}: {step.title}", *step.plan(_seen(step)),
                  "Projects are stopped for this." if step.restarts else "Projects keep running.", ""]
    return lines


def _seen(step):
    """A context for plan() and check(): what a cut-off run has done, and no backup folder."""
    work = (read_state() or {}).get("pending") or {}
    return Context(done=dict(work["done"]) if work.get("to") == step.new and not work.get("undo") else {})


def problems(step, stop_running):
    found = list(step.check(_seen(step)))
    busy = step.running(_seen(step)) if step.restarts and not stop_running else []
    return found + ([_busy(busy)] if busy else [])


def _busy(tools):
    # hm 0.2.2 shows this too, and does not know the option.
    return f"Still running: {', '.join(tools)}. Finish there first, or, with hm 0.3 or newer, add --stop-running."


def backups():
    return config.paths().data_dir / "backup"


def _new_backup(at):
    """A folder with a copy of all settings. A step adds what else it changes."""
    name = start = f"{at}-{time.strftime('%Y%m%d-%H%M%S')}"
    n = 1
    while (backups() / name).exists():
        name, n = f"{start}-{n}", n + 1
    folder = config.private_dir(backups() / name)
    if config.paths().config_dir.exists():
        shutil.copytree(config.paths().config_dir, folder / "config", symlinks=True)
    return name


def _ways_on(step):
    return ["To go on when this is solved: hm update", *(["To go back: hm update --undo"] if step.undo else [])]


@contextlib.contextmanager
def _say_how_to_go_on(*lines):
    """A step that fails halfway leaves the machine between two versions. Every way out is named."""
    import tarfile
    try:
        yield
    except KeyboardInterrupt:
        raise HmError("\n".join(["Interrupted.", *lines])) from None
    except (HmError, OSError, tarfile.TarError) as e:
        raise HmError("\n".join([str(e), *lines])) from None


def run_step(step, old_hm=""):
    """Runs one step, or finishes one that was cut off. It counts only after verify(). old_hm is the
    version that was used until now, if that is known."""
    state = read_state() or {"layout": step.old, "hm": "", "history": []}
    work = state.get("pending")
    if not work or work["to"] != step.new:
        work = {"to": step.new, "backup": _new_backup(step.old), "done": {}}
    elif work.get("undo"):   # taking it back was cut off, so nothing counts as done
        work = {"to": step.new, "backup": work["backup"], "done": {}, "old_hm": work.get("old_hm", "")}
    work["old_hm"] = old_hm or work.get("old_hm", "")
    state["pending"] = work
    # Written before the first change: the old files that tell the layout may be gone after it.
    write_state(state)
    ctx = Context(backups() / work["backup"], work["done"], lambda: write_state(state))
    with _say_how_to_go_on(f"Not finished: {step.title}. Your old data is still there.",
                           *(["Your projects may be stopped now."] if step.restarts else []), *_ways_on(step)):
        step.run(ctx)
        bad = step.verify(ctx)
    if bad:
        # All of it runs again next time, because what was noted as done is not good.
        work["done"] = {}
        write_state(state)
        raise HmError("\n".join([f"Not finished: {step.title}", *(f"  {b}" for b in bad),
                                 "Your old data is still there.", *_ways_on(step)]))
    state.update(layout=step.new, hm=version())
    if not _is_done(state, step):   # it is when only taking it back was cut off
        state["history"].append({**_entry(step.old, step.new, work["backup"]), "old_hm": work["old_hm"]})
    del state["pending"]
    write_state(state)


def _done(state):
    """The history without what was taken back."""
    done = []
    for h in state["history"]:
        if h["to"] > h["from"]:
            done.append(h)
        elif done:
            done.pop()
    return done


def _is_done(state, step):
    done = _done(state)
    return bool(done) and done[-1]["to"] == step.new


def _entry(old, new, backup):
    return {"from": old, "to": new, "hm": version(), "date": time.strftime("%Y-%m-%d %H:%M:%S"), "backup": backup}


def run_steps(steps, stop_running=False, old_hm=""):
    """The caller has shown the plan and asked."""
    for n, step in enumerate(steps):
        bad = problems(step, stop_running)
        if bad:
            raise HmError("\n".join([*bad, "Nothing was changed." if n == 0 else
                                     f"{n} of {len(steps)} steps are done. Then run: hm update"]))
        say(f"Step {n + 1} of {len(steps)}: {step.title}")
        run_step(step, old_hm if n == 0 else "")   # the later ones start from a layout that version never had


def note_version():
    """Remembers which hm last worked with this data."""
    state = read_state()
    if state and state.get("hm") != version() and state["layout"] == current():
        write_state({**state, "hm": version()})


# --- settings of 0.2 that turn up after the move, for example because 0.2 was installed again without an undo

def strays():
    return config.old_settings() if layout() == current() else []


def stray_names():
    return ", ".join(_plain_text(f.stem) for f in strays())


def stray_plan():
    """(lines, tools that run now)"""
    from . import move
    lines, busy = move.preview()
    for old in move.find_old(move.old_containers()):
        if old.project and config.exists(old.name):
            theirs, now = _values(old.project), _values(config.load(old.name))
            other = [f for f in FIELDS if theirs[f] != now[f]]
            lines.append(f"  {old.name} exists in 0.3 already and keeps its settings."
                         + (f" NOT USED FROM 0.2: {', '.join(_setting(theirs, f) for f in other)}" if other else ""))
    return lines, busy


def carry_strays():
    """The caller has shown stray_plan() and asked. Docker's settings are right already."""
    from . import move
    _new_backup(current())
    move.carry()


# --- taking the last one back

def old_version(step):
    """The hm to install again for the data from before this step: the one that was used, when it has
    hm update. The user pastes this into a command, so it is only ever a version number."""
    def number(text):
        return tuple(map(int, text.split("."))) if isinstance(text, str) and re.fullmatch(r"\d{1,6}(\.\d{1,6}){2}", text, re.A) else ()
    state = read_state() or {"history": []}
    for note in [state.get("pending") or {}, *reversed(state["history"])]:
        found = note.get("old_hm")
        if note.get("to") == step.new and number(step.old_hm) <= number(found) < number(version()):
            return found
    return step.old_hm


def last_step():
    """(step, name of its backup), a cut-off one too; (None, "") if there is none."""
    state = read_state()
    if not state:
        return None, ""
    if state["layout"] > current():
        raise HmError(TOO_NEW)
    if state.get("pending"):
        new, backup = state["pending"]["to"], state["pending"]["backup"]
    else:
        done = _done(state)
        if not done or done[-1]["to"] != state["layout"]:
            return None, ""
        new, backup = done[-1]["to"], done[-1]["backup"]
    return next((s for s in STEPS if s.new == new), None), backup


def undo_problems(step, backup, stop_running):
    if step.undo is None:
        return [f"This cannot be taken back: {step.title}. The settings from before are in {backups() / backup}"]
    if not (backups() / backup).is_dir():
        return [f"The backup {backups() / backup} is gone, so this cannot be taken back."]
    bad = step.undo_check(_seen(step))
    if bad or not step.restarts or stop_running or not _docker_answers():   # then undo_plan says that it cannot see them
        return bad
    busy = [*running_tools(), *step.running(_seen(step))]
    return [_busy(busy)] if busy else []


def undo_step(step, backup):
    """The caller has shown step.undo_plan and asked. Can be run again when it was cut off."""
    state = read_state()
    # The old number first: until this is finished, no other command may use the data.
    work = state.get("pending")
    if not (work and work.get("undo")):
        work = {"to": step.new, "backup": backup, "undo": True, "done": {}, "old_hm": (work or {}).get("old_hm", "")}
    state.update(layout=step.old, pending=work)
    write_state(state)
    with _say_how_to_go_on("Not finished. To try again: hm update --undo", "To stay with the new version: hm update"):
        step.undo(Context(backups() / backup, work["done"], lambda: write_state(state)))
    if _is_done(state, step):   # not when it was cut off before it counted
        state["history"].append(_entry(step.new, step.old, backup))
    del state["pending"]
    write_state(state)
