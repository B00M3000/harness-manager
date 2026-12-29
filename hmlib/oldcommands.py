"""The commands of hm 0.2. They keep working until at least 1.0.
On a terminal they name the new command. The help does not show them.
Here they are about new projects. Those for a project of hm 0.2 go to its own scripts, see old.py."""
import json
import os

from . import config, docker, old, project, ui
from .errors import HmError


def up(argv):
    ap = ui.Parser(prog="hm up", usage="hm up PROJECT|FOLDER [--no-docker]", description="From hm 0.2: starts a project, or makes one from a folder.")
    ap.add_argument("project")
    ap.add_argument("--no-docker", action="store_true")
    a = ap.parse_args(argv)
    if config.is_project(a.project):
        ui.renamed("hm up PROJECT", "hm window PROJECT, hm run or hm enter. All of them start the project")
        p = config.load(a.project)
    elif os.path.isdir(a.project):
        ui.renamed("hm up FOLDER", "hm init FOLDER")
        folder = config.check_folder(a.project)
        p = next((q for q in config.all_projects() if q.dir == folder), None)
        if p is None:
            config.check_apart(folder)
            name = config.check_new_name(config.slug(folder))
            old.check_name(name)
            if config.exists(name):
                raise HmError(f"There is already a project called {name}. Use: hm init {folder} --name OTHER-NAME")
            if not docker.remapped(docker.info()):   # before anything is saved, as hm init does
                raise HmError("Docker is not ready for hm yet. Run: hm setup")
            p = config.Project(name, folder, config.PRESETS["node"], docker=not a.no_docker)
            config.save(p)
            project.create(p)
    else:
        raise HmError(f"No project or folder called '{a.project}'. Make a project with: hm init")
    if a.no_docker and p.docker:
        ui.note(f"{p.name} was made with its own Docker, and keeps it.")
    project.ensure_running(p)
    ui.done(f"Ready: hm run {p.name} claude")


def down(argv):
    ui.renamed("hm down", "hm stop")
    from . import projects
    return projects.stop(argv, epilog="For a project of hm 0.2, name it: hm down PROJECT. That does not ask, and removes its containers: what runs in it ends, "
                         "and programs that you installed by hand are lost. Code, logins and databases stay.")


def build(argv):
    ui.Parser(prog="hm build", usage="hm build [PROJECT]", description="From hm 0.2, where it built images. Now it updates the shared tools. "
              "For projects of hm 0.2 it builds their images, as before.").parse_known_args(argv)
    ui.renamed("hm build", "hm update tools")
    from . import tools
    return tools.update([])


def auth(argv):
    ui.renamed("hm auth", "hm git")
    from . import gitcmd
    return gitcmd.git(argv)


def _one(command, argv):
    ap = ui.Parser(prog=f"hm {command}", usage=f"hm {command} PROJECT", description="From hm 0.2.")
    ap.add_argument("project")
    return project.find(ap.parse_args(argv).project)


def accounts(argv):
    p = _one("accounts", argv)
    ui.renamed("hm accounts", "hm account ls")
    from . import accounts as those
    for name in those.names(p):
        ui.out(name)


def config_(argv):
    p = _one("config", argv)
    ui.renamed("hm config", "hm ls PROJECT")
    file = config.settings_file(p.name)
    ui.say(f"# {file}")
    ui.out(json.dumps(json.loads(file.read_text(encoding="utf-8")), indent=2))


def shell(argv):
    ui.renamed("hm shell", "hm enter")
    from . import run
    return run.enter(argv)
