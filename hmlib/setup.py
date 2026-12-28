"""hm setup: Docker, your access to it, and the settings that keep root in a project from being root here.
hm update uses docker_plan() and change_docker() too, after it has carried over the projects of hm 0.2."""
import contextlib
import difflib
import grp
import json
import os
import pwd
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import config, docker, migrations, move, project, ui
from .errors import HmError

USER = "hm-remap"
BASE = 1000000
COUNT = 65536          # IDs in a container
SUBUID, SUBGID = "/etc/subuid", "/etc/subgid"
DAEMON = "/etc/docker/daemon.json"
BEFORE = DAEMON + ".before-hm"
WAIT = 60              # seconds that Docker gets to answer after a restart
runner = subprocess.run   # for everything but docker; tests replace it


# --- from old text to new text

def _ours(text):
    """(base, owner) when the lines for hm-remap are exactly the ones hm writes, else None."""
    lines = [line for line in text.splitlines() if line.startswith(USER + ":")]
    m = re.fullmatch(rf"{USER}:(\d+):1000\n{USER}:(\d+):1\n{USER}:(\d+):{COUNT - 1001}", "\n".join(lines))
    return (int(m[1]), int(m[2])) if m and int(m[3]) == int(m[1]) + 1001 else None


def free_base(texts, owners, base=BASE):
    """The first block of IDs from base on that nobody in these files has. The owner's own ID must be
    outside of it: the kernel refuses a map that uses an ID twice."""
    taken = [(owner, 1) for owner in owners]
    for line in "\n".join(texts).splitlines():
        m = re.fullmatch(r"([^:#]+):(\d+):(\d+)\s*", line)
        if m and m[1] != USER:
            taken.append((int(m[2]), int(m[3])))
    while any(start < base + COUNT and base < start + count for start, count in taken):
        base += COUNT
    if base + COUNT >= 1 << 32:
        raise HmError(f"No free range of {COUNT} IDs is left in {SUBUID} or {SUBGID}.")
    return base


def subid_text(old, owner, base=BASE):
    """/etc/subuid or /etc/subgid with hm's three lines. Docker counts IDs in the order of the lines:
    0-999 become unused IDs, 1000 becomes the owner, and the rest unused IDs again."""
    ours = _ours(old)
    if ours:
        if ours[1] != owner:
            raise HmError(f"hm is already set up here for the user or group with ID {ours[1]}. Only one person on a machine can use it.")
        return old   # another base would hide every project
    base = free_base([old], [owner], base)
    rest = [line for line in old.splitlines() if not line.startswith(USER + ":")]
    return "\n".join([*rest, f"{USER}:{base}:1000", f"{USER}:{owner}:1", f"{USER}:{base + 1001}:{COUNT - 1001}"]) + "\n"


def _daemon(text):
    try:
        data = json.loads(text) if text.strip() else {}
    except ValueError as e:
        raise HmError(f"{DAEMON} is not valid JSON ({e}). Correct it first. Nothing was changed.") from None
    if not isinstance(data, dict) or not isinstance(data.get("features", {}), dict):
        raise HmError(f"{DAEMON} does not look like Docker's settings. Correct it first. Nothing was changed.")
    return data


def daemon_json(old):
    """Docker's settings with hm's three in them, and everything else as it was."""
    data = _daemon(old)
    if data.get("userns-remap", "") not in ("", USER):
        raise HmError(f"Docker here already maps users in its own way (userns-remap is {data['userns-remap']!r} in {DAEMON}). "
                      "hm needs another map, and there can be only one. Nothing was changed.")
    new = {**data, "userns-remap": USER, "live-restore": True,
           "features": {**data.get("features", {}), "containerd-snapshotter": False}}   # it cannot remap users
    return old if new == data else json.dumps(new, indent=2) + "\n"


# --- the machine

def _sh(*args, input=None, check=True):
    done = runner(list(args), input=input, text=True, stdout=subprocess.PIPE)
    if check and done.returncode != 0:
        raise HmError(f"This failed: {' '.join(args)}")
    return done.stdout or "", done.returncode


def _read(path):
    try:
        return Path(path).read_text(encoding="utf-8")
    except FileNotFoundError:
        return ""
    except PermissionError:
        return _sh("sudo", "cat", path)[0]


