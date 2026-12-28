"""Makes, starts, stops and removes a project's container."""
import fcntl
import os
import re
import sys
import time
from contextlib import contextmanager
from dataclasses import replace

from . import config, disk, docker, old, plan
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


def clean(text):
    """Text from a project or the network can hold codes that control a terminal. Only what can be printed stays."""
    return "".join(c for c in text.expandtabs(4) if c == "\n" or c.isprintable())


def say(text):
    """hm's own messages go to stderr: stdout belongs to the command that runs, or to an editor."""
    print(clean(text), file=sys.stderr, flush=True)


def confirm(lines, yes):
    """Shows what will happen and asks, default No. Raises unless the answer is yes."""
    for line in lines:
        say(line)
    if yes:
        return True
    if not sys.stdin.isatty():
        raise HmError("There is no terminal to ask on, so nothing was changed. Add --yes to go on.")
    print("Continue? [y/N]: ", end="", file=sys.stderr, flush=True)
    if sys.stdin.readline().strip().lower() not in ("y", "yes"):
        raise HmError("Nothing was changed.")
    return True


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
            say(f"Waiting for another hm that is working on {what}")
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


def ensure_running(p):
    if _running(docker.inspect(p.container)) and not _unfinished(p).exists():
        return
    with lock(p):
        _ensure(p)


def _ensure(p):
    found = docker.inspect(p.container)
    if found and (found["Config"].get("Labels") or {}).get("hm.project") != p.name:
        raise HmError(f"There is already a container called {p.container} that this hm did not make. "
                      f"Rename or remove it, then run: hm start {p.name}")
    if not _running(found):
        _check_dir(p)
        _check_old_side(p)
    if found is None:
        if docker.inspect(f"hm-{p.name}-home", "volume") and not _unfinished(p).exists():
            say(f"The container of {p.name} is gone, so hm makes it again. Your code, home folder and logins are kept, "
                "and the packages you had installed are installed again. Other changes to its system are lost.")
        _make(p)
    if not _running(found):
        try:
            docker.run(["start", p.container], quiet=True)
        except HmError as e:
            raise HmError(f"{e}\nIf that cannot be solved, run: docker -H unix://{docker.SOCKET} rm {p.container}, then hm start {p.name}. "
                          "That makes the container again and keeps the code, home folder, logins and Docker's data.") from None
    if _unfinished(p).exists():
        _set_up(p)
    for port in p.ports:
        try:
            _open_port(p, port)
        except HmError as e:
            say(f"Note: port {port} is not open. {e}")


def _check_dir(p):
    if p.isolated:
        return
    if not os.path.isdir(p.dir):
        raise HmError(f"The project folder {p.dir} does not exist.")
    # An agent in a project around this one could put a link here, to a folder it must not see.
    if os.path.realpath(p.dir) != p.dir:
        raise HmError(f"{p.dir} is a link to {os.path.realpath(p.dir)} now, so hm does not open it. "
                      "If you did not do that, an agent may have: put the folder back. If you moved it yourself, "
                      f"run: hm rm {p.name}, then make the project again with hm init in the new folder.")


def _check_old_side(p):
    """A project that came from hm 0.2 still has its old containers. The agents of both would overwrite each other's work."""
    if p.extra.get("from") and old.running(p.name):
        raise HmError(f"{p.name} runs in your old setup (hm 0.2) right now, and only one of the two may use its folder. Someone started the old one "
                      f"by hand. To stop that one and go on here: hm update {p.name}. To go back to it: hm update --undo {p.name}")


