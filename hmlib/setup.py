"""hm setup: hm's own Docker service, and your access to it.

The service runs next to the Docker that this machine has, where the projects of hm 0.2 are. That one,
its settings and its containers are only read here, never changed. FIRST RULE for every change to this
file: nothing here may stop, restart, change or hide something that hm-docker does not own."""
import contextlib
import grp
import ipaddress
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

from . import config, disk, docker, firewall, old, project, ui, versions
from .errors import HmError

USER = "hm-remap"
BASE = 1000000
COUNT = 65536          # IDs in a container
SUBUID, SUBGID = "/etc/subuid", "/etc/subgid"
NET, CONFIG = "/etc/hm/net", "/etc/hm/docker.json"
THEIRS = "/etc/docker/daemon.json"   # the machine's Docker. Only read
DOCKERD = "/usr/bin/dockerd"         # hm-docker.service starts it from there
SERVICE = "hm-docker"
UNIT = f"/usr/lib/systemd/system/{SERVICE}.service"
ENABLED = f"/etc/systemd/system/multi-user.target.wants/{SERVICE}.service"
FIREWALL = "/usr/share/harness-manager/hm-fw"
WATCH = "hm-fw"        # the service that puts the rules back. hm-docker.service starts it, and "hm-fw down" stops it
KEEP = "/usr/share/harness-manager/hm-keep"
ENFORCING = "/sys/fs/selinux/enforce"
OS_RELEASE = "/etc/os-release"
FIREWALLD = "/etc/firewalld"         # only read here. hm-fw adds one file to it, on Fedora
OLDEST = 28            # older versions of Docker were never tested with a second one beside them
COPIED = ("dns", "dns-opts", "dns-search", "registry-mirrors", "insecure-registries", "proxies")
WAIT = 60              # seconds that the service gets to answer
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


def docker_json(net, theirs):
    """The settings of hm's Docker. theirs: those of the machine's Docker, for the few that a download needs."""
    return json.dumps({
        "hosts": [f"unix://{docker.SOCKET}"], "group": "docker",
        "data-root": disk.DATA, "exec-root": "/run/hm-docker", "pidfile": "/run/hm-docker.pid",
        "containerd-namespace": "hm", "containerd-plugins-namespace": "hm-plugins",
        # With "none", or without live-restore, a Docker deletes docker0 when it starts. That one belongs
        # to the machine's Docker. So both of these are safety rules.
        "bridge": "hmbr255", "live-restore": True,
        # Its own firewall rules would remove those of the machine's Docker. hm-fw writes them instead.
        "iptables": False, "ip6tables": False,
        "default-address-pools": [{"base": f"{net}.0.0/17", "size": 24}],
        "userns-remap": USER, "features": {"containerd-snapshotter": False},   # the snapshotter cannot remap users
        **{key: theirs[key] for key in COPIED if theirs.get(key)},
    }, indent=2) + "\n"


def networks(text):
    """The networks in what `ip` prints, without hm's own. A default route is none, also not in the form
    0.0.0.0/1 and 128.0.0.0/1 that VPNs use."""
    found = []
    for line in text.splitlines():
        m = re.search(r"\b\d+\.\d+\.\d+\.\d+(/\d+)?", line)
        if m and " hmbr" not in line and not line.startswith("default"):
            found.append(ipaddress.ip_network(m[0], strict=False))
    return [n for n in found if n.prefixlen >= 8]


def free_net(taken):
    """"10.213", or the next one whose addresses nobody here uses."""
    for n in range(213, 255):
        if not any(ipaddress.ip_network(f"10.{n}.0.0/16").overlaps(other) for other in taken):
            return f"10.{n}"
    raise HmError("hm needs a free network range for its projects, one of 10.213.0.0/16 to 10.254.0.0/16. This machine uses all of them, "
                  "maybe through a VPN. Nothing was changed.")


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


