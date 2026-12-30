"""Makes, starts, stops and removes a project's container."""
import errno
import fcntl
import json
import os
import re
import shlex
import socket
import sys
import time
from contextlib import contextmanager, suppress

from . import config, disk, docker, old, plan, ui, versions
from .errors import HmError

APPARMOR_PROFILE = "/etc/apparmor.d/harness-manager"
STOP_SECONDS = "30"   # time for the Docker inside to stop its own containers

# Prints one line for each harness (claude@work), for each shell or command that hm started, also in a window, for what
# runs in such a shell, and for what goes on in the background although its shell has ended. Not for hm's own programs.
# Sent on stdin, so it also works in containers made by an older hm.
SESSIONS = r"""
cd /proc || exit 1
{ declare -A name up kind; shells=
for p in [0-9]*; do
  [ "$p" != 1 ] && [ "$p" != $$ ] && [ "$p" != "$PPID" ] || continue
  args=(); mapfile -d '' -t args 2>/dev/null < "$p/cmdline" || continue
  [ ${#args[@]} -gt 0 ] || continue
  tool= var= n=1
  case "${args[0]##*/}" in node|bun) n=2 ;; esac
  for a in "${args[@]:0:$n}"; do   # the program, or the script that Node runs
    case "${a##*/}" in
      claude|claude-agent-acp) tool=claude var=CLAUDE_CONFIG_DIR ;;
      qwen) tool=qwen var=QWEN_HOME ;;
      agy) tool=agy var=HOME ;;
    esac
  done
  if [ -n "$tool" ]; then
    dir="$(tr '\0' '\n' 2>/dev/null < "$p/environ" | sed -n "s/^$var=//p" | tail -n 1)"
    case "$dir" in */.accounts/"$tool"/*) echo "$tool@${dir##*/}" ;; *) echo "$tool" ;; esac
    continue
  fi
  up[$p]="$(sed -n 's/^PPid:[[:space:]]*//p' "$p/status" 2>/dev/null)"
  its="${args[0]%% *}" its="${its##*/}" its="${its#-}"   # "npm run build" can be one word there, and -bash is a login shell
  name[$p]="$its"
  case "$its ${args[*]:1:3} " in
    "tmux "*"-L hm "*|"bash "*"/boot.sh "*|containerd-shim*|"node "*" __queue-owner "*) kind[$p]=hm ;;   # the last one is acpx. Its worker is a tool
    python*"/manager.py "*) kind[$p]=chooser ;;   # of hm window. It starts the tool or the shell there
    "bash "*|"sh "*|"dash "*|"zsh "*|"fish "*) kind[$p]=shell ;;
  esac
done
for p in "${!name[@]}"; do
  case "${up[$p]:-gone}" in
    0) ;;                                             # docker exec started it
    1) [ "${kind[$p]:-}" != hm ] || continue ;;       # what started it has ended
    *) [ "${kind[${up[$p]:-gone}]:-}" = chooser ] && [ "${name[$p]}" != tmux ] || continue ;;
  esac
  echo "${name[$p]}"
  [ "${kind[$p]:-}" != shell ] || shells+=" $p "
done
for p in "${!name[@]}"; do case "$shells" in *" ${up[$p]} "*) echo "${name[$p]}" ;; esac; done; } | sort -u
"""


def find(name=None):
    """The named project, or the one that the current folder belongs to. As in hm 0.2, a folder such as . or
    ~/ws/app can stand for its project, but only one that cannot be a name."""
    if name and ("/" in name or name in (".", "..")):
        p = config.find_here(os.path.expanduser(name))
        if p is None:
            raise HmError(f"{name} is not in a project. See hm ls, or make one with: hm init {name}")
        return p
    if name:
        if old.is_old(name):
            raise HmError(f"{name} is a project of your old setup (hm 0.2), and this works only with new ones. To move it: hm update {name}")
        problem = "" if config.exists(name) else lost(name)
        if problem:
            raise HmError(problem)
        return config.load(name)
    try:
        p = config.find_here(os.getcwd())
    except FileNotFoundError:   # the folder was deleted
        p = None
    if p is None:
        raise HmError("This folder is not in a project. Name a project, see hm ls, or make one with: hm init")
    return p


