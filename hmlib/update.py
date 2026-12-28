"""hm update: the one way to a newer hm.

Only the new version knows what it changes in the data of an older one. So hm unpacks it and runs its
`hm update --plan OLD` before the install, which changes nothing and fails when something is in the way.
After the install it runs `hm update --finish OLD`. 0.2.2 and later do the same, so every later version
must keep both, and also: the names of the release files, /usr/share/harness-manager/hm in the package,
and "## X.Y.Z" headings in CHANGELOG.md."""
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

from . import config, migrations, project, ui   # all of them now: the install replaces these files
from .errors import HmError
from .ui import clean

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = Path("/usr/share/harness-manager")   # where the .deb puts hm
REPO = "B00M3000/harness-manager"
RELEASES = f"https://github.com/{REPO}/releases"
INSTALL = f"https://raw.githubusercontent.com/{REPO}/main/install.sh"
DEB = "harness-manager.deb"
MOST_TEXT, MOST_DEB = 2 << 20, 200 << 20       # more than this is not ours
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


def download(new, folder):
    """Saves the package in folder and checks it. Returns its path."""
    base = os.environ.get("HM_DOWNLOAD_URL") or f"{RELEASES}/download/v{new}"
    deb = folder / DEB
    show(f"Downloading hm {new}")
    try:
        fetch(f"{base}/{DEB}", MOST_DEB, deb)
        sums = fetch(f"{base}/SHA256SUMS", MOST_TEXT).decode("ascii", "replace")
    except OSError as e:
        raise HmError(f"The download failed: {clean(str(e))}. Nothing was changed.") from None
    wanted = [m[1] for m in re.finditer(rf"(?m)^([0-9a-f]{{64}}) [ *]{re.escape(DEB)}$", sums)]
    with open(deb, "rb") as f:
        if wanted != [hashlib.file_digest(f, "sha256").hexdigest()]:
            raise HmError("The download is damaged: its checksum is wrong. Nothing was changed.")
    fields = _run(["dpkg-deb", "-f", str(deb), "Package", "Version"], stdout=subprocess.PIPE)
    if fields.returncode != 0 or fields.stdout.split() != ["Package:", "harness-manager", "Version:", new]:
        raise HmError(f"The download is not hm {new}. Nothing was changed.")
    return deb


def _run(args, **kw):
    try:
        return runner(args, text=True, stdin=subprocess.DEVNULL, **kw)
    except OSError as e:
        raise HmError(f"Cannot run {args[0]}: {e.strerror}. Nothing was changed.") from None


# --- the steps around it

def ask_new(deb, folder, have, stop_running):
    """Lets the new version say what it would do. Raises when something is in the way."""
    if _run(["dpkg-deb", "-x", str(deb), str(folder / "new")]).returncode != 0:
        raise HmError("The download cannot be unpacked. Nothing was changed.")
    hm = folder / "new" / PACKAGE.relative_to("/") / "hm"
    try:
        code = runner([str(hm), "update", "--plan", have, *(["--stop-running"] if stop_running else [])], stdin=subprocess.DEVNULL).returncode
    except OSError:
        code = 127
    if code in (126, 127):   # it needs something that only the install brings
        show("(The new version cannot look at your projects before it is installed. It does so right after, and asks first.)")
    elif code != 0:
        raise HmError("The new version cannot take over your projects yet, see above. Nothing was changed.")