def _put(path, text, check=()):
    """Replaces a system file in one step, so a crash never leaves half of /etc/subuid. It stays as
    private as it was. The address of a proxy can hold a password, so only root reads that."""
    path = os.path.realpath(path)
    mode = "600" if '"proxies"' in text else f"{os.stat(path).st_mode & 0o777:o}" if os.path.exists(path) else "644"
    new = path + ".hm-new"
    _sh("sudo", "mkdir", "-p", os.path.dirname(path))
    _sh("sudo", "sh", "-c", 'umask 077; cat > "$1"', "sh", new, input=text)
    _sh("sudo", "chmod", mode, new)
    if check and _sh(*check, new, check=False)[1] != 0:
        _sh("sudo", "rm", "-f", new)
        raise HmError(f"Docker does not accept the settings for {path}, see above. The file was not changed.")
    _sh("sudo", "mv", "-f", new, path)


def _systemd():
    return os.path.isdir("/run/systemd/system")


def _systemctl(*args):
    """(what it printed, exit code). Only ever about hm's own service."""
    return _sh("sudo", "systemctl", *args, check=False)


def _is_active(service):
    return _sh("systemctl", "is-active", service, check=False)[1] == 0


def _answers():
    """docker info when hm's Docker runs and answers, otherwise None."""
    try:
        return docker.info()
    except HmError:
        return None


def _start(verb):
    """True when hm's Docker answers, and works the way hm needs it."""
    _systemctl("daemon-reload")
    _systemctl("reset-failed", SERVICE)
    _systemctl("enable", SERVICE)
    _sh("sudo", "timeout", str(WAIT), "systemctl", verb, SERVICE, check=False)   # it has no limit of its own
    with ui.busy("Waiting for hm's Docker service"):
        for _ in range(WAIT):
            info = _answers()
            if info:
                _systemctl("start", WATCH)   # hm-docker.service asks for it too, but that may take a moment longer
                return docker.remapped(info) and bool(info.get("LiveRestoreEnabled"))
            time.sleep(1)
    return False


@contextlib.contextmanager
def hangups():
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


@contextlib.contextmanager
def finishing(what):
    """Around steps that only make sense as a whole. Ctrl-C, also a second one, and a lost connection stop neither hm
    nor the commands it runs then. They only say what hm is doing. For the main thread, inside of hangups()."""
    def wait(number, frame):
        with contextlib.suppress(OSError):
            os.write(2, f"\n{what}\n".encode())   # print could be in the middle of something
    signals = (signal.SIGINT, signal.SIGHUP, signal.SIGTERM)
    before, apart, calm = {s: signal.signal(s, wait) for s in signals}, docker.apart, ui.calm
    docker.apart = ui.calm = True
    try:
        yield
    finally:
        docker.apart, ui.calm = apart, calm
        for s, handler in before.items():
            signal.signal(s, handler)


def still_running():
    """True when something in hm's Docker goes on although that does not answer. containerd has one process for every
    container, and its arguments name hm's namespace."""
    for file in Path("/proc").glob("[0-9]*/cmdline"):
        with contextlib.suppress(OSError):
            words = file.read_bytes().split(b"\0")
            if words[0].endswith(b"containerd-shim-runc-v2") and (b"-namespace", b"hm") in zip(words, words[1:]):
                return True
    return False


# --- hm setup

def parser():
    ap = ui.Parser(prog="hm setup", usage="hm setup [--check | --undo] [--yes]", description="Prepares this machine: installs Docker if it is missing, lets you use it, and "
                   "adds a second Docker service that is only for hm's projects. The Docker that this machine has, and everything in it, stays as it is. "
                   "It shows every change and asks first. It is safe to run again.")
    ap.add_argument("-y", "--yes", action="store_true", help="do not ask")
    what = ap.add_mutually_exclusive_group()
    what.add_argument("--check", action="store_true", help="look for problems on this machine and in the projects; changes nothing")
    what.add_argument("--undo", action="store_true", help="stop the projects and turn hm's Docker service off. Their data stays")
    return ap