def lost(name):
    """Docker has this project, but its settings file is gone, such as after an older backup of the home folder. Then this says how
    to take it back with its databases, else nothing. All that it needs is in Docker, where no agent can change it."""
    docker_hm = f"docker -H unix://{docker.SOCKET}"
    try:
        code, out = docker.try_run(["container", "inspect", f"hm-{name}"], timeout=10)
    except HmError:   # there is no Docker
        return ""
    made = json.loads(out)[0] if code == 0 else {}
    its = made.get("Config") or {}
    labels = its.get("Labels") or {}
    if (labels.get("hm.project"), labels.get("hm.role")) != (name, "project"):
        return ""
    isolated, inner = labels.get("hm.isolated") == "1", "HM_DOCKER=1" in (its.get("Env") or [])
    again = ["hm", "init", *(["--isolated"] if isolated else [its.get("WorkingDir") or "FOLDER"]), "--name", name, "--image", its.get("Image") or "IMAGE", "--docker" if inner else "--no-docker"]
    cap = (made.get("HostConfig") or {}).get("Memory") or 0
    if 0 < cap < _machine_memory()[0]:
        again += ["--memory", f"{cap >> 20}m"]
    code, out = docker.try_run(["ps", "-a", "--filter", f"label=hm.project={name}", "--filter", "label=hm.role=port", "--format", "{{.Names}}"])
    found = [f"hm-{name}", *(out.split() if code == 0 else [])]
    ports = [f"{b['HostIp']}:{b['HostPort']}:{inside.partition('/')[0]}" for port in found[1:]
             for inside, those in ((docker.inspect(port) or {}).get("HostConfig", {}).get("PortBindings") or {}).items() for b in those]
    if ports:
        again += ["--ports", " ".join(ports)]
    space = f" The last one needs {disk.RESERVE // disk.GB} GB of free disk space, and {disk.free() / disk.GB:.1f} GB is free: free some first." if disk.warning() else ""
    return (f"{name} is still there, with its databases and logins. Only its settings file is gone: {config.settings_file(name)}\n"
            "Do you have a copy of that file? Put it back, and everything is as before. Nothing stops.\n"
            f"Otherwise these commands take {name} back. What runs in it ends, and changes to its system{'' if isolated and not inner else ' other than packages'} are lost. "
            f"{'Its code, databases' if isolated else 'Databases'}, logins and the home folder in it stay.{space}\n"
            f"    {docker_hm} stop -t {STOP_SECONDS} {' '.join(found)}\n    {docker_hm} rm {' '.join(found)}\n    {shlex.join([*again, '--yes'])}")


def workdir(p):
    """The same folder as outside when that is inside the project. Never for an isolated
    project: a folder on this machine with the same path has nothing to do with it."""
    with suppress(FileNotFoundError):
        here = os.path.realpath(os.getcwd())
        if not p.isolated and config.inside(here, p.dir):
            return here
    return p.code_dir


@contextmanager
def lock(p):
    """One hm at a time may make, start, stop or remove a project."""
    with _lock_file(p.name, p.name):
        yield


@contextmanager
def _lock_file(file, what):
    folder = config.private_dir(config.paths().data_dir / "locks")
    with open(folder / f"{file}.lock", "a") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            with ui.busy(f"Waiting for another hm that is working on {what}"):
                fcntl.flock(f, fcntl.LOCK_EX)
        yield


def _unfinished(p):
    """This file exists while a container is not set up yet, also after a crash."""
    return config.paths().data_dir / "locks" / f"{p.name}.unfinished"


def _running(found):
    return bool(found and found["State"]["Running"])


def is_running(p):
    return _running(docker.inspect(p.container))


# --- making and starting

