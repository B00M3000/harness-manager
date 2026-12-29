"""Which version of hm a project has, and what it takes to give it this one.

A version is a number and a hash of its files, such as 0.3.0-1a2b3c4d5e6f. packaging/hm-keep puts a complete copy of it
into KEPT, which never changes afterwards. Every project sees all copies, read-only, and the link /opt/hm in its container
leads to its own. So one project can get another version without a new container, and the others keep theirs. See
"Every project has its own version" in docs/design.md.

Which one a project has is in its settings file, and which one made its container also in a label of that. Nothing in a
project can write to either."""
import json
import os
import re
from pathlib import Path
from typing import NamedTuple

from .changes import CHANGES, KINDS, LIVE, MOVE, RESTART
from .errors import HmError

ROOT = Path(__file__).resolve().parent.parent
# Never change these three: containers are made with them, and they stay for years.
KEPT = Path("/var/lib/harness-manager/versions")
INSIDE = "/opt/hm-versions"    # KEPT, in a project
LINK = "/opt/hm"               # the version of this project
LABEL = "hm.version"           # the version that made the container
CHECKOUT = "checkout"          # in place of the hash, when hm runs from a clone of the repository
INSIDE_CHECKOUT = "/opt/hm-checkout"
FORM = re.compile(rf"\d{{1,6}}\.\d{{1,6}}\.\d{{1,6}}-([0-9a-f]{{12}}|{CHECKOUT})")


def own():
    """The version of the hm that runs now."""
    if os.path.realpath(ROOT.parent) == os.path.realpath(KEPT):   # an older hm, for a project that still has it
        return ROOT.name
    try:
        return (ROOT / "ID").read_text().strip()   # packaging/build-deb.sh made it
    except FileNotFoundError:
        return f"{(ROOT / 'VERSION').read_text().strip()}-{CHECKOUT}"


def check(version):
    if not isinstance(version, str) or not FORM.fullmatch(version):
        raise HmError(f"{version!r} is not a version of hm.")
    return version


def number(version):
    """What people see: 0.3.0"""
    return version.partition("-")[0]


def _is_checkout(version):
    return version.endswith(f"-{CHECKOUT}")


# --- its files

def guest(version):
    """The folder of this machine with the scripts of that version for projects"""
    return ROOT / "guest" if _is_checkout(version) else KEPT / version / "guest"


def own_guest():
    """This hm's, for what it makes now"""
    if not guest(own()).is_dir():
        raise HmError(f"hm {number(own())} is not installed completely: its files in {KEPT} are missing. Your projects go on with the version that they have. "
                      "To repair that, run: hm setup. Nothing was changed.")
    return guest(own())


def mounts(version):
    """(folder here, folder in the project) for a container that this version makes. All versions, also those that come later."""
    return [(str(KEPT), INSIDE)] + ([(str(guest(version)), INSIDE_CHECKOUT)] if _is_checkout(version) else [])


def target(version):
    """Where the link in a project has to lead"""
    return INSIDE_CHECKOUT if _is_checkout(version) else f"{INSIDE}/{version}/guest"


def link(version):
    """The link as a tar file, for docker cp: that also works in a container that does not run."""
    import io
    import tarfile
    entry = tarfile.TarInfo(LINK.lstrip("/"))
    entry.type, entry.linkname, entry.mode = tarfile.SYMTYPE, target(version), 0o777
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w") as tar:
        tar.addfile(entry)
    return data.getvalue()


def trouble(version):
    """What is wrong with the files of a version, or "". Only root may change them: they run in projects."""
    paths = [guest(version), guest(version) / "boot.sh", guest(version) / "launch"]
    if not all(path.exists() for path in paths):
        return "are missing"
    if _is_checkout(version):   # whoever works on hm was warned about that
        return ""
    its = [path.stat() for path in (KEPT, KEPT / version, *paths)]
    return "do not belong to root alone" if any(s.st_uid != 0 or s.st_mode & 0o022 for s in its) else ""


def acpx_versions():
    """Those that the kept versions of hm work with. Each project starts the one of its hm, so all of them have to stay."""
    found = set()
    for file in KEPT.glob("*/guest/tools/acpx.json"):
        try:
            found.add(json.loads(file.read_text(encoding="utf-8"))["version"])
        except (OSError, ValueError, KeyError):
            pass
    return sorted(found)


# --- what it takes to get to this hm's version

class Needs(NamedTuple):
    kind: str        # LIVE, RESTART or MOVE; "newer" when the project is ahead of this hm
    to: str          # 0.3.2
    security: bool   # the project misses a fix for a hole


def _parts(version):
    return tuple(map(int, number(version).split(".")))


def needs(version):
    """None when the project has the number of this hm, or when nobody knows its version yet"""
    if not version or number(version) == number(own()):
        return None
    has, new = _parts(version), _parts(own())
    if has > new:
        return Needs("newer", number(own()), False)
    between = [change for its, change in CHANGES.items() if has < _parts(its) <= new]
    kinds = [change.kind for change in between] or [RESTART]   # a version without its line, which a test forbids
    return Needs(max(kinds, key=KINDS.index), number(own()), any(change.security for change in between))


def words(name, version):
    """For hm ls: "0.3.1", and what it takes when that is not this hm's version: "0.3.1, restart for 0.3.2"."""
    if not version:
        return ""
    its = needs(version)
    if its is None:
        return number(version) + ("" if version == own() else ", another build")
    what = {LIVE: f"no restart for {its.to}", RESTART: f"restart for {its.to}", MOVE: f"move with hm update {name}", "newer": f"newer than hm {its.to}"}[its.kind]
    return f"{number(version)}, {what}" + (" (security fix)" if its.security else "")