def _put(path, text, check=(), like=None):
    """Replaces a system file in one step, so a crash never leaves half of /etc/subuid. It stays as
    private as it was, or as the file it is a copy of."""
    path, like = os.path.realpath(path), like or path
    mode = f"{os.stat(like).st_mode & 0o777:o}" if os.path.exists(like) else "644"
    new = path + ".hm-new"
    _sh("sudo", "mkdir", "-p", os.path.dirname(path))
    _sh("sudo", "sh", "-c", 'umask 077; cat > "$1"', "sh", new, input=text)
    _sh("sudo", "chmod", mode, new)
    if check and _sh(*check, new, check=False)[1] != 0:
        _sh("sudo", "rm", "-f", new)
        raise HmError(f"Docker does not accept the new settings for {path}, see above. The file was not changed.")
    _sh("sudo", "mv", "-f", new, path)


def _systemd():
    return os.path.isdir("/run/systemd/system")


def _restart_docker():
    """True when Docker answers again."""
    if _systemd():
        _sh("sudo", "systemctl", "reset-failed", "docker.service", check=False)   # it refuses a fourth start within a minute
        _sh("sudo", "systemctl", "restart", "docker", check=False)
    else:
        _sh("sudo", "service", "docker", "restart", check=False)
    with ui.busy("Waiting for Docker"):
        for _ in range(WAIT):
            if docker.try_run(["version"])[0] == 0:
                return True
            time.sleep(1)
    return False


@contextlib.contextmanager
def _hangups():
    """A lost connection (SIGHUP) or a kill becomes like Ctrl-C, so what is half done is put back. Only once:
    nothing may stop that then."""
    signals = (signal.SIGHUP, signal.SIGTERM)

    def gone(number, frame):
        for s in signals:
            signal.signal(s, signal.SIG_IGN)
        raise KeyboardInterrupt
    before = {s: signal.signal(s, gone) for s in signals}
    try:
        yield
    finally:
        for s, handler in before.items():
            signal.signal(s, handler)


def _switch(new, old, good):
    """Gives Docker other settings. When it does not work with them, the old ones come back."""
    problem, placed = "Docker did not work with the new settings", False
    try:
        _put(DAEMON, new, check=("sudo", "dockerd", "--validate", "--config-file"))
        placed = True
        if _restart_docker() and good():
            return
    except HmError:
        if not placed:
            raise
    except KeyboardInterrupt:
        problem = "This was interrupted"
    _put(DAEMON, old)
    if _restart_docker():
        raise HmError(f"{problem}, so the previous ones are back and Docker runs with them. See: sudo journalctl -u docker")
    raise HmError(f"{problem}. The previous ones are back in {DAEMON}, but Docker does not answer. See: sudo journalctl -u docker")


def _changes(path, old, new):
    lines = list(difflib.unified_diff(old.splitlines(), new.splitlines(), lineterm="", n=0))[2:]
    return [f"  {path}:", *(f"    {line}" for line in lines if not line.startswith("@@"))] if lines else []


def _shown(names):
    """For people: a project by its own name, and every other container by the name that Docker knows."""
    ours = {p.container: p.name for p in config.all_projects()}
    return ", ".join(dict.fromkeys(ours.get(n.partition("-port-")[0], n) for n in names))


def _running():
    return docker.run(["ps", "--format", "{{.Names}}"], quiet=True).split()


# --- hm setup

def parser():
    ap = ui.Parser(prog="hm setup", usage="hm setup [--check | --undo] [--yes]", description="Prepares this machine: installs Docker if it is missing, lets you use it, "
                                 "and changes its settings so that root in a project is not root here. "
                                 "It shows every change and asks first. It is safe to run again.")
    ap.add_argument("-y", "--yes", action="store_true", help="do not ask")
    what = ap.add_mutually_exclusive_group()
    what.add_argument("--check", action="store_true", help="only look if this machine and your projects are in order")
    what.add_argument("--undo", action="store_true", help="give Docker its previous settings back")
    return ap