def setup(argv):
    args = parser().parse_args(argv)
    if os.geteuid() == 0:
        raise HmError("Run hm setup as your normal user, not with sudo. It asks for your password when it needs it.")
    if args.check:
        docker.join_group(_again(argv))
        from .check import check
        return check()
    if args.undo:
        docker.join_group(_again(argv))
        return undo(args.yes)
    problem = _untested()   # before Docker is installed for nothing
    if problem:
        raise HmError(f"{problem} Nothing was changed.")
    _docker_itself(args.yes)
    # This terminal does not have a new group yet, so hm starts again with it.
    docker.join_group(_again(argv))
    _can_run_here()
    _put_files_back(args.yes)
    lines = plan()
    if lines:
        ui.confirm(lines, args.yes)
        change()
    _put_rules_back(args.yes)
    if lines:
        for line in _your_rules():
            ui.note(line)
    waiting = old.names()
    if waiting:
        ui.done(f"Your projects of hm 0.2 go on as before: {', '.join(waiting)}.\n"
                "hm is ready. To try the new setup, use a second clone, other ports and a memory cap:\n"
                f"  {old.try_command(waiting[0])} --ports 8080:3000 --memory 8g\n"
                "Files that Git ignores, such as .env, are not in a clone. More about this: hm help migrate, step 2")
    else:
        ui.done("hm is ready. Next: hm init")


def _again(argv):
    return [sys.executable, "-I", str(Path(__file__).resolve().parent.parent / "hm"), "setup", *argv]


def _docker_itself(yes):
    """Docker's programs, and the group that may use hm's socket. A Docker that is here is left alone,
    also when it does not run."""
    user = pwd.getpwuid(os.getuid()).pw_name
    install = not os.path.exists(DOCKERD)
    if install and shutil.which("docker"):
        raise HmError(f"There is a docker command here, but not {DOCKERD}. hm needs Docker from a system package: docker-ce, docker.io or moby-engine. "
                      "One from snap, a rootless one or Podman's does not work. Nothing was changed.")
    join = user not in _members("docker")
    if not (install or join):
        return
    lines = ["hm setup does this first, with sudo:"]
    if install:
        lines.append("  Install Docker, with the script from https://get.docker.com")
        if _fedora() and _systemd() and _is_active("firewalld"):
            lines.append("  Docker then reloads firewalld once, for a zone of its own. That drops firewall rules that you have not saved with --permanent.")
    if join:
        lines.append(f"  Add {user} to the docker group. Its members can do anything on this machine, like root.")
    ui.confirm(lines, yes)
    if install:
        with tempfile.TemporaryDirectory() as folder:
            script = os.path.join(folder, "get-docker.sh")
            _sh("curl", "-fsSL", "https://get.docker.com", "-o", script)
            if runner(["sudo", "sh", script]).returncode != 0:
                raise HmError("Docker could not be installed, see above. Run hm setup again when that is fixed.")
    if join and user not in _members("docker"):   # the script may have done it
        _sh("sudo", "groupadd", "-f", "docker")
        _sh("sudo", "usermod", "-aG", "docker", user)


def _can_run_here():
    """Raises when hm's service cannot work here, or when that was never tested. Before anything is changed."""
    if not _systemd():
        raise HmError("This machine does not run systemd, and hm needs that for its Docker service. Nothing was changed.")
    if not os.path.exists(UNIT):
        raise HmError("hm's Docker service comes with the package, and this hm does not run from it. Install the package first, see the README.")
    problem = _host_problem()
    if problem:
        raise HmError(f"{problem} Nothing was changed.")
    version = _installed_docker()
    m = re.match(r"\d+", version)
    if not m or int(m[0]) < OLDEST:
        raise HmError(f"hm needs Docker {OLDEST} or newer, and this machine has {version or 'one that does not say its version'}. Update it when nothing "
                      "important runs in it: that restarts your containers. Nothing was changed.")


def _fedora():
    return "ID=fedora" in _read(OS_RELEASE).splitlines()


def _untested():
    """firewalld and SELinux belong to Fedora. Elsewhere nobody has tried them with hm's own Docker."""
    firewalld = _systemd() and _is_active("firewalld")
    if _fedora():
        return _firewalld_empties() if firewalld else ""
    if firewalld:
        return "firewalld is active here. It would block hm's new projects, and hm was tested with it only on Fedora."
    if _read(ENFORCING).strip() == "1":
        return "SELinux is on here, and hm's new projects were tested with it only on Fedora. Leave it on."
    return ""


