"""Builds the arguments for docker. Nothing here runs, asks or changes anything, so every
security rule of a project container can be read, and tested, in this one file."""
from dataclasses import dataclass

from . import config, versions
from .errors import HmError

SCHEMA = 1
BRIDGE = "com.docker.network.bridge.name"   # Docker's name for this option
BASE = "node:24-bookworm"   # for hm's own small containers
BRIDGES = 128               # packaging/hm-fw has rules for hmbr0 to hmbr127, and so many networks fit in hm's range
DETACH = "ctrl-^,ctrl-^"    # Docker's default, ctrl-p ctrl-q, takes a key that harnesses use
# What the terminfo files of a small Debian or Fedora image know. Anything else would break the screen.
TERMS = ("xterm", "xterm-256color", "xterm-color", "screen", "screen-256color", "tmux", "tmux-256color",
         "linux", "rxvt", "vt100", "vt220", "ansi", "dumb")


@dataclass
class Host:
    version: str         # of the hm that makes the project, see versions.py
    accounts_dir: str
    apparmor: bool       # Docker confines containers with AppArmor here
    seccomp_path: str


def _labels(p, role=None):
    args = ["--label", f"hm.project={p.name}"]
    return args + ["--label", f"hm.role={role}"] if role else args


def volumes(p):
    """(volume, folder in the container) for everything that must outlive the container."""
    found = [(f"hm-{p.name}-home", "/home/dev")]
    if p.docker:
        found.append((f"hm-{p.name}-docker", "/var/lib/docker"))
    if p.isolated:
        found.append((f"hm-{p.name}-code", p.code_dir))
        found.append((f"hm-{p.name}-accounts", "/home/dev/.accounts"))
    return found


def has_sudo(p):
    return p.docker or not p.isolated


def network_args(p, bridge):
    return ["network", "create", "-o", f"{BRIDGE}={bridge}", *_labels(p), p.network]


def free_bridge(taken):
    """The first name for a bridge that no network has. The firewall rules of hm's Docker go by these names."""
    for name in (f"hmbr{n}" for n in range(BRIDGES)):
        if name not in taken:
            return name
    raise HmError(f"hm can have {BRIDGES} projects, and there are that many. To remove one, with the databases in it: hm rm PROJECT")


def volume_args(p):
    """One docker command for each volume."""
    return [["volume", "create", *_labels(p), name] for name, _ in volumes(p)]


def create_args(p, host, restart=True):
    """restart: Docker may start it by itself when the machine starts."""
    args = ["create", "--name", p.container, "--hostname", p.name, "--network", p.network,
            "--init", "--restart", "unless-stopped" if restart else "no", "--oom-score-adj", "500", "--shm-size", "1g",
            "--pids-limit", "16384", "--log-opt", "max-size=10m",
            *_labels(p, "project"), "--label", f"hm.schema={SCHEMA}", "--label", f"hm.isolated={int(p.isolated)}",
            "--label", f"{versions.LABEL}={host.version}"]
    # Only safe because Docker remaps users: root in here is an unused ID on the host.
    # project.create refuses to go on without that.
    if p.docker:
        args += ["--cap-add", "ALL", "--security-opt", "systempaths=unconfined",
                 "--security-opt", f"seccomp={host.seccomp_path}"]
        if host.apparmor:
            args += ["--security-opt", "apparmor=harness-manager"]
        args += ["--device", "/dev/net/tun", "--device", "/dev/fuse"]
    elif p.isolated:
        args += ["--security-opt", "no-new-privileges"]
    if p.memory != "none":
        args += memory_args(p, 0, 0)
    # The scripts of all versions. project.py makes the link /opt/hm to the one that this project has.
    for here, inside in versions.mounts(host.version):
        args += ["-v", f"{here}:{inside}:ro"]
    args += ["-v", "hm-tools:/opt/hm-tools:ro"]
    for name, folder in volumes(p):
        args += ["-v", f"{name}:{folder}"]
    if not p.isolated:
        # Same path inside and outside, so the paths an editor sends match.
        args += ["-v", f"{p.dir}:{p.dir}", "-v", f"{host.accounts_dir}:/home/dev/.accounts"]
    args += ["-e", "LANG=C.UTF-8", *_env(guest_env(p)), "-w", p.code_dir, "--user", "0:0"]
    # As the entrypoint, because an image's own one could change or refuse the command.
    return args + ["--entrypoint", f"{versions.LINK}/boot.sh", p.image]


def guest_env(p):
    """What boot.sh and setup.sh need to know."""
    return {"HM_DOCKER": str(int(p.docker)), "HM_SUDO": str(int(has_sudo(p))), "HM_DEV_UID": str(p.dev_uid)}


def _env(env):
    return [a for key, value in env.items() for a in ("-e", f"{key}={value}")]


def terminal_env(environ):
    """The part of your environment that a program in the project needs to draw correctly."""
    return {k: environ[k] for k in ("TERM", "COLORTERM") if environ.get(k)}


def exec_args(p, cmd, *, tty, cwd, user="dev", env=None, interactive=True):
    """tty=False for ACP and pipes: a terminal would change the bytes."""
    env = dict(env or {})
    args = ["exec"]
    if interactive:
        args.append("-i")
    if tty:
        args += ["-t", "--detach-keys", DETACH]
        if env.get("TERM") not in TERMS:
            env["TERM"] = "xterm-256color"
    return args + ["-u", user, "-w", cwd, *_env(env), p.container, *cmd]


def relay_name(p, port):
    return f"hm-{p.name}-port-{config.port_parts(port)[2]}"


def relay_args(p, port, script):
    """A tiny container that opens one port, so a running project never has to be made again. script: what is in guest/relay.js.
    It is an argument and not a mount, so that no version of hm has to stay for it."""
    address, outside, inside = config.port_parts(port)
    return ["run", "-d", "--name", relay_name(p, port), "--network", p.network, "--init", "--restart", "unless-stopped",
            *_labels(p, "port"), "--log-opt", "max-size=10m",
            "--cap-drop", "ALL", "--cap-add", "NET_BIND_SERVICE", "--security-opt", "no-new-privileges",
            "-p", f"{address}:{outside}:{inside}", "--entrypoint", "node", BASE, "-e", script, p.container, str(inside)]


def memory_args(p, mem_total, swap_total):
    """Docker cannot remove a cap from a running container, so "none" is all the machine has."""
    cap = config.memory_bytes(p.memory)
    memory, both = (mem_total, mem_total + swap_total) if cap is None else (cap, cap)
    return ["--memory", str(memory), "--memory-swap", str(both)]


def rm_plan(p, existing):
    """The docker commands that remove a project. existing is what carries its label:
    {"container": [names], "network": [names], "volume": [names]}.
    Only names that hm gives are removed. Folders on the host are never in here."""
    own = [name for name, _ in volumes(p)]
    containers = [n for n in existing.get("container", []) if n == p.container or n.startswith(f"{p.container}-port-")]
    steps = [["rm", "-f", *containers]] if containers else []
    steps += [["network", "rm", n] for n in existing.get("network", []) if n == p.network]
    steps += [["volume", "rm", n] for n in existing.get("volume", []) if n in own]
    return steps
