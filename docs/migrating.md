# From hm 0.2 to 0.3

In 0.3 a project works differently inside: it is one container that stays, with its own Docker in it.
So 0.3 runs **next to** your 0.2 projects, in a Docker service of its own. One `hm` command works for both.
You try 0.3 with a second clone. Then you move one project at a time, whenever you want, and can take each one back.

- Installing 0.3 and running `hm setup` changes nothing in your 0.2 projects. They keep running, with
  the same containers, databases and logins.
- Only `hm update app` stops an old project: that one, and only after you said yes.
- The Docker that your machine has does not change or restart. Containers that are not from hm stay too.
- Nothing old is deleted, also not after a move.

`hm ls` shows both kinds. The old ones are under "Old setup (0.2)":

    NAME     STATUS   PORTS      CODE
    app-try  running  8080:3000  /home/you/ws/app-try

    Old setup (0.2)
    NAME  STATUS   PORTS  CODE
    app   running  3000   /home/you/ws/app

`app` below is the name of your project.

## Checklist

There is no deadline between these steps. Stop anywhere: what you have then keeps working.

1. [ ] `hm setup`, then `hm setup --check` names no problem.
2. [ ] A second clone works as `app-try`: each of your tools finishes a real task, also in your editor.
3. [ ] In it, `git fetch`, a push to a branch, and `docker compose up` work.
4. [ ] `hm window app-try` is as you left it after the connection dropped.
5. [ ] Your old projects behaved normally for some days.
6. [ ] One restart of the machine, when no agent works. Then both kinds are back. If `hm enter app -- docker ps`
   fails, this repairs it: `hm down app`, then `hm up app`.
7. [ ] The databases of `app` are exported, and the ends of the files are right.
8. [ ] No agent works in `app`. Then `hm update app`.
9. [ ] Signed in once more, databases imported, and `app` works.
10. [ ] The next project, from step 7.

Until all is well: do not run `docker volume prune -a`, see below.

## 1. Set up

    hm setup

It shows everything that it would add, and asks first. It needs `sudo`, Docker 28 or newer, and
about 15 GB of free disk space. New projects and their images come on top of that.

It stops without a change if something does not fit, such as firewalld or an older Docker. Updating Docker
restarts the containers of your old projects, so do that when no agent works.

## 2. Try it with a second clone

An old and a new project cannot use the same folder, name or port. Commit and push your work, then clone
it once more, and use another branch there:

    hm init ~/ws/app-try --repo https://github.com/you/app --ports 8080:3000 --memory 8g
    hm window app-try

- `8080:3000` makes port 3000 of the project port 8080 on this machine, as 3000 belongs to `app`.
- The memory cap keeps the new project from taking memory that your old ones need.
- Accounts are new as well: sign in once more. All new projects share that. Your logins in the old setup stay as they are.

These are worth a look:

    hm enter app-try -- git fetch
    hm enter app-try -- docker compose up -d
    hm restart app-try
    hm setup --check

Services in a project are now at `localhost`, for example `localhost:5432`. In 0.2 that was `docker:5432`.

## 3. Export the databases

They are in the private Docker of the old project, and **do not move**. This only reads them. Find the
container, here `DB`, with `hm enter app -- docker ps`. Postgres:

    hm enter app -- docker exec DB sh -c 'pg_dumpall -U "${POSTGRES_USER:-postgres}"' > ~/app-db.sql
    tail -n 5 ~/app-db.sql

MySQL:

    hm enter app -- docker exec DB sh -c \
      'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysqldump -uroot --all-databases --single-transaction --routines --events' > ~/app-db.sql
    tail -n 5 ~/app-db.sql

For MariaDB, use `MARIADB_ROOT_PASSWORD` and `mariadb-dump` instead.

The end of the file must say `PostgreSQL database cluster dump complete` or `Dump completed`. If it does
not, the copy is not complete. The file holds all your data, so keep it private.

Anything else in a volume, here `VOLUME`: stop what writes to it, copy it, and start that again:

    hm enter app -- docker run --rm -v VOLUME:/from:ro debian:13-slim tar -C /from -cf - . > ~/app-VOLUME.tar

## 4. Move the project

    hm update app

It shows what comes along, what does not, and what works in the project right now. Then it asks. The old
project stops, and the new one starts in the same folder, with the same name and ports.

