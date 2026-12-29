"""hm update: the one way to a newer hm.

Only the new version knows what it needs. So hm unpacks it and runs its `hm update --plan OLD` before
the install, which changes nothing and fails when something is in the way. After the install it runs
`hm update --finish OLD`. Neither of them touches a project: those of hm 0.2 go on in the old setup.
Only when there is nothing to install, those that run get what the newest 0.2 has for them, without a restart.
Moving one of those is `hm update PROJECT`, in move.py.
Version 0.2.2 calls both, so every later version must keep them, and also: the names of the release
files, /usr/share/harness-manager/hm in the package, and "## X.Y.Z" headings in CHANGELOG.md."""
import argparse
import contextlib
import fcntl
import hashlib
import http.client
import os
import re
import subprocess
import tempfile
import urllib.request
from pathlib import Path

from . import config, move, old, project, setup, ui   # all of them now: the install replaces these files
from .errors import HmError
from .ui import clean

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = Path("/usr/share/harness-manager")   # where both packages put hm
REPO = "B00M3000/harness-manager"
RELEASES = f"https://github.com/{REPO}/releases"
INSTALL = f"https://raw.githubusercontent.com/{REPO}/main/install.sh"
MOST_TEXT, MOST_PACKAGE = 2 << 20, 200 << 20       # more than this is not ours
NOTES_LINES = 60
AGENT = {"User-Agent": "harness-manager"}
runner = subprocess.run
execv = os.execv


# --- text and versions

def show(*lines):
    for line in lines:
        ui.out(line)   # at once: apt and docker print too, and the order matters


def number(text):
    """"1.2.3" -> (1, 2, 3); None for anything else."""
    return tuple(map(int, text.split("."))) if re.fullmatch(r"[0-9]{1,6}(\.[0-9]{1,6}){2}", text) else None


def notes(changelog, have, new):
    """What the changelog says about every version after have, up to new. Of a version with
    "### Upgrade notes" only those, so they do not drown in the rest."""
    found = []
    for part in re.split(r"(?m)^## ", clean(changelog))[1:]:
        head, _, body = part.partition("\n")
        v = number(head.split()[0]) if head.split() else None
        if v is None or not number(have) < v <= number(new):
            continue
        upgrade = re.search(r"(?ms)^### Upgrade notes[ ]*\n(.*?)(?=^### |\Z)", body)
        found += [f"## {head}", *(upgrade[1] if upgrade else body).strip().splitlines(), ""]
    if len(found) > NOTES_LINES:
        found = [*found[:NOTES_LINES], "...", ""]
    return found


# --- downloads

class _HttpsOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not newurl.startswith("https://"):
            raise OSError("it leads away from https")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


open_url = urllib.request.build_opener(_HttpsOnly).open


def fetch(url, most, target=None):
    """The contents of url, or (with target) only saves them there. Raises OSError for every problem."""
    # file:// is for the tests, through HM_DOWNLOAD_URL.
    if not url.startswith(("https://", "file:///")):
        raise OSError("only https is allowed")
    request = urllib.request.Request(url, headers=AGENT)
    size, data = 0, []
    try:
        with open_url(request, timeout=30) as answer, open(target or os.devnull, "wb") as f:
            while block := answer.read(1 << 16):
                size += len(block)
                if size > most:
                    raise OSError("it is far too large")
                f.write(block) if target else data.append(block)
            wanted = answer.headers.get("Content-Length")
    except http.client.HTTPException as e:
        raise OSError(f"the answer was cut off ({type(e).__name__})") from None
    if wanted and wanted.isdigit() and int(wanted) != size:
        raise OSError(f"it was cut off after {size} of {wanted} bytes")
    return b"".join(data)


def latest():
    """The version number of the newest release."""
    found = os.environ.get("HM_LATEST")   # used by the tests
    if not found:
        try:   # GitHub leads to .../releases/tag/vX.Y.Z. Unlike its API, this has no hourly limit.
            request = urllib.request.Request(f"{RELEASES}/latest", method="HEAD", headers=AGENT)
            with open_url(request, timeout=30) as answer:
                found = answer.url.rpartition("/v")[2]
        except (OSError, http.client.HTTPException) as e:
            raise HmError(f"Could not ask GitHub for the newest version: {clean(str(e))}. Nothing was changed.") from None
    if not number(found):
        raise HmError("GitHub did not name a release. Nothing was changed.")
    return found


def show_notes(have, new):
    base = os.environ.get("HM_DOWNLOAD_URL") or f"https://raw.githubusercontent.com/{REPO}/v{new}"
    try:
        lines = notes(fetch(f"{base}/CHANGELOG.md", MOST_TEXT).decode("utf-8", "replace"), have, new)
    except OSError:
        lines = []
    ui.guide("\n".join(["", *lines])) if lines else show(f"(Could not load the release notes. They are at {RELEASES})")