def _firewalld_empties():
    """In these two cases a reload of firewalld removes all rules of iptables, not only its own. Docker writes its rules
    again then. hm's would stay away, and they are what keeps projects apart."""
    if re.search(r"(?mi)^\s*FirewallBackend\s*=\s*iptables\s*$", _read(f"{FIREWALLD}/firewalld.conf")):
        return f"firewalld uses iptables here (FirewallBackend in {FIREWALLD}/firewalld.conf). Then every reload of it removes hm's firewall rules."
    ask = 'set -e; for when in "" --permanent; do for what in chains rules passthroughs; do firewall-cmd $when --direct --get-all-$what; done; done'
    direct, code = _sh("sudo", "sh", "-c", ask, check=False)
    if code != 0:
        return "firewalld does not answer, so hm cannot see whether it has direct rules, which would remove hm's. To see what is wrong: sudo firewall-cmd --state"
    if direct.strip():
        return "firewalld has direct rules here (firewall-cmd --direct). With them, every reload of it removes hm's firewall rules. Rich rules and policies are fine."
    return ""


def _host_problem():
    problem = _untested()
    if problem:
        return problem
    code, out = docker.old_try(["info", "--format", "{{json .}}"])
    with contextlib.suppress(ValueError, AttributeError):
        if code == 0 and "nftables" in ((json.loads(out).get("FirewallBackend") or {}).get("Driver") or ""):
            return "This machine's Docker writes its firewall rules with nftables. hm's rules do not work beside those."
    return ""


def _your_rules():
    """hm's rules come first in DOCKER-USER and let new projects out, so rules of yours there do not count for them."""
    said, code = _sh("sudo", "iptables", "-S", "DOCKER-USER", check=False)
    own = [line for line in said.splitlines() if line.startswith("-A ") and line not in ("-A DOCKER-USER -j HM-FORWARD", "-A DOCKER-USER -j RETURN")]
    return [f"The firewall chain DOCKER-USER has {len(own)} rules that are not hm's. They count for your other containers, but not for hm's new projects."] if code == 0 and own else []


def _installed_docker():
    m = re.search(r"version (\d+[\w.+~-]*)", _sh(DOCKERD, "--version", check=False)[0] if os.path.exists(DOCKERD) else "")
    return m[1] if m else ""


def _members(group):
    try:
        entry = grp.getgrnam(group)
    except KeyError:
        return []
    return entry.gr_mem + [u.pw_name for u in pwd.getpwall() if u.pw_gid == entry.gr_gid]


def _saved_net():
    m = re.search(r"(?m)^HM_NET=(10\.\d{1,3})$", _read(NET))
    return m[1] if m else ""


def _others():
    """Every network that this machine knows, except hm's own."""
    text = [_sh("ip", "-4", "-o", "addr", "show", check=False)[0], _sh("ip", "-4", "route", "show", "table", "all", check=False)[0]]
    code, names = docker.old_try(["network", "ls", "-q"])
    if code == 0 and names.split():   # also those that no container uses now
        text.append(docker.old_try(["network", "inspect", "-f", "{{range .IPAM.Config}}{{println .Subnet}}{{end}}", *names.split()])[1])
    return networks("\n".join(text))


def _theirs():
    """The settings of the machine's Docker. What cannot be read is not hm's problem."""
    with contextlib.suppress(ValueError, HmError):
        data = json.loads(_read(THEIRS) or "{}")
        if isinstance(data, dict):
            return data
    return {}


def _files():
    """[(path, text now, text that hm needs)]"""
    uid, gid = _read(SUBUID), _read(SUBGID)
    owner, group = os.getuid(), os.getgid()
    ours = _ours(uid) or _ours(gid)
    base = ours[0] if ours else free_base([uid, gid], [owner, group])
    # The networks of the projects have addresses from it, so once chosen it stays.
    net = _saved_net() or free_net(_others())
    return [(SUBUID, uid, subid_text(uid, owner, base)), (SUBGID, gid, subid_text(gid, group, base)),
            (NET, _read(NET), f"HM_NET={net}\n"), (CONFIG, _read(CONFIG), docker_json(net, _theirs()))]


