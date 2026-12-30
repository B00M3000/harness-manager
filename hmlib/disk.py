"""Free disk space. hm's Docker and the machine's Docker share one disk, so a new project that fills
it would stop the databases of the old ones too. hm cannot limit what a project writes, but it does
not start anything large when little is left."""
import os
import shutil

from .errors import HmError

DATA = "/var/lib/hm-docker"
GB = 1 << 30
RESERVE = 10 * GB   # stays free
IMAGES = 5 * GB     # about what hm's own images and tools take
AGAIN = 3 * GB      # enough to make a project again that is there: its data is, and often its image


def free(path=DATA):
    """Bytes that are free there, or where that folder will be. DATA: where hm's Docker keeps its data."""
    path = str(path)
    while not os.path.exists(path):
        path = os.path.dirname(path)
    return shutil.disk_usage(path).free


def check(need=0, path=DATA, reserve=RESERVE):
    """Raises when this would leave less than the reserve."""
    now = free(path)
    if now < reserve + need:
        wanted = f"{reserve // GB} GB" + (f", and about {need / GB:.0f} GB for this" if need >= GB else "")
        raise HmError(f"Too little disk space: {now / GB:.1f} GB is free for {path}. hm keeps {wanted}, because a full disk stops the databases in all of "
                      f"your projects. {tips()}Nothing was changed.")


def tips():
    """What frees space. First what loses nothing: people do what they read first, and hm rm deletes the databases that they work with."""
    from . import config, docker, old
    projects = config.all_projects()
    if not projects and not config.old_settings():
        return "Free some space first. "
    lines = ["\nThese free space and lose nothing. In each project that runs: hm run PROJECT -- docker builder prune"]
    if projects:   # what hm update tools has replaced
        lines.append(f"Images of hm that nothing uses: docker -H unix://{docker.SOCKET} image prune")
    moved = [p.name for p in projects if p.extra.get("from") and old.sides(p.name)]
    if moved:
        lines.append(f"Old copies from hm 0.2 take space too, and hm cannot remove those yet: {', '.join(moved)}.")
    if projects:
        lines.append("hm rm PROJECT frees more, but it deletes the databases and Git logins that this project has now.")
    return "\n".join([*lines, ""])


def warning():
    """A line for hm ls when little is left, otherwise nothing."""
    now = free()
    return f"Only {now / GB:.1f} GB of disk space is free. A full disk stops the databases in all of your projects." if now < RESERVE else ""