def kind():
    """Which package this hm is from: rpm on Fedora, deb on Ubuntu, which can have the rpm command too."""
    try:
        return "rpm" if runner(["rpm", "-q", "harness-manager"], stdin=subprocess.DEVNULL, capture_output=True).returncode == 0 else "deb"
    except OSError:
        return "deb"


def download(new, folder):
    """Saves the package in folder and checks it. Returns its path."""
    base = os.environ.get("HM_DOWNLOAD_URL") or f"{RELEASES}/download/v{new}"
    file = folder / f"harness-manager.{kind()}"
    show(f"Downloading hm {new}")
    try:
        fetch(f"{base}/{file.name}", MOST_PACKAGE, file)
        sums = fetch(f"{base}/SHA256SUMS", MOST_TEXT).decode("ascii", "replace")
    except OSError as e:
        raise HmError(f"The download failed: {clean(str(e))}. Nothing was changed.") from None
    # Only the line of the .deb is a plain one; see packaging/build-deb.sh.
    wanted = [m[1] for m in re.finditer(rf"(?m)^(?:# )?([0-9a-f]{{64}}) [ *]{re.escape(file.name)}$", sums)]
    with open(file, "rb") as f:
        if wanted != [hashlib.file_digest(f, "sha256").hexdigest()]:
            raise HmError("The download is damaged: its checksum is wrong. Nothing was changed.")
    ask = ["rpm", "-qp", "--qf", "Package: %{NAME} Version: %{VERSION}", str(file)] if file.suffix == ".rpm" else ["dpkg-deb", "-f", str(file), "Package", "Version"]
    fields = _run(ask, stdout=subprocess.PIPE)
    if fields.returncode != 0 or fields.stdout.split() != ["Package:", "harness-manager", "Version:", new]:
        raise HmError(f"The download is not hm {new}. Nothing was changed.")
    return file


def _run(args, **kw):
    try:
        return runner(args, text=True, stdin=subprocess.DEVNULL, **kw)
    except OSError as e:
        raise HmError(f"Cannot run {args[0]}: {e.strerror}. Nothing was changed.") from None


# --- the steps around it

def ask_new(file, folder, have):
    """Lets the new version say what it brings. Raises when something is in the way."""
    (folder / "new").mkdir()
    unpack = (["bash", "-c", 'set -o pipefail; cd "$2" && rpm2cpio "$1" | cpio -idm --quiet', "bash", str(file), str(folder / "new")]
              if file.suffix == ".rpm" else ["dpkg-deb", "-x", str(file), str(folder / "new")])
    if _run(unpack).returncode != 0:
        raise HmError("The download cannot be unpacked. Nothing was changed.")
    hm = folder / "new" / PACKAGE.relative_to("/") / "hm"
    try:
        code = runner([str(hm), "update", "--plan", have], stdin=subprocess.DEVNULL).returncode
    except OSError:
        code = 127
    if code in (126, 127):   # it needs something that only the install brings
        show("(The new version cannot look at your projects before it is installed. It does so right after, and asks first.)")
    elif code != 0:
        raise HmError("The new version cannot be installed yet, see above. Nothing was changed.")