def setup(argv):
    args = parser().parse_args(argv)
    if args.check:
        from . import check
        docker.join_group([sys.executable, "-I", str(Path(__file__).resolve().parent.parent / "hm"), "setup", *argv])
        return check.check()
    if os.geteuid() == 0:
        raise HmError("Run hm setup as your normal user, not with sudo. It asks for your password when it needs it.")
    if args.undo:
        if move.moved():   # the projects of 0.2 have to go back too, and hm update keeps track of that
            from . import update
            return update.update(["--undo", *(["--yes"] if args.yes else [])])
        return undo(args.yes)
    _docker_itself(args.yes)
    # This terminal does not have a new group yet, so hm starts again with it.
    docker.join_group([sys.executable, "-I", str(Path(__file__).resolve().parent.parent / "hm"), "setup", *argv])
    try:
        docker.info()   # says what to do when Docker cannot be reached
    except HmError:
        if _daemon(_read(DAEMON)).get("userns-remap") == USER:   # hm's settings may be the reason
            raise HmError("Docker does not answer. See why: sudo journalctl -u docker. To start it: sudo systemctl restart docker\n"
                          "If it does not start with the settings that hm gave it, this puts the earlier ones back: hm setup --undo") from None
        raise
    migrations.start_new()   # stops when there is something of an older hm: the change below would hide it
    lines = docker_plan()
    if lines:
        # Docker itself may have been installed just before this.
        ui.confirm(lines, args.yes, "Docker's settings were not changed. hm needs them. When you are ready: hm setup")
        change_docker()
    ui.done("Docker is ready. Next: hm init")


def _docker_itself(yes):
    user = pwd.getpwuid(os.getuid()).pw_name
    install = not shutil.which("docker")
    works = not install and docker.try_run(["version"])[0] == 0
    start = not works and _systemd() and _sh("systemctl", "is-active", "docker", check=False)[1] != 0
    join = not works and user not in _members("docker")
    if not (install or join):
        if start:
            _sh("sudo", "systemctl", "enable", "--now", "docker", check=False)
        return
    lines = ["hm setup does this first, with sudo:"]
    if install:
        lines.append("  Install Docker, with the script from https://get.docker.com")
    if join:
        lines.append(f"  Add {user} to the docker group. Its members can do anything on this machine, like root.")
    ui.confirm(lines, yes)
    if install:
        with tempfile.TemporaryDirectory() as folder:
            script = os.path.join(folder, "get-docker.sh")
            _sh("curl", "-fsSL", "https://get.docker.com", "-o", script)
            if runner(["sudo", "sh", script]).returncode != 0:
                raise HmError("Docker could not be installed, see above. Run hm setup again when that is fixed.")
    if start:
        _sh("sudo", "systemctl", "enable", "--now", "docker", check=False)
    if join and user not in _members("docker"):   # the script may have done it
        _sh("sudo", "groupadd", "-f", "docker")
        _sh("sudo", "usermod", "-aG", "docker", user)


def _members(group):
    try:
        entry = grp.getgrnam(group)
    except KeyError:
        return []
    return entry.gr_mem + [u.pw_name for u in pwd.getpwall() if u.pw_gid == entry.gr_gid]


def _texts():
    """The three files as they are, and as hm needs them."""
    uid, gid, daemon = _read(SUBUID), _read(SUBGID), _read(DAEMON)
    owner, group = os.getuid(), os.getgid()
    ours = _ours(uid) or _ours(gid)
    base = ours[0] if ours else free_base([uid, gid], [owner, group])
    return [(SUBUID, uid, subid_text(uid, owner, base)), (SUBGID, gid, subid_text(gid, group, base)), (DAEMON, daemon, daemon_json(daemon))]


def _has_user():
    try:
        pwd.getpwnam(USER)
        return True
    except KeyError:
        return False


