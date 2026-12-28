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


def free(path=DATA):
    """Bytes that are free there, or where that folder will be. DATA: where hm's Docker keeps its data."""
    path = str(path)
    while not os.path.exists(path):
        path = os.path.dirname(path)
    return shutil.disk_usage(path).free


def check(need=0, path=DATA):
    """Raises when this would leave less than the reserve."""
    now = free(path)
    if now < RESERVE + need:
        wanted = f"{RESERVE // GB} GB" + (f", and about {need / GB:.0f} GB for this" if need >= GB else "")
        raise HmError(f"Too little disk space: {now / GB:.1f} GB is free for {path}. hm keeps {wanted}, because a full disk stops the databases in all of "
                      "your projects. Free some space, such as with: hm rm PROJECT. Nothing was changed.")


def warning():
    """A line for hm ls when little is left, otherwise nothing."""
    now = free()
    return f"Only {now / GB:.1f} GB of disk space is free. A full disk stops the databases in all of your projects." if now < RESERVE else ""