def install(file, new):
    show("Installing it (uses sudo)")
    if file.suffix == ".rpm":
        how = ["dnf", "install", "-y", "-q"]
    else:
        _run(["sudo", "apt-get", "update", "-qq"])   # may fail: often everything it needs is there
        # Settings files that you changed yourself stay. dpkg would ask, and has no terminal here.
        how = ["env", "DEBIAN_FRONTEND=noninteractive", "apt-get", "install", "-y", "-qq",
               "-o", "Dpkg::Options::=--force-confdef", "-o", "Dpkg::Options::=--force-confold"]
    done = _run(["sudo", *how, str(file)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if done.returncode != 0 or _installed() != new:
        show(*(done.stdout or "").splitlines())
        raise HmError(f"The install failed. Your projects and settings were not touched. hm is now: {_installed()}")
    show(f"hm {new} is installed.")


def _installed():
    try:
        return (ROOT / "VERSION").read_text().strip()
    except OSError:
        return f"missing. Install it again: curl -fsSL {INSTALL} | bash"


def upgrade(have, new, args):
    """Up to the question it changes nothing. Afterwards this process becomes the new hm."""
    with tempfile.TemporaryDirectory(prefix="hm-update-") as temp:
        folder = Path(temp)
        folder.chmod(0o755)   # apt reads the file as its own user
        file = download(new, folder)
        ask_new(file, folder, have)
        ui.confirm(["", f"Install hm {new}?"], args.yes)
        install(file, new)
    hm = str(ROOT / "hm")
    try:
        execv(hm, [hm, "update", "--finish", have, *(["--yes"] if args.yes else [])])
    except OSError as e:
        raise HmError(f"hm {new} is installed but did not start ({e.strerror}). Run: hm update") from None


def version():
    return (ROOT / "VERSION").read_text().strip()


def look_at(have):
    """Raises when hm 0.2 is newer here than the scripts in this package: old projects would go back to older ones."""
    brings = old.scripts()
    if number(have) and number(brings) and number(brings) < number(have) < (0, 3, 0):
        raise HmError(f"You have hm {have}, and hm {version()} brings the commands of {brings} for your old projects. That would be a step back for them. "
                      f"Wait for a newer hm 0.3. Your hm {have} goes on.")


def next_steps():
    """What an update means for the projects. Nothing in them changes, so there is nothing to ask."""
    waiting = old.names()
    if not waiting:
        return [f"Your projects, code and logins need no changes for hm {version()}."]
    lines = [f"Your projects of hm 0.2 go on as before, with the same commands: {', '.join(waiting)}."]
    if not os.path.islink(setup.ENABLED):
        lines.append("hm 0.3 keeps new projects in a Docker service of its own, beside them. To try it: hm setup. The guide: hm help migrate")
    else:
        lines.append("To move one of them to the new setup, when you want: hm update PROJECT. The guide: hm help migrate")
    return lines + [old.stays(name) for name in waiting if not old.can_move(name)]


@contextlib.contextmanager
def lock():
    """One update at a time. Becoming the new hm closes the file, and that hm takes the lock again."""
    with open(config.private_dir(config.paths().data_dir / "locks") / "update.lock", "a") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise HmError("Another hm update is running. Wait for it, then try again.") from None
        yield


# --- hm update

def parser():
    ap = ui.Parser(prog="hm update", usage=("hm update [--check] [--yes]", "hm update tools [NAME...]", "hm update PROJECT [--yes] [--stop-running]", "hm update --undo PROJECT [--yes]"),
                   description="Installs the newest hm. It shows what is new and asks first. No project restarts. If you have the newest one, running projects of hm 0.2 get what is new in 0.2. With 'tools' it updates the coding tools "
                   "and Git CLIs instead, for all projects. With a project of hm 0.2 it moves that one to the new setup: it shows what comes along, and asks.",
                   examples=(("hm update --check", "is there a new version?"), ("hm update tools", "the newest Claude Code and the others"),
                             ("hm update tools claude@2.1.350", "one tool, in one version"), ("hm update app", "moves the project app of hm 0.2"),
                             ("hm update --undo app", "takes it back to the old setup")),
                   epilog="The guide for moving from hm 0.2: hm help migrate")
    ap.add_argument("project", nargs="?", metavar="PROJECT", help="a project of hm 0.2, to move it to the new setup")
    what = ap.add_mutually_exclusive_group()
    what.add_argument("--check", action="store_true", help="only look for a new version")
    what.add_argument("--undo", metavar="PROJECT", help="take a project that was moved back to the old setup")
    what.add_argument("--plan", nargs="?", const="", metavar="OLD", help=argparse.SUPPRESS)     # an older hm runs these two
    what.add_argument("--finish", nargs="?", const="", metavar="OLD", help=argparse.SUPPRESS)
    ap.add_argument("-y", "--yes", action="store_true", help="do not ask")
    ap.add_argument("--stop-running", action="store_true", help="with PROJECT and --yes: also when a tool is working in it")
    return ap


def tools_parser():
    ap = ui.Parser(prog="hm update tools", usage="hm update tools [NAME...]", description="Installs the newest tools for all projects, or only the ones you name. "
                   "A tool that is running keeps its version until you start it again. See the versions with: hm --version --verbose")
    ap.add_argument("names", nargs="*", metavar="NAME", help=f"{', '.join(config.ALL_TOOLS)}; or with a version: claude@2.1.350")
    return ap


def _name(word):
    """A folder such as . stands for its project, old or new."""
    return old.named(word) or (project.find(word).name if "/" in word or word in (".", "..") else word)


def update(argv):
    if argv[:1] == ["tools"]:
        from . import tools
        names = tools_parser().parse_args(argv[1:]).names
        if old.is_old("tools"):
            ui.note(f"This updates the coding tools. Your project {old.stays('tools')}")
        return tools.update(names)
    ap = parser()
    args = ap.parse_args(argv)
    if args.project and (args.check or args.undo or args.plan is not None or args.finish is not None):
        ap.error("PROJECT stands alone, or after --undo")
    if args.undo:
        return move.undo(_name(args.undo), args.yes)
    if args.project:
        return move.move(_name(args.project), args.yes, args.stop_running)
    if args.plan:
        look_at(args.plan)
    if args.plan is not None or args.finish is not None:
        return show(*next_steps())
    have = version()
    new = latest()
    if number(new) > number(have):
        show(f"hm {new} is available. You have {have}.")
        show_notes(have, new)
        if args.check:
            return show("To install it: hm update")
        if ROOT != PACKAGE:
            raise HmError(f"This hm runs from {ROOT}, not from the package. Update it there with git pull. "
                          f"Or install the package: curl -fsSL {INSTALL} | bash")
        with lock():
            return upgrade(have, new, args)
    show(f"hm {have} is the newest version." if new == have else f"You have hm {have}. The newest normal release is {new}, so there is nothing to install.")
    if not args.check:
        show(*next_steps())
        old.bring_new()