def docker_plan():
    """Lines that say what change_docker() would do; none when there is nothing to do. Changes nothing.
    Raises HmError when it cannot be done here."""
    info = docker.info()
    if any(o.startswith("name=rootless") for o in info.get("SecurityOptions") or []):
        raise HmError("This is a rootless Docker. hm needs the one that runs as a system service.")
    files, done = _texts(), docker.remapped(info)
    changes = [line for path, old, new in files for line in _changes(path, old, new)]
    if done and not changes:
        return []
    lines = ["Root in a project must not be root on this machine. For that, hm changes these settings, with sudo:", *changes]
    if not _has_user():
        lines.append(f"  A new system user {USER}, that nobody can log in as.")
    lines.append("  Docker restarts.")
    if not done:
        old, running = move.old_containers(), _running()
        others = [n for n in docker.run(["ps", "-a", "--format", "{{.Names}}"], quiet=True).split() if n not in old]
        lines += ["", "Docker then no longer shows the containers, images and volumes it has now. They are not deleted, "
                      "and can be brought back. Images are downloaded again when something needs them."]
        if others:
            lines.append(f"OTHER CONTAINERS THAT DISAPPEAR FROM DOCKER THIS WAY: {_shown(others)}")
        if set(running) - set(old):
            lines.append(f"Running now, and stopped by this: {_shown(n for n in running if n not in old)}")
    return lines


@_hangups()
def change_docker():
    """The caller has shown docker_plan() and asked. Can be run again when it was cut off."""
    done = docker.remapped(docker.info())
    if not _has_user():
        _sh("sudo", "useradd", "-r", "-U", "-s", "/usr/sbin/nologin", USER)
    files = _texts()   # only now: useradd can write to these files
    if done and all(old == new for _, old, new in files):
        return
    for path, old, new in files[:2]:
        if new != old:
            _put(path, new)
    _, old, new = files[2]
    if _daemon(old).get("userns-remap") != USER:   # otherwise the earlier copy is the right one
        _put(BEFORE, old if old.strip() else "{}\n", like=DAEMON)
    # With live-restore they would go on, where Docker no longer sees them.
    running = [] if done else _running()
    try:
        if running:
            docker.run(["stop", *running], quiet=True)
        _switch(new, old if old.strip() else "{}\n", lambda: docker.remapped(docker.info()))
    except (HmError, KeyboardInterrupt):
        if running:
            docker.try_run(["start", *running])
        raise


def _still_remapped():
    try:
        return docker.remapped(docker.info())
    except HmError:
        return False


@_hangups()
def undo(yes):
    """Also what hm update --undo runs, with yes: it has asked."""
    now, before = _read(DAEMON), _read(BEFORE)
    remapped = _daemon(now).get("userns-remap") == USER
    # An earlier undo can have been cut off between the file and the restart. Then only Docker still has them.
    restart = not remapped and bool(before.strip()) and not _daemon(now).get("userns-remap") and _still_remapped()
    if not (remapped or restart or move.moved()):
        raise HmError("There is nothing to undo: Docker does not have hm's settings.")
    if remapped and not before.strip():
        raise HmError(f"{BEFORE} is gone, so hm does not know the previous settings. Remove the line with \"userns-remap\" "
                      f"from {DAEMON} yourself, then run: sudo systemctl restart docker")
    if remapped:
        before = migrations._undo_text(now, before)   # only hm's settings: the rest may have been changed since
    lines = ["This goes back to how it was before hm setup:"]
    running = []
    if remapped or restart:
        try:
            running = _running()
        except HmError:   # hm's settings may be the reason
            lines.append("  Docker does not answer now, so hm cannot see or stop what runs in your projects.")
        lines += [*_changes(DAEMON, now, before), "  Docker restarts. It then shows its earlier containers, images and volumes again.",
                  "  Projects made with this version of hm are no longer shown. They are not deleted: hm setup or hm update brings them back."]
        if running:
            lines.append(f"  Running now, and stopped by this: {_shown(running)}")
    if move.moved():
        lines += [f"  The settings of hm 0.2 go back from {move.old_dir()} to where it looks for them.",
                  "  Tools you used since the move may ask you to log in again."]
    ui.confirm(lines, yes)
    if remapped or restart:
        try:
            if running:
                docker.run(["stop", "-t", project.STOP_SECONDS, *running], quiet=True)
            _switch(before if remapped else now, now, lambda: not docker.remapped(docker.info()))
        except (HmError, KeyboardInterrupt):
            if running:
                docker.try_run(["start", *running])
            raise
        _sh("sudo", "rm", "-f", BEFORE)
    move.put_back()
    ui.done("Docker has its previous settings back.")
