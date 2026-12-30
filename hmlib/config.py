"""Saved settings and the checks for everything a user types. Settings are data: JSON, never executed."""
import contextlib
import errno
import ipaddress
import json
import os
import re
import shlex
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple

from . import versions
from .errors import HmError

SCHEMA = 1
TOOLS = ("claude", "qwen", "agy")   # the ones with accounts; gh, gt and fj use the project's own Git login
ALL_TOOLS = ("docker", "node", "claude", "qwen", "agy", "acpx", "gh", "gt", "fj")   # what hm update tools installs for all projects
PRESETS = {
    "node": "node:24-trixie",
    "python": "python:3.14-trixie",
    "go": "golang:1-trixie",
    "rust": "rust:1-trixie",
    "java": "eclipse-temurin:21-jdk",
    "ubuntu": "ubuntu:24.04",
    "fedora": "fedora:45",
}
RESERVED = ("tools", "remap", "update")
PORTD = 19999   # guest/portd.py listens here in every project
# Folders of the machine itself. In them, or in one around them, are sockets of your other programs and of
# Docker, and an agent that can use one of those is outside its project.
SYSTEM = ("/run", "/proc", "/sys", "/dev", "/etc", "/usr", "/boot", "/var/lib/docker", "/var/lib/hm-docker", "/var/lib/harness-manager",
          "/var/lib/containerd")
SHARED = ("/tmp", "/var/tmp", "/dev/shm")   # a folder in one of these is fine


class Paths(NamedTuple):
    config_dir: Path   # settings
    data_dir: Path     # accounts, saved Git logins, locks
    guest_dir: Path    # the scripts for projects that came with this hm. What a project gets is a copy, see versions.py


def paths() -> Paths:
    home = Path.home()
    config = os.environ.get("XDG_CONFIG_HOME") or home / ".config"
    data = os.environ.get("XDG_DATA_HOME") or home / ".local/share"
    guest = Path(__file__).resolve().parent.parent / "guest"
    return Paths(Path(config) / "harness-manager", Path(data) / "harness-manager", guest)


@dataclass
class Project:
    name: str
    dir: str                 # "" for an isolated project
    image: str
    isolated: bool = False
    docker: bool = True
    memory: str = "none"
    ports: list = field(default_factory=list)
    packages: list = field(default_factory=list)
    # Versions of hm, see versions.py: the one that made the container, and the one whose scripts it has. "" before there is a container.
    made_by: str = ""
    version: str = ""
    # Settings from a newer hm that this one does not know. Kept when saving.
    extra: dict = field(default_factory=dict, repr=False, compare=False)

    @property
    def container(self):
        return f"hm-{self.name}"

    @property
    def network(self):
        return f"hm-{self.name}"

    @property
    def code_dir(self):
        return f"/isolated/{self.name}" if self.isolated else self.dir

    @property
    def dev_uid(self):
        # 1000 is the owner on the host. An escape from an isolated project must not be.
        return 1001 if self.isolated else 1000


# --- checks

def _text(value, what):
    if not isinstance(value, str):
        raise HmError(f"{what} must be text, not {value!r}.")
    return value


def check_name(name):
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,40}", _text(name, "A project name")):
        raise HmError(f"Bad project name '{name}': use a-z, 0-9, - and _, at most 41 characters, starting with a letter or digit.")
    if name in RESERVED or "-port-" in name:
        raise HmError(f"The project name '{name}' is reserved. Pick another one.")
    return name


def check_new_name(name):
    """For a project that is made now. Older ones can be called like a tool."""
    if check_name(name) in TOOLS:
        raise HmError(f"'{name}' is the name of a tool. Pick another project name, such as {name}-app.")
    return name


def is_tool(word):
    return word.partition("@")[0] in TOOLS


def is_project(word):
    try:
        return exists(word)
    except HmError:
        return False


def slug(folder):
    """A project name made from a folder name. check_name still has to accept it."""
    text = re.sub(r"[^a-z0-9_-]", "-", Path(folder).name.lower())
    return text.lstrip("-_")[:41]


def check_memory(value):
    """The form that is saved: 8G and 8GB are 8g."""
    m = re.fullmatch(r"([1-9][0-9]*[mg])b?|none", _text(value, "Memory").lower())
    if not m:
        raise HmError(f"Bad memory size '{value}': it must look like 8g or 512m, or be none.")
    return m[1] or "none"


def memory_bytes(value):
    """Bytes for "8g" or "512m"; None for "none"."""
    value = check_memory(value)
    if value == "none":
        return None
    return int(value[:-1]) << (30 if value[-1] == "g" else 20)


