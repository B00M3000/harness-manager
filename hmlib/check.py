"""hm setup --check: looks at this machine and the projects, and changes nothing."""
import os
from pathlib import Path

from . import config, docker, migrations, project, projects, ui


def check():
    """1 if there is a problem, else 0."""
    problems = 0

    def test(good, text, fix):
        nonlocal problems
        problems += not good
        ui.checked(bool(good), text, "" if good else fix)

    info = docker.info()
    ui.title(f"hm {migrations.version()}, Docker {info.get('ServerVersion', 'unknown')}")
    test(docker.remapped(info), "root in a project is not root here (userns-remap)", "run: hm setup")
    test(info.get("LiveRestoreEnabled"), "projects survive a restart of Docker (live-restore)", "run: hm setup")
    host = project.this_host(info)
    if host.apparmor:
        test(os.path.exists(project.APPARMOR_PROFILE), "AppArmor profile", "install hm from its .deb package")
    test(os.access(host.seccomp_path, os.R_OK), "hm's own files", "install hm again")
    for device in ("/dev/net/tun", "/dev/fuse"):
        test(os.path.exists(device), device, f"Docker inside a project needs it; try: sudo modprobe {Path(device).name}")
    test(migrations.layout() in (None, migrations.current()), "your data fits this hm", "run: hm update")
    if migrations.strays():
        test(False, f"settings of hm 0.2 that are not used: {migrations.stray_names()}", "to carry them over, run: hm update")
    found = config.all_projects()
    made = {p.name: docker.inspect(p.container) for p in found}
    if docker.inspect("hm-tools", "volume") or any(made.values()):
        test(docker.inspect("hm-tools", "volume"), "shared tools", "run: hm update tools")
    else:
        ui.checked(None, "shared tools", "hm gets them when the first project starts")
    state = projects.states()
    for p in found:
        if made[p.name]:
            test(state(p) != "unfinished", f"project {p.name}, {state(p)}", f"its setup did not finish, so run: hm enter {p.name}")
        else:   # normal after hm update has carried it over
            ui.checked(None, f"project {p.name}", "its next start takes a few minutes")
        if not p.isolated:
            test(os.path.isdir(p.dir), f"folder of {p.name}", f"{p.dir} does not exist")
    return 1 if problems else 0