def install(deb, new):
    show("Installing it (uses sudo)")
    _run(["sudo", "apt-get", "update", "-qq"])   # may fail: often everything it needs is there
    # Settings files that you changed yourself stay. dpkg would ask, and has no terminal here.
    done = _run(["sudo", "env", "DEBIAN_FRONTEND=noninteractive", "apt-get", "install", "-y", "-qq",
                 "-o", "Dpkg::Options::=--force-confdef", "-o", "Dpkg::Options::=--force-confold", str(deb)],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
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
        deb = download(new, folder)
        ask_new(deb, folder, have, args.stop_running)
        if args.dry_run:
            show("Nothing was changed. To go on: hm update")
            return
        ui.confirm(["", f"Install hm {new}?"], args.yes)
        install(deb, new)
    hm = str(ROOT / "hm")
    try:
        execv(hm, [hm, "update", "--finish", have, *(["--yes"] if args.yes else []), *(["--stop-running"] if args.stop_running else [])])
    except OSError as e:
        raise HmError(f"hm {new} is installed but did not start ({e.strerror}). Run: hm update") from None


def plan(args):
    """For --plan and --dry-run. The exit code is 1 when something is in the way."""
    steps = migrations.pending()
    if not steps:
        show(f"Your projects, code and logins need no changes for hm {migrations.version()}.", *_stray_note())
        return 0
    show(*migrations.plan_lines(steps))
    problems = migrations.problems(steps[0], args.stop_running)
    show(*(f"In the way: {p}" for p in problems))
    return 1 if problems else 0


def _reinstall(version):
    return f"curl -fsSL {INSTALL} | HM_INSTALL_VERSION={version} bash"


def _way_back(step):
    """For someone who has the new hm but cannot, or does not want to, move yet."""
    if (migrations.read_state() or {}).get("pending"):
        return ["To go back: hm update --undo"]
    old = migrations.old_version(step)
    return [f"hm {old} still works with your projects as they are. To use it until then:", f"  {_reinstall(old)}",
            "Read first: hm help migrate"]


def _stray_note():
    names = migrations.stray_names()
    return [f"There are settings of hm 0.2 that hm does not use: {names}. To carry them over: hm update"] if names else []


def finish(args):
    """Runs the steps that the data still needs."""
    steps = migrations.pending()
    if not steps:
        migrations.note_version()
        show(f"Your projects, code and logins need no changes for hm {migrations.version()}.")
        if migrations.layout() is None:
            show("Next: hm setup")
        if migrations.strays():
            carry_strays(args)
        return
    if plan(args) != 0:
        raise HmError("\n".join(["Nothing was changed. When this is solved, run: hm update", *_way_back(steps[0])]))
    # Known when an older hm update started this one. The way back then names that version.
    old = args.finish or ""
    try:
        ui.confirm(["Do this now?"], args.yes)
    except HmError as e:
        raise HmError("\n".join([f"{e} Your projects wait, and nothing is lost. When you are ready: hm update", *_way_back(steps[0])])) from None
    migrations.run_steps(steps, args.stop_running, old)
    show("", "Done. A project starts when you use it: hm window PROJECT. The first time takes a few minutes.",
         "See them with: hm ls. Check this machine with: hm setup --check",
         "Your old data is still there. To go back: hm update --undo")


def carry_strays(args):
    show("", f"There are settings of hm 0.2 that hm does not use: {migrations.stray_names()}", "")
    lines, busy = migrations.stray_plan()
    show(*lines)
    if busy and not args.stop_running:
        raise HmError(f"Still running: {', '.join(busy)}. Finish there first, or add --stop-running. Nothing was changed.")
    try:
        ui.confirm(["", "Carry them over now?"], args.yes)
    except HmError as e:   # hm itself is up to date, so this is no failure
        show(f"{e} hm goes on without them. To carry them over later: hm update")
        return
    migrations.carry_strays()


def undo(args):
    step, backup = migrations.last_step()
    if step is None:
        waiting = migrations.pending()
        if waiting:
            raise HmError("\n".join(["There is nothing to take back: your projects were not moved yet.", *_way_back(waiting[0])]))
        raise HmError("There is nothing to take back.")
    problems = migrations.undo_problems(step, backup, args.stop_running)
    if problems:
        raise HmError("\n".join([*problems, "Nothing was changed."]))
    old = migrations.old_version(step)
    ui.confirm([f"This takes back: {step.title}", *step.undo_plan(migrations.Context(migrations.backups() / backup))], args.yes)
    migrations.undo_step(step, backup)
    show(f"Taken back. Your data is as hm {old} left it, and this hm does not work with that.",
         f"To use hm {old} again: {_reinstall(old)}",
         "To go forward again: hm update")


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
    ap = ui.Parser(prog="hm update", usage=("hm update [options]", "hm update tools [NAME...]"), description="Installs the newest hm and brings your projects and logins along. It shows what is new and "
                                 "what changes, and asks first. With 'tools' it updates the coding tools and Git CLIs instead, for all projects.",
                   examples=(("hm update --check", "is there a new version?"), ("hm update tools", "the newest Claude Code and the others"), ("hm update tools claude@2.1.350", "one tool, in one version")),
                                 epilog="The guide for every version: hm help migrate")
    what = ap.add_mutually_exclusive_group()
    what.add_argument("--check", action="store_true", help="only look for a new version")
    what.add_argument("--dry-run", action="store_true", help="show everything that would happen, and change nothing")
    what.add_argument("--undo", action="store_true", help="take back the last change to your data, where that is possible")
    what.add_argument("--plan", nargs="?", const="", metavar="OLD", help=argparse.SUPPRESS)     # an older hm runs these two
    what.add_argument("--finish", nargs="?", const="", metavar="OLD", help=argparse.SUPPRESS)
    ap.add_argument("-y", "--yes", action="store_true", help="do not ask")
    ap.add_argument("--stop-running", action="store_true", help="go on even when a tool is running in a project that has to stop")
    return ap


def tools_parser():
    ap = ui.Parser(prog="hm update tools", usage="hm update tools [NAME...]", description="Installs the newest tools for all projects, or only the ones you name. "
                   "A tool that is running keeps its version until you start it again. See the versions with: hm --version --verbose")
    ap.add_argument("names", nargs="*", metavar="NAME", help=f"{', '.join(config.ALL_TOOLS)}; or with a version: claude@2.1.350")
    return ap


def update(argv):
    if argv[:1] == ["tools"]:
        from . import tools
        return tools.update(tools_parser().parse_args(argv[1:]).names)
    args = parser().parse_args(argv)
    if args.plan is not None:
        return plan(args)
    if args.finish is not None or args.undo:
        with lock():
            return undo(args) if args.undo else finish(args)
    have = migrations.version()
    try:
        new = latest()
    except HmError as e:
        if args.check or (migrations.layout() or 0) > migrations.current() or not migrations.pending():
            raise
        show(str(e), "Your projects still have to be brought to the version you have, so hm goes on with that.")
        new = None
    if new and number(new) > number(have):
        show(f"hm {new} is available. You have {have}.")
        show_notes(have, new)
        if args.check:
            show("To install it: hm update")
            return 0
        if ROOT != PACKAGE:
            raise HmError(f"This hm runs from {ROOT}, not from the package. Update it there with git pull, then run hm update again. "
                          f"Or install the package: curl -fsSL {INSTALL} | bash")
        if args.dry_run:
            return upgrade(have, new, args)
        with lock():
            return upgrade(have, new, args)
    if new:
        show(f"hm {have} is the newest version.")
    if (migrations.layout() or 0) > migrations.current():
        raise HmError("But your data is from a newer hm, and there is no release of that yet. Install that hm again. Nothing was changed.")
    if args.check:
        show(*(f"Your projects still need: {step.title}. Run: hm update" for step in migrations.pending()), *_stray_note())
        return 0
    if args.dry_run:
        return plan(args)
    with lock():
        return finish(args)
