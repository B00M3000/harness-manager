"""What became of hm's firewall rules since you looked. When another program removed them, packaging/hm-fw puts them back and
writes that down. It is a service without a terminal, so hm says it with your next command."""
import contextlib
import re
import sys
import time
from pathlib import Path

from . import config, ui

FILE = "/var/lib/harness-manager/firewall"   # hm-fw writes it, the last 100 times. A line: SECONDS back|missing WHAT


def events():
    """[(seconds, "back" or "missing", what was wrong)], the oldest first."""
    try:
        lines = Path(FILE).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    return [(int(m[1]), m[2], ui.clean(m[3]).replace(";", ", ")) for m in (re.fullmatch(r"(\d{1,11}) (back|missing) (.*)", line) for line in lines) if m]


def _told():
    """A file of yours, with the time of the last one that you know about."""
    return config.paths().data_dir / "firewall-told"


def _when(found):
    def day(seconds):
        return time.strftime("%Y-%m-%d at %H:%M", time.localtime(seconds))
    times = [seconds for seconds, what, _ in found if what == "back"]
    return f"on {day(times[-1])}" if len(times) == 1 else f"{len(times)} times since {day(times[0])}, the last time on {day(times[-1])}"


def _solved(found):
    """hm does not know who solved what it could not."""
    return "They are back" if any(what == "missing" for _, what, _ in found) else "hm has put them back"


def tell(argv):
    """On stderr, before the command. Rules that are back: once, and only where somebody reads it: on a terminal, or in the list
    of hm ls. An editor (hm acp) or a script would swallow it. Rules that are still missing: every time."""
    found = events()
    if not found:
        return
    if found[-1][1] == "missing":
        ui.warn(f"WARNING: hm's firewall rules are not complete, and hm could not repair them by itself: {found[-1][2]}. "
                "Your new projects may reach each other, or have no internet. Run: hm setup")
        return
    told = 0
    with contextlib.suppress(OSError, ValueError):
        told = int(_told().read_text())
    new = [event for event in found if event[0] > told]
    if not new or not (ui.terminal(sys.stderr) or argv[0] == "ls" and not {"--json", "-q", "--quiet"} & set(argv)):
        return
    text = f"Another program removed firewall rules of hm {_when(new)}. {_solved(new)}, and nothing restarted. "
    text += "Until then" if any(what == "missing" for _, what, _ in new) else "For up to half a minute"
    text += ", your new projects could reach each other, or had no internet."
    if any("DOCKER-USER" in what for _, _, what in new):
        text += ("\nThe Docker of this machine may have lost its rules as well, and hm does not touch those. If your projects of hm 0.2, or other "
                 "programs in it, have no network now, it needs a restart. That also restarts them: sudo systemctl restart docker")
    ui.note(text)
    with contextlib.suppress(OSError):
        config.write_private(_told(), f"{new[-1][0]}\n")


def history():
    """A line for hm setup --check, also about what you know already. Nothing when it never happened."""
    found = events()
    back = [text for _, what, text in found if what == "back"]
    return f"another program removed firewall rules of hm {_when(found)}. {_solved(found)}. What was wrong then: {back[-1]}" if back else ""


def forget():
    """After hm setup --undo."""
    with contextlib.suppress(OSError):
        _told().unlink()