def _has_user():
    try:
        pwd.getpwnam(USER)
        return True
    except KeyError:
        return False


def _missing_rules():
    """What is wrong with hm's firewall rules, one line for each thing."""
    said, code = _sh("sudo", FIREWALL, "check", check=False)
    if code == 0:
        return []
    if not said.strip():
        raise HmError("hm could not look at its firewall rules, so it does not know whether they still keep your new projects apart. Try again: hm setup")
    return said.splitlines()


def _put_files_back(yes):
    """The package made a copy of this version for projects, see versions.py. Somebody can have removed or changed it."""
    wrong = versions.trouble(versions.own())
    if wrong:
        folder = versions.guest(versions.own()).parent
        ui.confirm([f"The files of this hm for new projects, in {folder}, {wrong}. hm puts them there again, with sudo. Nothing restarts."], yes)
        _sh("sudo", KEEP)


def _put_rules_back(yes):
    """The service hm-fw does this by itself. This is for what it cannot do, and for when somebody stopped it. Everything goes on without
    the rules, so nobody would notice that projects can reach each other. Nothing restarts for this, so no port closes either."""
    missing, watched = _missing_rules(), _is_active(WATCH)
    if missing:
        ui.confirm(["Some of hm's firewall rules are missing. They keep your new projects apart, and let them reach the network:", *(f"  {line}" for line in missing),
                    "Another program changed that. hm puts it right, with sudo. Nothing restarts."], yes)
        _sh("sudo", FIREWALL, "up", check=False)
    if not watched:
        if not missing:
            ui.confirm([f"The service {WATCH} does not run. It puts hm's firewall rules back when another program removes them. hm starts it, with sudo. Nothing else restarts."], yes)
        _systemctl("start", WATCH)
    if not missing:
        return
    missing = _missing_rules()
    if missing:
        raise HmError(f"hm could not put its firewall rules back: {', '.join(missing)}. Your new projects may reach each other. Until that is solved, stop those that must not: hm stop PROJECT")


def plan():
    """Lines that say what change() would do; none when there is nothing to do. Changes nothing."""
    files, new = _files(), not os.path.islink(ENABLED)
    changed = [path for path, now, wanted in files if now != wanted]
    info = _answers()
    if not (new or changed or not _has_user()) and info:
        return []
    net = _saved_net() or files[2][2].strip().partition("=")[2]
    if not new and not changed:
        return ["hm's Docker service does not answer. hm starts it again, with sudo."]
    if new and not os.path.exists(disk.DATA):
        disk.check(disk.IMAGES)
    lines = ["hm uses a Docker service of its own, next to the one that this machine has. For that, with sudo, hm adds:",
             f"  The service {SERVICE}, which starts with the machine. Its data is in {disk.DATA}"]
    if not _has_user():
        lines.append(f"  A system user {USER}, that nobody can log in as")
    lines += [f"  Lines for {USER} in {path}, so that root in a project is not root here" for path in changed if path in (SUBUID, SUBGID)]
    lines += [f"  The network range {net}.0.0/16 for projects, with firewall rules of its own (the chain HM-FORWARD). The service {WATCH} puts them back when another program removes them",
              f"  Settings in {os.path.dirname(CONFIG)}"]
    if _fedora() and shutil.which("firewall-cmd"):
        lines.append(f"  A zone for firewalld, hm-projects, in {FIREWALLD}/zones/hm-projects.xml, so that projects reach the network, but no services of this machine, except those that "
                     "you add there. Until firewalld reloads or restarts "
                     "by itself, its zone trusted lets them through, without a change in your files. hm does not reload it. Your zones and rules stay")
    copied = [key for key in COPIED if _theirs().get(key)]
    if copied:   # not the values: the address of a proxy can hold a password
        lines.append(f"  The same {', '.join(copied)} as in {THEIRS}")
    lines += [f"Free disk space: {disk.free() / disk.GB:.0f} GB. hm's images take about {disk.IMAGES // disk.GB} GB.", "",
              "The Docker that this machine has does not change or restart. Its containers, images and volumes stay as they are."]
    if not new:
        lines.append(f"{SERVICE} restarts. " + ("Agents go on, but the ports of your new projects are closed for a few seconds." if not info or info.get("LiveRestoreEnabled") else
                     "Somebody turned its setting live-restore off, so this stops your new projects, with everything that runs in them."))
    return lines