def _make(p):
    info = docker.info()
    if not docker.remapped(info):
        raise HmError("Docker does not separate root in a container from root on this machine yet, "
                      "so hm does not start projects. Run: hm setup")
    disk.check()
    from . import tools
    tools.ensure_tools()
    host = this_host(info)
    check_profile(p, host)
    if not p.isolated:
        config.private_dir(host.accounts_dir)   # Docker would make it as root
    if os.getuid() and os.stat(host.guest_dir).st_uid == os.getuid():
        say(f"WARNING: this hm does not run from its .deb package. Its scripts in {host.guest_dir} belong to you, so root in any "
            "project, also in an isolated one, can change them, and they run in every project. Only use this to develop hm.")
    say(f"Making the container for {p.name} from {p.image}")
    if docker.inspect(p.network, "network") is None:
        _make_network(p)
    for args in plan.volume_args(p):            # does nothing for volumes that exist
        docker.run(args, quiet=True)
    _unfinished(p).touch()
    # Docker starts containers by itself when the machine starts, without _check_dir().
    around = _around(p)
    if around:
        say(f"Note: {p.name} is inside the folder of the project {around}. So it does not start by itself when this machine starts, only with hm.")
    docker.run(plan.create_args(p, host, restart=not around))   # not quiet: shows the download of the image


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
    return plan.Host(guest_dir=str(where.guest_dir), accounts_dir=str(where.data_dir / "accounts"),
                     apparmor=any(o.startswith("name=apparmor") for o in options),
                     seccomp_path=str(where.guest_dir / "seccomp.json"))


def _set_up(p):
    say(f"Setting up {p.name}. This takes a few minutes the first time.")
    env = {**plan.guest_env(p), "HM_PACKAGES": " ".join(dict.fromkeys([*p.packages, *_saved_packages(p)]))}
    args = plan.exec_args(p, ["/opt/hm/setup.sh"], tty=False, cwd="/", user="0", env=env, interactive=False)
    if docker.call(args, stdin=docker.DEVNULL, stdout=sys.stderr) != 0:
        raise HmError(f"{p.name} is not ready: its setup failed, see above. To try again, run: hm start {p.name}")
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
    with open(tar, "rb") as f:
        if docker.call(plan.exec_args(p, ["sh", "-c", unpack], tty=False, cwd="/"), stdin=f, stdout=sys.stderr) != 0:
            raise HmError(f"Could not unpack the old Git logins from {tar}. To try again, run: hm start {p.name}")
    tar.unlink()
    # 0.2 did not do this for SSH addresses. It asks the servers, which may be down, and then it stays undone.
    docker.try_run(plan.exec_args(p, ["timeout", "30", "/opt/hm/git-login", "sync"], tty=False, cwd="/home/dev", interactive=False))


# --- stopping and removing. The caller asks first, with confirm().

def _labelled(p, kind):
    name = "{{.Names}}" if kind == "container" else "{{.Name}}"
    listing = ["ps", "-a"] if kind == "container" else [kind, "ls"]
    return docker.run([*listing, "--filter", f"label=hm.project={p.name}", "--format", name], quiet=True).split()


def stop(p):
    with lock(p):
        names = _labelled(p, "container")   # the ports too: they would accept connections that lead nowhere
        if names:
            docker.run(["stop", "-t", STOP_SECONDS, *names], quiet=True)


def restart(p):
    with lock(p):
        if docker.inspect(p.container):
            _check_dir(p)
            _check_old_side(p)
            docker.run(["restart", "-t", STOP_SECONDS, p.container], quiet=True)
        _ensure(p)


def remove(p):
    """Removes everything hm made for the project. Never a folder of yours."""
    with lock(p):
        existing = {kind: _labelled(p, kind) for kind in ("container", "network", "volume")}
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
    config.check_memory(value)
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
                          f"Close it first: hm port {p.name} rm {inside}")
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
    except HmError:
        if not found:
            docker.run(["rm", "-f", name], check=False, quiet=True)   # Docker leaves it behind
        raise


def remove_port(p, port):
    """port as it was added, or only the port in the project."""
    inside = config.port_parts(port)[2]
    with lock(p):
        _reload(p)
        old = [o for o in p.ports if config.port_parts(o)[2] == inside]
        if not old or (":" in str(port) and str(port) != str(old[0])):
            raise HmError(f"Port {port} of {p.name} is not open. See: hm port {p.name}")
        if docker.inspect(plan.relay_name(p, port)):
            docker.run(["rm", "-f", plan.relay_name(p, port)], quiet=True)
        p.ports.remove(old[0])
        config.save(p)
