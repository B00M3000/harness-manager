"""Makes, starts, stops and removes a project's container."""
import errno
import fcntl
import os
import re
import socket
import time
from contextlib import contextmanager, suppress
from dataclasses import replace

from . import config, docker, plan, ui
from .errors import HmError

APPARMOR_PROFILE = "/etc/apparmor.d/harness-manager"
STOP_SECONDS = "30"   # time for the Docker inside to stop its own containers

# Prints one line for each harness (claude@work) and for each shell or command that hm started.
# Sent on stdin, so it also works in containers made by an older hm.
SESSIONS = r"""
cd /proc || exit 1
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
  elif [ "$(sed -n 's/^PPid:[[:space:]]*//p' "$p/status" 2>/dev/null)" = 0 ]; then
    echo "${args[0]##*/}"
  fi
done | sort -u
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
        return config.load(name)
    try:
        p = config.find_here(os.getcwd())
    except FileNotFoundError:   # the folder was deleted
        p = None
    if p is None:
        raise HmError("This folder is not in a project. Name a project, see hm ls, or make one with: hm init")
    return p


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
    folder = config.private_dir(config.paths().data_dir / "locks")
    with open(folder / f"{p.name}.lock", "a") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            with ui.busy(f"Waiting for another hm that is working on {p.name}"):
                fcntl.flock(f, fcntl.LOCK_EX)
        yield


def _unfinished(p):
    """This file exists while a container is not set up yet, also after a crash."""
    return config.paths().data_dir / "locks" / f"{p.name}.unfinished"


def _running(found):
    return bool(found and found["State"]["Running"])


# --- making and starting

def create(p):
    """Makes the container and sets it up. Run again after a failure, it goes on where it stopped."""
    with lock(p):
        _ensure(p)


def ensure_running(p):
    if _running(docker.inspect(p.container)) and not _unfinished(p).exists():
        return
    with lock(p):
        _ensure(p)


def _ensure(p):
    found = docker.inspect(p.container)
    if found and (found["Config"].get("Labels") or {}).get("hm.project") != p.name:
        raise HmError(f"hm cannot start {p.name}: Docker has something else under the name that it needs, which this hm did not make. "
                      f"See it with docker ps -a, rename or remove it, then run: hm enter {p.name}")
    if not _running(found):
        _check_dir(p)
    if found is None:
        if docker.inspect(f"hm-{p.name}-home", "volume") and not _unfinished(p).exists():
            ui.note(f"Something removed {p.name} from Docker, so hm makes it again. Your code, home folder and logins are kept, "
                    "and the packages you had installed are installed again. Other changes to its system are lost.")
        _make(p)
    if not _running(found):
        try:
            with ui.busy(f"Starting {p.name}"):
                docker.run(["start", p.container], quiet=True)
        except HmError as e:
            raise HmError(f"{p.name} does not start. {e}\nIf that cannot be solved, run: docker rm {p.container}, and then: hm enter {p.name}\n"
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


def _check_dir(p):
    if p.isolated:
        return
    if not os.path.isdir(p.dir):
        raise HmError(f"The project folder {p.dir} does not exist. If you moved it, put it back. "
                      f"Or run: hm rm {p.name}, then make the project again with hm init in the new folder.")
    # An agent in a project around this one could put a link here, to a folder it must not see.
    if os.path.realpath(p.dir) != p.dir:
        raise HmError(f"{p.dir} is a link to {os.path.realpath(p.dir)} now, so hm does not open it. "
                      "If you did not do that, an agent may have: put the folder back. If you moved it yourself, "
                      f"run: hm rm {p.name}, then make the project again with hm init in the new folder.")


def _make(p):
    info = docker.info()
    if not docker.remapped(info):
        raise HmError("Docker does not separate root in a project from root on this machine yet, "
                      "so hm does not start projects. Run: hm setup")
    from . import tools
    tools.ensure_tools()
    host = this_host(info)
    if p.docker and host.apparmor and not os.path.exists(APPARMOR_PROFILE):
        raise HmError("Docker inside a project needs the AppArmor profile from hm's .deb package. "
                      "Install hm from the package, or make the project with --no-docker.")
    if not p.isolated:
        config.private_dir(host.accounts_dir)   # Docker would make it as root
    if os.getuid() and os.stat(host.guest_dir).st_uid == os.getuid():
        ui.warn(f"WARNING: this hm does not run from its .deb package. Its scripts in {host.guest_dir} belong to you, so root in any "
                "project, also in an isolated one, can change them, and they run in every project. Only use this to develop hm.")
    get_image(p.image)
    ui.step(f"Making {p.name} from {p.image}")
    if docker.inspect(p.network, "network") is None:
        docker.run(plan.network_args(p), quiet=True)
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


def _around(p):
    """The name of a project whose folder holds this one's. hm makes none like that, but 0.2 did."""
    return "" if p.isolated else next((q.name for q in config.all_projects() if not q.isolated and q.dir != p.dir and config.inside(p.dir, q.dir)), "")


def this_host(info):
    where = config.paths()
    options = info.get("SecurityOptions") or []
    return plan.Host(guest_dir=str(where.guest_dir), accounts_dir=str(where.data_dir / "accounts"),
                     apparmor=any(o.startswith("name=apparmor") for o in options),
                     seccomp_path=str(where.guest_dir / "seccomp.json"))


def _set_up(p):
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
    """Git logins and settings from 0.2.1, which hm update packed."""
    tar = config.paths().data_dir / "moving" / f"{p.name}.tar"
    if p.isolated or not tar.exists():
        return
    # There are newer ones when you moved to 0.3 before and went back to 0.2 in between. Keep a copy of
    # those. A new project has nothing but an empty file from setup.sh. Every move has its own copy, named
    # after the time of its tar, so when this runs again after a crash the copy stays the first one.
    keep = ".config-before-update-" + time.strftime("%Y%m%d-%H%M%S", time.localtime(tar.stat().st_mtime))
    unpack = (f'cd /home/dev && mkdir -p .config && if [ -n "$(find .config -type f -size +0 -print -quit)" ] && [ ! -e {keep} ]; then '
              f'rm -rf {keep}.part && cp -a .config {keep}.part && mv {keep}.part {keep} && '
              f'echo "The Git logins and settings that {p.name} had until now are kept in it, in ~/{keep}"; fi && tar -xf - -C .config')
    with open(tar, "rb") as f, ui.lines() as said:
        code = docker.call(plan.exec_args(p, ["sh", "-c", unpack], tty=False, cwd="/"), stdin=f, stdout=said, stderr=said)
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
    out = docker.run(plan.exec_args(p, ["bash", "-s"], tty=False, cwd="/"), input=SESSIONS, check=False, quiet=True)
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


def set_memory(p, value):
    value = config.check_memory(value)
    with lock(p):
        _reload(p)
        new = replace(p, memory=value)
        if docker.inspect(p.container):
            args = plan.memory_args(new, *_machine_memory())
            docker.run(["update", *args, p.container], quiet=True)
        config.save(new)
        p.memory = value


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
        if _running(docker.inspect(p.container)):   # otherwise it opens when the project starts
            _open_port(p, port)
        p.ports.append(port)
        config.save(p)


def _open_port(p, port):
    name = plan.relay_name(p, port)
    found = docker.inspect(name)
    if _running(found):
        return
    try:
        docker.run(["start", name] if found else plan.relay_args(p, port), quiet=True)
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
        if docker.inspect(plan.relay_name(p, port)):
            docker.run(["rm", "-f", plan.relay_name(p, port)], quiet=True)
        p.ports.remove(old[0])
        config.save(p)