@hangups()
def change():
    """The caller has shown plan() and asked. Can be run again when it was cut off. When the service does
    not work, everything that was added here goes away again."""
    first, user, data = not os.path.islink(ENABLED), _has_user(), os.path.exists(disk.DATA)
    before = [(path, now) for path, now, _ in _files()]
    if not user:
        _sh("sudo", "useradd", "-r", "-U", "-s", "/usr/sbin/nologin", USER)
    problem = "hm's Docker did not start"
    try:
        for path, now, wanted in _files():   # again, because useradd can write to these files
            if now != wanted:
                _put(path, wanted, ("sudo", DOCKERD, "--validate", "--config-file") if path == CONFIG else ())
        if _start("start" if first else "restart"):
            return
        ui.say(_sh("sudo", "journalctl", "-u", SERVICE, "-n", "15", "--no-pager", "-o", "cat", check=False)[0].rstrip())
    except KeyboardInterrupt:
        problem = "This was interrupted"
    except HmError as e:
        problem = str(e)
    if first:
        _off()
        if not data:   # made just now, and empty
            _sh("sudo", "rm", "-rf", "--one-file-system", disk.DATA, check=False)
    for path, text in before:
        if not text and path in (NET, CONFIG):
            _sh("sudo", "rm", "-f", path)
        elif _read(path) != text:
            _put(path, text)
    if not user:
        _sh("sudo", "userdel", USER, check=False)
    if not first:
        _start("restart")
    raise HmError(f"{problem}. What hm setup changed is taken back. The Docker that this machine has was not touched.")


def _off():
    """Stops the service and takes its firewall rules away, with the service that would put them back. The data stays."""
    _systemctl("disable", "--now", SERVICE)
    _systemctl("reset-failed", SERVICE)
    _sh("sudo", FIREWALL, "down", check=False)


@hangups()
def undo(yes):
    if not os.path.islink(ENABLED) and not os.path.exists(CONFIG):
        raise HmError("There is nothing to take back: hm's Docker service is not set up.")
    if not _answers() and os.path.islink(ENABLED):
        _sh("sudo", "timeout", str(WAIT), "systemctl", "start", SERVICE, check=False)   # what runs in it can only be stopped through it
    answers = bool(_answers())
    running = [p.name for p in config.all_projects() if answers and project.is_running(p)]
    moved = [p.name for p in config.all_projects() if p.extra.get("from")]
    ui.confirm([
        "This turns hm's own Docker service off, and takes its firewall rules away" + (", also the zone hm-projects of firewalld." if _fedora() else "."),
        f"Your new projects stop, with everything that runs in them: {', '.join(running)}" if running else
        "None of your new projects is running." if answers else
        "hm's Docker does not answer. What still runs in your new projects goes on until this machine restarts.",
        *([f"These came from hm 0.2, and are on neither side then: {', '.join(moved)}. To take them back first: "
           + ", ".join(f"hm update --undo {name}" for name in moved)] if moved else []),
        f"Their code, logins and data stay, in {disk.DATA}. To use them again: hm setup",
        "The Docker that this machine has, and your projects of hm 0.2, stay as they are."], yes)
    if answers:
        names = docker.run(["ps", "-q"], quiet=True).split()
        if names:
            docker.run(["stop", "-t", project.STOP_SECONDS, *names], quiet=True)
    _off()
    firewall.forget()
    _sh("sudo", "rm", "-f", CONFIG)   # the network range stays in its file: the projects have addresses from it
    ui.done("hm's Docker service is off. To turn it on again: hm setup\n"
            f"To go back to hm 0.2, run the installer with HM_INSTALL_VERSION={old.scripts() or '0.2.X'}, see: hm help migrate")