def create(p):
    """Makes the container and sets it up. Run again after a failure, it goes on where it stopped."""
    with lock(p):
        _ensure(p)


def ensure_reachable(p):
    """What docker.inspect says about its container."""
    try:
        return docker.inspect(p.container)
    except HmError as e:
        from . import setup   # it needs this module itself
        if p.extra.get("from") and old.running(p.name):   # you went back to hm 0.2 for a while
            raise HmError(f"{p.name} runs in your old setup (hm 0.2), and hm's own Docker does not answer. To use the old one: hm update --undo {p.name}") from None
        if p.extra.get("from") and not os.path.islink(setup.ENABLED):   # after hm setup --undo
            raise HmError(f"{e}\nOr take {p.name} back to your old setup (hm 0.2): hm update --undo {p.name}") from None
        raise


def ensure_running(p):
    """True when it works in another folder than the one you see, and this said so."""
    found = ensure_reachable(p)
    if _running(found) and not _unfinished(p).exists():
        there = elsewhere(p, found)
        if there:
            ui.warn(there)
        return bool(there)
    with lock(p):
        _ensure(p)
    return False


def elsewhere(p, found):
    """What to say when a running project works in another folder than p.dir, else nothing."""
    there = None if p.isolated or not found else other_folder(found["State"].get("Pid"), p.dir)
    return there and f"{p.name} still works in {where(there)} To use {ui.home(p.dir, sys.stderr)}: hm stop {p.name}, then hm enter {p.name}"


def where(there):
    """Half a sentence about what other_folder() found."""
    return ("the folder that was deleted while it ran, not in the new one." if there == DELETED else
            f"{ui.home(there, sys.stderr)}, because the folder was moved or replaced while it ran.")


DELETED = "//deleted"   # the kernel puts this behind the name
LOCAL = ("ext4", "xfs", "btrfs", "overlay")   # on a network drive, it can say so of a folder that is still there


def _mounts(pid):
    """[(file system and its type, folder in it, where that is)] as this process sees them. Everybody may read it. The folder has the name
    that it has now, also when somebody renamed it since."""
    with open(f"/proc/{pid}/mountinfo", encoding="utf-8", errors="surrogateescape") as f:
        lines = [line.split(" ") for line in f]
    return [(f"{words[2]} {words[words.index('-') + 1]}", *(re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), word) for word in words[3:5])) for words in lines]


def other_folder(pid, folder):
    """Where the process of a container works in place of this folder. A container keeps the folder that it started with, also
    after a mv. DELETED if that one is gone. None if it is the right one, and also when anything is unclear."""
    def place(path):   # (file system, folder in it). The last mount counts, when two are in the same place
        system, root, at = max(enumerate(m for m in here if config.inside(path, m[2])), key=lambda m: (len(m[1][2]), m[0]))[1]
        return system, os.path.normpath(os.path.join(root, os.path.relpath(path, at)))
    try:
        system, root = next(m[:2] for m in reversed(_mounts(pid)) if m[2] == folder)
        here = _mounts("self")
        if not os.path.isdir(folder) or place(os.path.realpath(folder)) == (system, root):
            return None
        if root.endswith(DELETED):
            return DELETED if system.split()[1] in LOCAL else None
        for its, top, at in here:
            path = os.path.normpath(os.path.join(at, os.path.relpath(root, top)))
            if its == system and config.inside(root, top) and os.path.isdir(path) and place(path) == (system, root) and not os.path.samefile(path, folder):
                return path
    except (OSError, ValueError, StopIteration):
        pass
    return None