def port_parts(port):
    """(host address, host port, port in the project). Without an address only this machine can connect."""
    parts = str(port).split(":")
    if len(parts) > 3 or not all(re.fullmatch(r"[0-9]{1,5}", n) and 1 <= int(n) <= 65535 for n in parts[-2:]):
        raise HmError(f"Bad port '{port}': use 3000, 8080:3000 or 0.0.0.0:8080:3000 (address:port on this machine:port in the project).")
    address = parts[0] if len(parts) == 3 else "127.0.0.1"
    try:
        ipaddress.IPv4Address(address)
    except ValueError:
        raise HmError(f"Bad address '{address}' in port '{port}': use an IPv4 address such as 0.0.0.0.") from None
    if int(parts[-1]) == PORTD:
        raise HmError(f"Port {PORTD} is used by hm itself. Pick another one.")
    return address, int(parts[-2] if len(parts) > 1 else parts[-1]), int(parts[-1])


def check_port(value):
    """The form that is saved: 3000 as a number, the longer forms as text."""
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise HmError(f"Bad port '{value}'.")
    port_parts(value)
    return int(value) if str(value).isdigit() else value


def check_account(value):
    """"claude@work" -> ("claude", "work"). Without @ the account is "default"."""
    tool, at, account = _text(value, "An account").partition("@")
    if tool not in TOOLS:
        raise HmError(f"Unknown tool '{tool}': use {', '.join(TOOLS)}, plus an optional account such as claude@work.")
    if not at:
        account = "default"
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", account):
        raise HmError(f"Bad account name '{account}': use letters, digits, - and _.")
    return tool, account


def check_package(value):
    # Capitals and _ are for Fedora, :i386 for apt. A leading - would be an option of apt or dnf.
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9+._-]*(:[a-z0-9]+)?", _text(value, "A package name")):
        raise HmError(f"Bad package name '{value}'.")
    return value


def check_image(value):
    """A preset name or an image name; returns the image name."""
    image = PRESETS.get(_text(value, "An image name"), value)
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/:@-]*", image):
        raise HmError(f"Bad image name '{value}'.")
    return image


def check_folder(value):
    """The real, absolute path of a project folder. The folder does not have to exist yet."""
    folder = os.path.realpath(os.path.expanduser(_text(value, "A folder")))
    if re.search(r'[\x00-\x1f\x7f:"$\\]', folder):
        raise HmError("The folder path has a character that Docker cannot mount.")
    home = os.path.realpath(Path.home())
    if inside(home, folder):
        raise HmError(f"Pick a project folder, not {folder}: agents can change everything in it.")
    temporary = any(folder != shared and inside(folder, shared) for shared in SHARED)
    if folder in SHARED or (not temporary and any(inside(folder, own) or inside(own, folder) for own in SYSTEM)):
        raise HmError(f"Pick a project folder, not {folder}: it belongs to this machine, and other programs use it. "
                      "A folder in your home folder is best, such as ~/ws/app.")
    for own in paths()[:2]:
        own = os.path.realpath(own)
        if inside(own, folder) or inside(folder, own):
            raise HmError(f"Pick another folder: {folder} holds hm's own settings and logins, or is inside them.")
    return folder


def check_apart(folder):
    """No project in the folder of another one. An agent in the outer one could put a link where the inner
    folder is, to a folder of yours, and Docker would give that to the inner project. And no project in a
    folder that hm 0.2 works in."""
    from . import old
    old.check_folder(folder)
    for p in all_projects():
        if not p.isolated and p.dir != folder and (inside(folder, p.dir) or inside(p.dir, folder)):
            where = f"inside the project {p.name} ({p.dir})" if inside(folder, p.dir) else f"around the project {p.name} ({p.dir})"
            raise HmError(f"{folder} is {where}. Agents in the outer one could change what the inner one opens. "
                          f"Use the project {p.name} for it, or pick a folder next to it.")


def inside(path, folder):
    """Both must be real, absolute paths. A folder is inside itself."""
    return path == folder or path.startswith(folder.rstrip("/") + "/")


# --- saved settings

FIELDS = ("name", "dir", "image", "isolated", "docker", "memory", "ports", "packages", "made_by", "version")


def private_dir(path):
    """Makes a folder that only you can read. Also closes one that already exists."""
    path = Path(path)
    for folder in [*reversed(path.parents), path]:   # mkdir(parents=True) would leave parents open
        folder.mkdir(mode=0o700, exist_ok=True)
    path.chmod(0o700)
    return path


def write_private(path, text):
    """Writes a 0600 file in one step, so a crash never leaves half a file."""
    path = Path(path)
    private_dir(path.parent)
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")   # mkstemp makes it 0600
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        rename(temp, path)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(temp)
        raise


