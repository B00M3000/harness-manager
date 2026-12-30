"""hm setup --check: looks at this machine and the projects. Changes nothing, but reading the firewall needs sudo."""
import ipaddress
import os
from pathlib import Path

from . import config, disk, docker, firewall, old, project, projects, setup, ui, versions
from .cli import version


def check():
    """1 if there is a problem, else 0."""
    problems = 0

    def test(good, text, bad, fix):
        nonlocal problems
        problems += not good
        ui.checked(bool(good), text if good else bad, "" if good else fix)

    info = setup._answers()
    ui.title(f"hm {version()}, Docker {(info or {}).get('ServerVersion', 'unknown')}")
    _service(test, info)
    _network(test)
    test(not disk.warning(), f"free disk space: {disk.free() / disk.GB:.0f} GB", f"free disk space: {disk.free() / disk.GB:.0f} GB", disk.warning())
    host = project.this_host(info or {})
    if host.apparmor:
        test(os.path.exists(project.APPARMOR_PROFILE), "AppArmor profile", "the AppArmor profile is missing", "install hm from its .deb package")
    wrong = versions.trouble(versions.own())
    test(not wrong, "hm's own files", f"hm's own files in {versions.guest(versions.own())} {wrong}", "run: hm setup")
    for device in ("/dev/net/tun", "/dev/fuse"):
        test(os.path.exists(device), device, f"{device} is missing", f"Docker inside a project needs it; try: sudo modprobe {Path(device).name}")
    _projects(test, info)
    waiting = old.names()
    for name in waiting:
        if old.cut_off(name).exists():
            ui.checked(None, f"moving {name} was cut off", f"to finish it: hm update {name}. To leave it in the old setup: hm up {name}")
    if waiting:
        ui.checked(None, f"projects of your old setup (hm 0.2), which this does not check: {', '.join(waiting)}")
    return 1 if problems else 0


def _service(test, info):
    restart = f"sudo systemctl restart {setup.SERVICE}"
    if not os.path.islink(setup.ENABLED):
        test(False, "", "hm's own Docker service is not set up", "run: hm setup")
    else:
        test(info, "hm's own Docker service answers", "hm's own Docker service does not answer", f"try: {restart}. To see why: sudo journalctl -u {setup.SERVICE}")
    if not info:
        return
    test(docker.remapped(info), "root in a project is not root here (userns-remap)", "root in a project would be root here (userns-remap is off)", "run: hm setup")
    test(info.get("LiveRestoreEnabled"), "projects go on while hm's Docker restarts (live-restore)", "a restart of hm's Docker stops all projects (live-restore is off)", "run: hm setup")
    have = setup._installed_docker()
    if have and have != info.get("ServerVersion"):
        ui.checked(None, f"hm's Docker still runs version {info.get('ServerVersion')}, and {have} is installed", f"to change to it, run: {restart}")
    said, code = setup._sh("sudo", setup.FIREWALL, "check", check=False)
    for line in said.splitlines() or ["hm's rules" if code == 0 else "hm could not look at it"]:
        test(code == 0, f"firewall: {line}", f"firewall: {line}", "new projects may reach each other, or have no network. To put hm's rules back, run: hm setup")
    test(setup._is_active(setup.WATCH), "hm puts its firewall rules back when another program removes them", "nothing puts hm's firewall rules back when another program removes them", "run: hm setup")
    if firewall.history():
        ui.checked(None, firewall.history())
    for line in setup._your_rules():
        ui.checked(None, line)


def _network(test):
    trouble = setup._host_problem() if setup._systemd() else ""
    if trouble:
        test(False, "", trouble.rstrip("."), "until that is solved, projects may reach each other, or have no network")
    net = setup._saved_net()
    if net:
        clash = [str(n) for n in setup._others() if n.overlaps(ipaddress.ip_network(f"{net}.0.0/16"))]
        test(not clash, f"nothing else uses hm's network range {net}.0.0/16", f"something else uses hm's network range {net}.0.0/16", f"{', '.join(clash)} is in it, maybe from a VPN")


def _projects(test, info):
    found = config.all_projects()
    made = {p.name: docker.inspect(p.container) for p in found} if info else {}
    if info and (docker.inspect("hm-tools", "volume") or any(made.values())):
        test(docker.inspect("hm-tools", "volume"), "shared tools", "the shared tools are missing", "run: hm update tools")
    elif info:
        ui.checked(None, "shared tools", "hm gets them when the first project starts")
    state = projects.states()[0] if made else None
    for p in found:
        if made.get(p.name):
            test(state(p) != "unfinished", f"project {p.name}, {state(p)}", f"the setup of project {p.name} did not finish", f"run: hm enter {p.name}")
        elif info:
            ui.checked(None, f"project {p.name}", "its next start takes a few minutes")
        if p.version and p.version != versions.own():
            wrong = versions.trouble(p.version)
            test(not wrong, f"files of hm {versions.number(p.version)}, which {p.name} has", f"the files of hm {versions.number(p.version)}, which {p.name} has, {wrong}",
                 f"install that version again, or run: hm stop {p.name}. Without them, its next start uses those of hm {version()}")
        if not p.isolated:
            test(os.path.isdir(p.dir), f"folder of {p.name}", f"the folder of {p.name} does not exist", f"to see what helps and keeps everything: hm enter {p.name}")