def _ensure(p):
    found = docker.inspect(p.container)
    if found and (found["Config"].get("Labels") or {}).get("hm.project") != p.name:
        raise HmError(f"hm cannot start {p.name}: Docker has something else under the name that it needs, which this hm did not make. "
                      f"See it with docker -H unix://{docker.SOCKET} ps -a, rename or remove it, then run: hm enter {p.name}")
    if not _running(found):
        _check_dir(p)
        _check_old_side(p)
    if found is None:
        again = docker.inspect(f"hm-{p.name}-home", "volume") and not _unfinished(p).exists()
        if again:
            ui.note(f"Something removed {p.name} from Docker, so hm makes it again. Your code, home folder and logins are kept, "
                    "and the packages you had installed are installed again. Other changes to its system are lost.")
        _make(p, again)
    _note_version(p, found)
    if not _running(found):
        try:
            with ui.busy(f"Starting {p.name}"):
                _link(p)
                docker.run(["start", p.container], quiet=True)
        except HmError as e:
            if "no space left" in str(e).lower() or disk.free() < disk.AGAIN:   # then hm could not make it again
                raise HmError(f"{p.name} does not start, because the disk is full: {disk.free() / disk.GB:.1f} GB is free. Nothing in it is lost. {disk.tips()}"
                              f"Then: hm enter {p.name}. Docker said: {e}") from None
            raise HmError(f"{p.name} does not start. {e}\nIf that cannot be solved, run: docker -H unix://{docker.SOCKET} rm {p.container}, and then: hm enter {p.name}\n"
                          "That makes the project again and keeps its code, home folder, logins and Docker data.") from None
    if _unfinished(p).exists():
        _set_up(p)
    for port in p.ports:
        try:
            _open_port(p, port)
        except HmError as e:
            address, outside, inside = config.port_parts(port)
            other = f"{'' if address == '127.0.0.1' else address + ':'}{_other(outside)}:{inside}"
            ui.warn(f"Port {port} is not open. {e}\nTo do that: hm set {p.name} port-={inside} port+={other}")
    if not _running(found):
        with suppress(HmError):
            _see_that_it_is_apart(p)


# portd.py listens in every project. When hm's firewall rules are there, no other project gets an answer from it.
KNOCK = 'for a; do timeout 0.5 bash -c "exec 3<>/dev/tcp/$a/19999" & done; for j in $(jobs -p); do wait "$j" && exit 0; done; exit 1'


def _see_that_it_is_apart(p):
    """Another program can remove hm's firewall rules, and everything goes on without them. Only root can look at the rules,
    so this tries whether the project reaches others that run."""
    found = {}
    for name in docker.run(["ps", "--filter", "label=hm.role=project", "--format", "{{.Names}}"], check=False, quiet=True).split():
        its = (docker.inspect(name) or {}).get("NetworkSettings") if name != p.container and len(found) < 3 else None
        found |= {name.removeprefix("hm-"): n["IPAddress"] for n in ((its or {}).get("Networks") or {}).values() if n.get("IPAddress")}
    if found and docker.try_run(plan.exec_args(p, ["bash", "-c", KNOCK, "bash", *found.values()], tty=False, cwd="/", interactive=False))[0] == 0:
        ui.warn(f"WARNING: {p.name} is not kept apart from your other new projects ({', '.join(found)}). Something removed hm's firewall rules. hm puts them back within half a minute. If you see this again, run: hm setup --check")


def _note_version(p, found):
    """Which version the project has, as it is saved. A new container has the one of this hm, and its label says which one that was, also when
    hm was cut off before it could save it. No project can change a label."""
    saved = config.load(p.name) if config.exists(p.name) else p   # move.py saves it when all is done
    made_by = versions.own() if found is None else (found["Config"].get("Labels") or {}).get(versions.LABEL)
    if made_by and (found is None or made_by != saved.made_by):
        saved.made_by = saved.version = versions.check(made_by)
        if saved is not p:
            config.save(saved)
    p.made_by, p.version = saved.made_by, saved.version


def _link(p):
    """Gives the project its version, before every start: root in there can change or remove the link."""
    if not p.version:
        return
    version = p.version
    if not versions.guest(version).is_dir():
        versions.own_guest()
        version = versions.own()
        ui.warn(f"The files of hm {versions.number(p.version)}, which {p.name} had, are not on this machine any more. It starts with those of hm {versions.number(version)}.")
    docker.run(["cp", "-", f"{p.container}:/"], input=versions.link(version), quiet=True)