def rename(file, target):
    """In one step, and still so after a power cut."""
    os.replace(file, target)
    folder = os.open(os.path.dirname(target), os.O_RDONLY)
    try:
        os.fsync(folder)
    finally:
        os.close(folder)


def settings_file(name):
    return paths().config_dir / "projects" / f"{check_name(name)}.json"


def exists(name):
    return settings_file(name).is_file()


def aside_file(name):
    """The settings of a project that went back to hm 0.2. Without its settings file, it is an old project again."""
    return settings_file(name).parent / "back" / f"{name}.json"


def load(name, file=None):
    file = file or settings_file(name)
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
    except FileNotFoundError:
        import difflib
        near = difflib.get_close_matches(name, [f.stem for f in file.parent.glob("[!.]*.json")], 1)
        raise HmError(f"No project called '{name}'." + (f" Did you mean {near[0]}?" if near else "") + " See hm ls, or make one with: hm init") from None
    except (OSError, ValueError) as e:
        raise HmError(f"Cannot read {file}: {e}") from None
    try:
        return _from_data(name, data)
    except HmError as e:
        raise HmError(f"{file}: {e}") from None


def _from_data(name, data):
    if not isinstance(data, dict):
        raise HmError("this is not a settings file.")
    if data.get("schema", SCHEMA) != SCHEMA:
        raise HmError("these settings are from a newer hm. Update hm first.")
    if data.get("name", name) != name:
        raise HmError(f"the name in the file is {data['name']!r}, not {name!r}.")
    p = Project(name, data.get("dir", ""), data.get("image", ""))
    for key in ("isolated", "docker"):
        value = data.get(key, getattr(p, key))
        if not isinstance(value, bool):
            raise HmError(f"{key} must be true or false.")
        setattr(p, key, value)
    if p.isolated:
        if p.dir:
            raise HmError("an isolated project cannot have a folder.")
    elif not isinstance(p.dir, str) or not os.path.isabs(p.dir):
        raise HmError("dir must be the full path of the project folder.")
    else:
        check_folder(p.dir)
    p.image = check_image(p.image)
    p.memory = check_memory(data.get("memory", "none"))
    for key, check in (("ports", check_port), ("packages", check_package)):
        value = data.get(key, [])
        if not isinstance(value, list):
            raise HmError(f"{key} must be a list.")
        setattr(p, key, [check(v) for v in value])
    for key in ("made_by", "version"):
        if data.get(key):
            setattr(p, key, versions.check(data[key]))
    p.extra = {k: v for k, v in data.items() if k not in FIELDS and k != "schema"}
    return p


def save(p):
    data = {"schema": SCHEMA, **{k: getattr(p, k) for k in FIELDS}, **p.extra}
    _from_data(p.name, data)   # never write what load would refuse
    try:
        write_private(settings_file(p.name), json.dumps(data, indent=2) + "\n")
    except OSError as e:
        e.filename = str(settings_file(p.name))
        raise HmError(f"The settings of {p.name} cannot be saved. {trouble(e)}") from None


def trouble(e):
    """What to do about an OSError: which file, why, and what helps."""
    if e.errno in (errno.ENOSPC, errno.EDQUOT):
        return f"There is no space left for {e.filename or 'a file'}. Free some space there first."
    if e.errno in (errno.EACCES, errno.EPERM):
        text, file = f"You have no access to {e.filename}.", str(e.filename)
        if not any(inside(file, str(folder)) for folder in (paths().config_dir, paths().data_dir)):   # a file of the system stays as it is
            return text
        return f"{text} If that belongs to root, make it yours: sudo chown -R {os.getuid()}:{os.getgid()} {shlex.quote(os.path.dirname(file))}"
    return f"{e.filename}: {e.strerror}."


def delete(name):
    settings_file(name).unlink(missing_ok=True)


def all_projects():
    """Every project, by name. One damaged file does not hide the others."""
    found = []
    for file in sorted((paths().config_dir / "projects").glob("[!.]*.json")):
        try:
            found.append(load(file.stem))
        except HmError as e:
            from . import ui
            ui.warn(f"Skipped: {e}")
    return found


def find_here(cwd):
    """The project whose folder contains cwd; the deepest one when they are nested. None if there is none."""
    here = os.path.realpath(cwd)
    found = [p for p in all_projects() if not p.isolated and inside(here, p.dir)]
    return max(found, key=lambda p: len(p.dir), default=None)


def old_settings():
    """Settings files of hm 0.2. They stay where they are, see old.py."""
    return sorted(paths().config_dir.glob("*.env"))