| | |
|---|---|
| Your code | Stays where it is |
| Image, extra packages, ports | Come along. A range of ports or a UDP port does not, and `hm` says so |
| Memory caps | Come along. The cap of the project and that of its Docker are added up, because both are one container now |
| Git logins, commit name and email | Come along |
| Settings, API keys and conversations of Claude, Qwen and Antigravity | Come along, those of all projects |
| Claude's notes about the project | Come along |
| **Sign-ins** of Claude, Qwen and Antigravity | **Do not.** Sign in once in the new setup. A sign-in is renewed while it is used, so a copy would log out the old projects |
| **Databases, images, containers** in its private Docker | **Do not.** See step 3 |
| Programs and files in the container, outside of the project folder | Do not |

- What the new setup has already is not replaced. A conversation that only got longer in the old setup is
  the exception: the longer one counts. Where both sides differ, the new one stays, `hm` names the file, and
  puts the old one into `~/.local/share/harness-manager/from-0.2`.
- Files that a container wrote into the project folder, such as `./pgdata`, belong to a user that the new
  side does not have. `hm` lists them. They stay, but the new project cannot open them. Use the export.
- An old Antigravity conversation may not go on after the move. That was not tried with a real account.
- Is something working in the project? With `--yes`, `hm` then refuses, unless you add `--stop-running`.
- A port that was open to your network stays so. With ufw on, allow it: `sudo ufw allow 3000/tcp`. In 0.2,
  Docker went around ufw.

If a step fails, or you press Ctrl-C, the old project starts again as before. If `hm` itself was cut off, by a
power cut for example, run `hm update app` again: it finishes the rest. Or `hm up app`: then it stays old.

Then sign in and look around:

    hm run app claude
    hm window app

Start the database, and put the export into it. Postgres:

    hm enter app -- docker exec -i DB sh -c 'psql -U "${POSTGRES_USER:-postgres}" -d postgres' < ~/app-db.sql

It may say that a role or database already exists. That is normal. MySQL:

    hm enter app -- docker exec -i DB sh -c 'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysql -uroot' < ~/app-db.sql

For MariaDB, use `MARIADB_ROOT_PASSWORD` and `mariadb` instead. For a volume, start its container once so that
the volume exists, stop it, and fill the volume:

    hm enter app -- docker run --rm -i -v VOLUME:/to debian:13-slim tar -C /to -xf - < ~/app-VOLUME.tar

To try all this first, do it with `app-try` in place of `app` in the commands that import.

## 5. If something is wrong: take it back

    hm update --undo app

The new project stops, and the old one starts again, with the databases, logins and settings that it had.
Your code is the same folder, so changes to it stay.

- What you changed in the new project's databases, settings, Git logins and conversations does not go back
  with it. It is kept: `hm update app` brings you to it again.
- After a second `hm update app`, conversations from the old setup come along again. Its settings, Git logins
  and databases do not: the new project goes on as you left it.
- With an older Docker on Ubuntu, such as 28.0.4, the old private Docker does not start again after it was stopped.
  `hm` sees that and makes its container again, which takes about half a minute. Databases, images and logins are in volumes and stay.

`hm` never runs both sides of a project at once. If you start the old one by hand, the new one does not start, and `hm` says what to do.

`hm rm app` removes only the new one. The old one is then under "Old setup" again, and `hm up app` starts it.

## Your old projects

They keep the commands of 0.2: `hm up`, `down`, `run`, `enter`, `auth`, `acp`, `accounts`, `config` and
`build`. Commands that only 0.3 has, such as `hm window` or `hm port`, say what to use instead.
An editor keeps its settings, before and after a move: `hm acp app claude` finds the right side.

**Do not run `docker volume prune -a`.** It has nothing to do with hm, but it deletes the volumes of every old
project that has no container at that moment, for example after `hm down`: its databases and logins.
`docker system prune` and `docker container prune` remove the stopped containers of projects that moved.

The old containers, images and volumes take disk space. A later version will be able to remove them, after
showing you everything and asking.

## Turning the new setup off

First take the projects back that you moved: `hm update --undo app`. Then:

    hm setup --undo

This stops the new projects and hm's Docker service. Their data stays, and `hm setup` brings them back.
What is only in a new project, such as a commit that was not pushed or a database, is out of reach until then.

To have hm 0.2 again as well:

    curl -fsSL https://raw.githubusercontent.com/B00M3000/harness-manager/main/install.sh | HM_INSTALL_VERSION=0.2.2 bash

This is refused while the new setup is on, because 0.2 does not have files that your new projects start with.

## If something goes wrong

- `hm setup --check` names problems of this machine and of the new projects, and what to do. It also names a
  move that was cut off.
- `hm setup` can be run again at any time. If hm's Docker service does not start, it takes back what it
  changed.
- An old project does not react to `hm`? The scripts of 0.2 are in the package. This is the same `hm` that you had:
  `/usr/share/harness-manager/v02/hm enter app`. Do not start a project with it that has moved.