def _check_dir(p):
    if p.isolated:
        return
    keeps = f"hm rm is not needed for this. It would delete the databases and Git logins of {p.name}."
    if not os.path.isdir(p.dir):
        raise HmError(f"The project folder {p.dir} does not exist. {p.name} needs it in that place, and then goes on with its databases and logins.\n"
                      f"If you renamed or moved it, move it back:\n    mv NEW-FOLDER {shlex.quote(p.dir)}\n"
                      f"Or keep the new place, such as another disk, and show the folder here too:\n    mkdir -p {shlex.quote(p.dir)} && {_show_too('NEW-FOLDER', p.dir)}\n{keeps}")
    # An agent in a project around this one could put a link here, to a folder it must not see.
    if os.path.realpath(p.dir) != p.dir:
        parts = p.dir.split("/")
        link = next(at for at in ("/".join(parts[:n]) for n in range(2, len(parts) + 1)) if os.path.islink(at))
        its = shlex.quote(link)
        raise HmError(f"{link} is a link to {os.path.realpath(link)} now, so hm does not open {p.dir}. "
                      "If you did not do that, an agent may have: put the folder back.\n"
                      f"If you moved it yourself, such as to another disk, put a folder in place of the link, and show the new one in it. Then {p.name} goes on with its databases "
                      f"and logins:\n    rm {its} && mkdir {its} && {_show_too(os.path.realpath(link), link)}\n{keeps}")


def _show_too(new, old):
    """Shows a folder in a second place. For Docker and hm it is a folder there, not a link."""
    line = " ".join(path.replace(" ", "\\040") for path in (new, old)) + " none bind,nofail 0 0"
    return f"sudo mount --bind {shlex.quote(new)} {shlex.quote(old)}\nThat lasts until this machine restarts. To keep it, add this line to /etc/fstab:\n    {line}"


def _check_old_side(p):
    """A project that came from hm 0.2 still has its old containers. The agents of both would overwrite each other's work."""
    if p.extra.get("from") and old.running(p.name):
        raise HmError(f"{p.name} runs in your old setup (hm 0.2) right now, and only one of the two may use its folder. Someone started the old one "
                      f"by hand. To stop that one and go on here: hm update {p.name}. To go back to it: hm update --undo {p.name}")


def _make(p, again=False):
    """again: it was there before, and its data still is."""
    info = docker.info()
    if not docker.remapped(info):
        raise HmError("Docker does not separate root in a project from root on this machine yet, "
                      "so hm does not start projects. Run: hm setup")
    guest = versions.own_guest()
    disk.check(reserve=disk.AGAIN if again else disk.RESERVE)
    from . import tools
    tools.ensure_tools()
    host = this_host(info)
    check_profile(p, host)
    if not p.isolated:
        config.private_dir(host.accounts_dir)   # Docker would make it as root
    if os.getuid() and os.stat(guest).st_uid == os.getuid():
        ui.warn(f"WARNING: this hm does not run from its .deb package. Its scripts in {guest} belong to you, so root in any "
                "project, also in an isolated one, can change them, and they run in every project. Only use this to develop hm.")
    get_image(p.image)
    ui.step(f"Making {p.name} from {p.image}")
    if docker.inspect(p.network, "network") is None:
        _make_network(p)
    for args in plan.volume_args(p):            # does nothing for volumes that exist
        docker.run(args, quiet=True)
    _unfinished(p).touch()
    # Docker starts containers by itself when the machine starts, without _check_dir().
    around = _around(p)
    if around:
        ui.note(f"{p.name} is inside the folder of the project {around}. So it does not start by itself when this machine starts, only with hm.")
    docker.run(plan.create_args(p, host, restart=not around), quiet=True)


def get_image(image):
    if docker.try_run(["image", "inspect", image])[0] == 0:
        return
    with ui.busy(f"Downloading the base image {image}"):
        code, text = docker.try_run(["pull", "-q", image])
    if code != 0:
        raise HmError(f"The base image {image} could not be downloaded. Check its name and your connection. Docker said: {docker.reason(text)}")


def _make_network(p):
    with _lock_file(".network", "the network"):   # two projects at the same time must not take one name; no project starts with a dot
        there = docker.run(["network", "ls", "-q"], quiet=True).split()
        taken = docker.run(["network", "inspect", "-f", f'{{{{index .Options "{plan.BRIDGE}"}}}}', *there], quiet=True).split() if there else []
        docker.run(plan.network_args(p, plan.free_bridge(taken)), quiet=True)


def _around(p):
    """The name of a project whose folder holds this one's. hm makes none like that, but 0.2 did."""
    if p.isolated:
        return ""
    folders = {q.name: q.dir for q in config.all_projects() if not q.isolated}
    if p.extra.get("from"):
        folders |= old.folders()
    return next((name for name, folder in folders.items() if folder != p.dir and config.inside(p.dir, folder)), "")


def check_profile(p, host):
    if p.docker and host.apparmor and not os.path.exists(APPARMOR_PROFILE):
        raise HmError("Docker inside a project needs the AppArmor profile from hm's .deb package. "
                      "Install hm from the package, or make the project with --no-docker.")


def this_host(info):
    where = config.paths()
    options = info.get("SecurityOptions") or []
    return plan.Host(version=versions.own(), accounts_dir=str(where.data_dir / "accounts"),
                     apparmor=any(o.startswith("name=apparmor") for o in options),
                     seccomp_path=str(versions.guest(versions.own()) / "seccomp.json"))


# Prints something while setup.sh runs in a new container
SETTING_UP = r"""for p in /proc/[0-9]*; do case "$(tr '\0' ' ' 2>/dev/null < "$p/cmdline")" in "bash "*"/setup.sh "*) echo yes; exit ;; esac; done"""
MOST = 15 * 60   # seconds to wait for it


def _wait_for_the_first_setup(p):
    """When hm is cut off, what it started in the project goes on. Two setups at once cannot install packages."""
    def runs():
        return docker.run(plan.exec_args(p, ["bash", "-s"], tty=False, cwd="/", user="0"), input=SETTING_UP, check=False, quiet=True).strip()
    if runs():
        until = time.monotonic() + MOST
        with ui.busy("The setup that was cut off is still running. Waiting for it"):
            while runs() and time.monotonic() < until:
                time.sleep(2)


def _set_up(p):
    _wait_for_the_first_setup(p)
    env = {**plan.guest_env(p), "HM_PACKAGES": " ".join(dict.fromkeys([*p.packages, *_saved_packages(p)]))}
    args = plan.exec_args(p, ["/opt/hm/setup.sh"], tty=False, cwd="/", user="0", env=env, interactive=False)
    with ui.busy(f"Setting up {p.name}. This takes a few minutes the first time"), ui.lines() as said:
        code = docker.call(args, stdin=docker.DEVNULL, stdout=said, stderr=said)
    if code != 0:
        raise HmError(f"{p.name} is not ready: its setup failed, see above. To try again, run: hm enter {p.name}")
    _unpack_moved(p)
    _unfinished(p).unlink(missing_ok=True)


def _saved_packages(p):
    """What boot.sh noted in the home volume, for a container that is made again."""
    if not plan.has_sudo(p):
        return []   # nobody could install any there, and the agent can write to that list
    code, out = docker.try_run(plan.exec_args(p, ["cat", "/home/dev/.hm/packages"], tty=False, cwd="/", user="0", interactive=False))
    found = []
    for word in out.split() if code == 0 else []:
        try:
            found.append(config.check_package(word))
        except HmError:
            pass
    return found


def _unpack_moved(p):
    """Git logins and settings from hm 0.2, which move.py packed for this new container. When it was cut off, it runs again."""
    tar = config.paths().data_dir / "moving" / f"{p.name}.tar"
    if p.isolated or not tar.exists():
        return
    with open(tar, "rb") as f, ui.lines() as said:
        code = docker.call(plan.exec_args(p, ["sh", "-c", "mkdir -p /home/dev/.config && tar -xf - -C /home/dev/.config"], tty=False, cwd="/"),
                           stdin=f, stdout=said, stderr=said)
    if code != 0:
        raise HmError(f"Could not unpack the old Git logins from {tar}. To try again, run: hm enter {p.name}")
    tar.unlink()
    # 0.2 did not do this for SSH addresses. It asks the servers, which may be down, and then it stays undone.
    docker.try_run(plan.exec_args(p, ["timeout", "30", "/opt/hm/git-login", "sync"], tty=False, cwd="/home/dev", interactive=False))


# --- stopping and removing. The caller asks first, with ui.confirm().

def _labelled(p, kind):
    name = "{{.Names}}" if kind == "container" else "{{.Name}}"
    listing = ["ps", "-a"] if kind == "container" else [kind, "ls"]
    return docker.run([*listing, "--filter", f"label=hm.project={p.name}", "--format", name], quiet=True).split()


def stop(p):
    with lock(p):
        names = _labelled(p, "container")   # the ports too: they would accept connections that lead nowhere
        if names:
            with ui.busy(f"Stopping {p.name}"):
                docker.run(["stop", "-t", STOP_SECONDS, *names], quiet=True)


def remove(p):
    """Removes everything hm made for the project. Never a folder of yours."""
    with lock(p):
        existing = {kind: _labelled(p, kind) for kind in ("container", "network", "volume")}
        with ui.busy(f"Removing {p.name}"):
            for args in plan.rm_plan(p, existing):
                docker.run(args, quiet=True)
        config.delete(p.name)
        _unfinished(p).unlink(missing_ok=True)
        (config.paths().data_dir / "moving" / f"{p.name}.tar").unlink(missing_ok=True)


def sessions(p):
    """What is running in the project, such as ["bash", "claude@work"]. An agent can give a process any name,
    also one that hides hm's question on your terminal. So only plain names are used."""
    if not _running(docker.inspect(p.container)):
        return []
    try:
        out = docker.run(plan.exec_args(p, ["bash", "-s"], tty=False, cwd="/"), input=SESSIONS, quiet=True)
    except HmError:   # it runs, so better too much than "nothing"
        return ["something"]
    found = []
    for name in filter(None, out.split("\n")):
        if not re.fullmatch(r"[A-Za-z0-9._@+-]{1,80}", name):
            tool = name.partition("@")[0]
            name = tool if tool in config.TOOLS else "something"
        found.append(name)
    return list(dict.fromkeys(found))


# --- changes without a restart

def _reload(p):
    """Inside the lock: another hm may have saved something since p was read."""
    vars(p).update(vars(config.load(p.name)))


@contextmanager
def _saved(p, **new):
    """Saves this first, and then does what is inside. So a disk that is full, or a file of root, stops it before anything has
    changed. If Docker refuses, the settings from before come back."""
    before = {key: getattr(p, key) for key in new}
    try:
        vars(p).update(new)
        config.save(p)
        yield
    except BaseException:
        vars(p).update(before)
        with suppress(HmError):
            config.save(p)
        raise


def services(p):
    """The names of what runs in the project's own Docker, such as its databases."""
    if not p.docker or not _running(docker.inspect(p.container)):
        return []
    _, text = docker.try_run(plan.exec_args(p, ["timeout", "5", "docker", "ps", "--format", "service {{.Names}}"], tty=False, cwd="/", interactive=False))
    return sorted(re.findall(r"(?m)^service ([A-Za-z0-9][A-Za-z0-9_.-]{0,100})$", text))


def set_memory(p, value):
    value = config.check_memory(value)
    with lock(p):
        _reload(p)
        with _saved(p, memory=value):
            if docker.inspect(p.container):
                docker.run(["update", *plan.memory_args(p, *_machine_memory()), p.container], quiet=True)


def memory_in_use(p):
    """Bytes that the project uses now, without what the kernel can simply drop. None if Docker does not say."""
    if not _running(docker.inspect(p.container)):
        return 0
    code, out = docker.try_run(["stats", "--no-stream", "--format", "{{.MemUsage}}", p.container])
    m = re.match(r"([0-9.]+)([KMGT]?)i?B\b", out.strip()) if code == 0 else None
    return int(float(m[1]) * 1024 ** " KMGT".index(m[2] or " ")) if m else None


def check_free(port):
    """Now, because Docker would only complain when everything else is made."""
    address, outside, inside = config.port_parts(port)
    for p in config.all_projects():
        for other in p.ports:
            its, number, _ = config.port_parts(other)
            if number == outside and (its == address or "0.0.0.0" in (its, address)):
                raise HmError(f"Port {outside} of this machine belongs to the project {p.name}. Use another one, such as {_other(outside)}:{inside}")
    for name, its, number in old.ports():   # also when it does not run now
        if number == outside and (its == address or "0.0.0.0" in (its, address)):
            raise HmError(f"Port {outside} of this machine belongs to {name}, a project of your old setup (hm 0.2). "
                          f"Use another one, such as {_other(outside)}:{inside}")
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)   # a closed connection does not count
        try:
            s.bind((address, outside))
        except OSError as e:
            if e.errno == errno.EADDRINUSE:
                raise HmError(f"Port {outside} of this machine is in use. Use another one, such as {_other(outside)}:{inside}") from None
            if e.errno == errno.EADDRNOTAVAIL:
                raise HmError(f"This machine does not have the address {address}.") from None
            # Below 1024 only root may try. Docker can still open it.


def _other(port):
    return port + 1 if port < 65535 else port - 1


def _machine_memory():
    """(memory, swap) in bytes."""
    with open("/proc/meminfo") as f:
        size = {line.split(":")[0]: int(line.split()[1]) * 1024 for line in f}
    return size["MemTotal"], size.get("SwapTotal", 0)


def add_port(p, port):
    port = config.check_port(port)
    inside = config.port_parts(port)[2]
    with lock(p):
        _reload(p)
        old = next((o for o in p.ports if config.port_parts(o)[2] == inside), None)
        if old is not None:
            raise HmError(f"Cannot open {port}: port {inside} of {p.name} is already open as {old}. "
                          f"Close it first: hm set {p.name} port-={inside}")
        with _saved(p, ports=[*p.ports, port]):
            if _running(docker.inspect(p.container)):   # otherwise it opens when the project starts
                _open_port(p, port)


def _open_port(p, port):
    name = plan.relay_name(p, port)
    found = docker.inspect(name)
    if _running(found):
        return
    try:
        docker.run(["start", name] if found else plan.relay_args(p, port, (config.paths().guest_dir / "relay.js").read_text()), quiet=True)
    except HmError as e:
        if not found:
            docker.run(["rm", "-f", name], check=False, quiet=True)   # Docker leaves it behind
        outside, inside = config.port_parts(port)[1:]
        if re.search("already allocated|already in use", str(e)):
            raise HmError(f"Port {outside} of this machine is in use. Use another one, such as {_other(outside)}:{inside}") from None
        raise HmError(f"Port {port} could not be opened. {e}") from None


def remove_port(p, port):
    """port as it was added, or only the port in the project."""
    inside = config.port_parts(port)[2]
    with lock(p):
        _reload(p)
        old = [o for o in p.ports if config.port_parts(o)[2] == inside]
        if not old or (":" in str(port) and str(port) != str(old[0])):
            raise HmError(f"Port {port} of {p.name} is not open. See: hm set {p.name}")
        with _saved(p, ports=[o for o in p.ports if o != old[0]]):
            if docker.inspect(plan.relay_name(p, port)):
                docker.run(["rm", "-f", plan.relay_name(p, port)], quiet=True)
