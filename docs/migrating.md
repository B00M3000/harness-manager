# From hm 0.2 to 0.3

In 0.3 a project works differently inside: it is one container that stays, with its own Docker in it.
So 0.3 runs **next to** your 0.2 projects, in a Docker service of its own. One `hm` command works for both.
You try 0.3 with a second clone. Then you move one project at a time, whenever you want, and can take each one back.

- Installing 0.3 and running `hm setup` changes nothing in your 0.2 projects. They keep running, with
  the same containers, databases and logins.
- The next command that you give for one of them, such as `hm enter app`, brings what is new in the newest 0.2 into it. It stays the
  same container, and nothing in it restarts. See [your old projects](#your-old-projects).
- Only `hm update app` stops an old project: that one, and only after you said yes.
- The Docker that your machine has does not change or restart. Containers that are not from hm stay too.
- Nothing old is deleted, also not after a move.

`hm ls` shows both kinds. The old ones are under "Old setup (0.2)":

    PROJECT  STATE              DOCKER  VERSION  FOLDER
    app-try  running (2 hours)  ready   0.3.0    ~/ws/app-try

    Old setup (0.2), move with hm update PROJECT
    PROJECT  STATE              DOCKER  VERSION  FOLDER
    app      running (3 weeks)  ready   0.2.2    ~/ws/app

VERSION is the version of `hm` that a project has. An update of `hm` does not change it.

`app` below is the name of your project. In a `hm ls` from before 0.2.4 it is `hm-app`, with `hm-app-docker`
beside it: leave out `hm-` and `-docker`.

## Checklist

There is no deadline between these steps. Stop anywhere: what you have then keeps working.

1. [ ] The trial version is installed, and `hm --version` says `0.3.0` or higher.
2. [ ] `hm setup`, then `hm setup --check` names no problem.
3. [ ] A second clone works as `app-try`: each of your tools finishes a real task, also in your editor.
4. [ ] In it, `git fetch`, a push to a branch, and `docker compose up` work.
5. [ ] `hm window app-try` is as you left it after the connection dropped.
6. [ ] Your old projects behaved normally for some days.
7. [ ] One restart of the machine, when no agent works. Then both kinds are back. If `hm run app -- docker ps`
   fails, this repairs it: `hm down app`, then `hm up app`. It ends everything in `app`, and programs that you
   installed by hand in its container are gone. Code, databases and logins stay.
8. [ ] No agent works in `app`. What writes to its databases is stopped, they are exported, and the ends of the files are right.
9. [ ] Right after that: `hm update app`.
10. [ ] Signed in once more, databases imported, the same number of rows on both sides, and `app` works.
11. [ ] The next project, from step 8.

Until all is well: do not run `docker volume prune -a`, see below.

## 1. Install the trial version and set up

0.3 comes out as a trial version first, for Ubuntu 24.04 and 26.04, and Fedora 44 and 45.
The trial is called `v0.3.0`, and the normal version after it gets a new number. The normal installer and `hm update` do not offer the trial, so name its number:

    curl -fsSL https://raw.githubusercontent.com/B00M3000/harness-manager/v0.3.0/install.sh | HM_INSTALL_VERSION=0.3.0 bash
    hm --version

It must say `0.3.0`. **Run `hm setup` only then:** the `hm setup` and `hm init` of 0.2 know nothing about the new setup.
`hm update` does not find later trial versions either. For the next one, run the same command with its number, in both places.
The [releases page](https://github.com/B00M3000/harness-manager/releases) lists them as pre-releases.

The package also has the scripts of the newest 0.2, and they do the work for your old projects.
`/usr/share/harness-manager/v02/hm version` says which one that is. If yours were
made with an older one, `hm up` may say that the image is older. You can ignore that: `hm build` and then `hm up` bring them up to
date, and that makes their containers again. If you have a newer 0.2 than the package knows, it is not installed.

    hm setup

It shows everything that it would add, and asks first. It needs `sudo`, Docker 28 or newer, and
about 15 GB of free disk space. New projects and their images come on top of that.

It stops without a change if something does not fit, such as an older Docker. Updating Docker
restarts the containers of your old projects, so do that when no agent works.

On Fedora, it also stops if firewalld has direct rules, or `FirewallBackend=iptables` in `/etc/firewalld/firewalld.conf`. A
reload of firewalld would then remove the rules that keep new projects apart, until `hm` puts them back. Rich rules and policies do the same as direct rules
and are fine. SELinux and firewalld stay on. `hm` adds one zone to firewalld and does not reload it, so your old projects and your rules do not notice.

**New projects do not reach services of this machine**, such as a database, while firewalld (Fedora) or `ufw` (Ubuntu) is on. Your
old projects do on Fedora, so look at this before you move one. This opens port 5432 for all new projects, and not for your network:

    sudo firewall-cmd --permanent --zone=hm-projects --add-port=5432/tcp && sudo firewall-cmd --reload

The reload drops firewall rules that you have not saved. Without a firewall, both your network and new projects reach every
service that does not listen on `localhost` only.

## 2. Try it with a second clone

An old and a new project cannot use the same folder, name or port. Commit and push your work, then clone
it once more, and use another branch there:

    hm init ~/ws/app-try --repo https://github.com/you/app --ports 8080:3000 --memory 8g
    hm window app-try

- Does `app` have its own image or extra packages? Then add `--image` and `--packages`. `hm setup` prints the command with those
  of your first old project filled in, and `hm init ~/ws/app` prints it for `app`.
- `8080:3000` makes port 3000 of the project port 8080 on this machine, as 3000 belongs to `app`.
- The memory cap keeps the new project from taking memory that your old ones need.
- A clone has no files that Git ignores, such as `.env`. Copy what `app` needs: `cp ~/ws/app/.env ~/ws/app-try/`. Then change
  `docker:5432` in it to `localhost:5432`, and so for each service.
- Accounts are new as well: sign in once more. All new projects share that. Your logins in the old setup stay as they are.
- **Claude's MCP servers, hooks and permission rules** are not in the new accounts. If you sign in here first, they also do not become active when you
  move `app` later: `.claude.json` and `settings.json` are then on both sides, and the new ones stay. The old ones are kept, and the move says where. Copy
  what you miss from them into the new files. Do not copy the whole `.claude.json`: it also says who is signed in.

These are worth a look:

    hm run app-try -- git fetch
    hm run app-try -- docker compose up -d
    hm stop app-try
    hm run app-try claude
    hm setup --check

Services in a project are now at `localhost`, for example `localhost:5432`. In 0.2 that was `docker:5432`.

A container that runs as root, in the Docker of a new project, writes files into the project folder that are not yours.
In 0.2 they were. `hm run app-try -- sudo chown -R dev: FILE` makes them yours, and `user: "1000"` in the compose file avoids it.

Ubuntu may restart `hm-docker` by itself after an update of Docker or its libraries. Agents go on, and the ports of
new projects are closed for some seconds.

## 3. Export the databases

They are in the private Docker of the old project, and **do not move**. Do this right before the move: what is written to a
database after its export stays in the old one. So stop what writes first, here `WEB` and `WORKER`, and leave
the databases on:

    hm run app -- docker compose ps
    hm run app -- docker compose stop WEB WORKER

The files hold all your data. This makes new ones readable for you only, until you close the terminal:

    umask 077

Find the container, here `DB`, with `hm run app -- docker ps`. The exports only read. Postgres:

    hm run app -- docker exec DB sh -c 'pg_dumpall -U "${POSTGRES_USER:-postgres}"' > ~/app-postgres.sql
    tail -n 5 ~/app-postgres.sql

MySQL:

    hm run app -- docker exec DB sh -c \
      'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysqldump -h 127.0.0.1 -uroot --all-databases --single-transaction --routines --events' > ~/app-mysql.sql
    tail -n 5 ~/app-mysql.sql

For MariaDB, use `MARIADB_ROOT_PASSWORD` and `mariadb-dump` instead. `-h 127.0.0.1` is there because the client in some MySQL images
looks for the server in the wrong place. If root is refused with it, try without.

The end of the file must say `PostgreSQL database cluster dump complete` or `Dump completed`. If it does
not, the copy is not complete. Also note how many rows a table or two have, to compare them later:

    hm run app -- docker exec DB sh -c 'psql -U "${POSTGRES_USER:-postgres}" -d DATABASE -c "select count(*) from TABLE"'

Anything else in a volume, here `VOLUME`: stop what writes to it, and copy it:

    hm run app -- docker run --rm -v VOLUME:/from:ro debian:13-slim tar -C /from -cf - . > ~/app-VOLUME.tar

Do not start `WEB` and `WORKER` again. Go on with the move.

These commands were tried with small databases of Postgres 17, MySQL 8 and MariaDB 11. The old databases stay in any case.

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
| Conversations of `acpx` workers, and your settings for `acpx` | Come along |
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
- Is something working in the project? With `--yes`, `hm` then refuses, unless you add `--stop-running`. It downloads what
  is missing before it stops anything, and asks again if something was started meanwhile.
- The accounts of all old projects are copied, and need twice their size in your home folder for a moment. `hm` looks first.
- A project that is called `tools` cannot move, because `hm update tools` updates the coding tools. It stays in the old
  setup and works there as before. The same is true for other names that 0.3 needs for itself. `hm` says so.
- A port that was open to your network stays so. With ufw on, allow it: `sudo ufw allow 3000/tcp`. On Fedora:
  `sudo firewall-cmd --add-port=3000/tcp`, and again with `--permanent`. In 0.2, Docker went around both.

If a step fails, you press Ctrl-C, or your connection is lost, the old project starts again as before. If `hm` itself was cut off, by a
power cut for example, run `hm update app` again: it finishes the rest. Or `hm up app`: then it stays old.

Then sign in and look around:

    hm run app claude
    hm window app

Start **only** the database, here the service `db` of your compose file. If your app started too, it could make its own
tables before the import, and then both get mixed:

    hm run app -- docker compose up -d db

Its first start runs the server twice. Wait until `hm run app -- docker compose logs db` says for the second time that it is
ready for connections. Then put the export into it. Postgres:

    hm run app -- docker exec -i DB sh -c 'psql -q -U "${POSTGRES_USER:-postgres}" -d postgres' < ~/app-postgres.sql

It may say that a **role** or a **database** already exists. That is normal. It is not normal if a **relation** already exists, or if
it names a **duplicate key**: then the database was not empty. If nothing in the new project is worth keeping yet,
`hm run app -- docker compose down -v` deletes its volumes, and you start this step again. **Never run that while `hm ls` shows
`app` under "Old setup":** it would delete the old databases. MySQL:

    hm run app -- docker exec -i DB sh -c 'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysql -h 127.0.0.1 -uroot' < ~/app-mysql.sql

For MariaDB, use `MARIADB_ROOT_PASSWORD` and `mariadb` instead. Users and passwords come along too: restart the database once.

For a volume, start its container once so that the volume exists, and stop it. This empties the volume and fills it:

    hm run app -- docker run --rm -i -v VOLUME:/to debian:13-slim sh -c 'find /to -mindepth 1 -delete && tar -C /to -xf -' < ~/app-VOLUME.tar

Then count the rows as before the move, and start the rest: `hm run app -- docker compose up -d`. When all is well, delete
the files: `rm ~/app-*.sql ~/app-*.tar`.

To try all this first, do it with `app-try` in place of `app` in the commands that import.

## 5. If something is wrong: take it back

    hm update --undo app

Before it asks, `hm` looks whether the old databases, logins and settings are still there, and says what is gone.

The new project stops, and the old one starts again, with the databases, logins and settings that it had.
Your code is the same folder, so changes to it stay.

- What you changed in the new project's databases, settings, Git logins and conversations does not go back
  with it. It is kept: `hm update app` brings you to it again.
- After a second `hm update app`, conversations from the old setup come along again. Its settings, Git logins
  and databases do not: the new project goes on as you left it.
- With an older Docker on Ubuntu, such as 28.0.4, the old private Docker does not start again after it was stopped.
  `hm` sees that and makes only that container again, which takes about half a minute. Databases, images and logins are in volumes and stay.
- Files that a container of the new project wrote as root are not yours, so nothing in the old one can change them. `hm` names
  them before it asks. Make them yours first: `hm run app -- sudo chown -R dev: FILE`.
- In its private Docker, only containers with a restart policy start again. For the others: `hm run app -- docker compose up -d`.
  The same is true after a move that failed, and after `hm down` and `hm up`.
- If the old containers do not start any more, for example after `docker network prune`: `hm down app`, then `hm up app`. That
  makes them again. Databases, images and logins stay. Programs that you installed by hand in the container are lost.

`hm` never runs both sides of a project at once. If you start the old one by hand, the new one does not start, and `hm` says what to do.

`hm rm app` removes only the new one, with every database and login that it got since the move. The old one is then under "Old setup" again, and `hm up app` starts it.

## Your old projects

They keep the commands of 0.2: `hm up`, `down`, `run`, `enter`, `auth`, `acp`, `accounts`, `config` and
`build`. Some of 0.3 work for them too: `hm run app -- COMMAND`, `hm git app github`, `hm ls app`, and `hm window app`, which
opens a shell that ends with your terminal, as 0.2 has no windows that keep running. For the others, `hm set`, `hm stop`
and `hm rm`, `hm` says what to do instead.

To change the settings of an old project, edit `~/.config/harness-manager/app.env`, then run `hm up app`. **Its container is
made again then:** what runs in it ends, and programs that you installed by hand are lost. Code, logins and databases stay.
If the project is running, `hm up` asks first. Say no, and everything goes on with the old settings. It can ask only in a
terminal: in a script it restarts at once. `hm down app` ends and removes the same, and does not ask.

**What is new in 0.2 comes into them without a restart**, also into one that 0.2.2 made: `acpx`, `hm-msg` for messages between Claude Code
sessions, new models for Qwen Code, Git logins made with `gh`, `gt` or `fj`, and the instructions for the agents. `hm up`, `run`,
`enter` and `acp` bring it when it is missing. The first time takes some seconds, and downloads about 13 MB from npm, once for all projects.

- Agents that run go on with what they started with. New ones get the new things.
- `hm` checks each of them in the project, and takes out again what does not work there. Then it says so.
- Without network, `acpx` is missing at first. `hm update` tries again, for all old projects that run. If a newer `hm` is there, it offers
  that first, and the install brings nothing into projects: run `hm update` once more after it.
- After `hm down` and `hm up` it comes again by itself. `hm ls` goes on showing the version that made the project.
- Newer coding tools do not come this way. They need `hm build` and `hm up`, which make the container again.

A project from before 0.2.6 can have only 2048 processes and threads, and then programs fail with "Resource temporarily unavailable".
`hm enter app` raises that to 16384, and so does `hm up app`. That one also asks for a restart if the settings of the project have changed or its image
was built again, by `hm build` or the `hm init` of 0.2, also for another project. If you say no, the project goes on and still gets the higher limit.

An old project cannot be your home folder or `/` any more. One that runs there goes on until you stop it, and `hm up` says how
to move it with its logins. If it then names `hm init`, use the `hm init` of 0.2: `/usr/share/harness-manager/v02/hm init FOLDER --name app`.

An editor keeps its settings, before and after a move: `hm acp app claude` finds the right side.

**Do not run `docker volume prune -a`.** It has nothing to do with hm, but it deletes the volumes of every old
project that has no container at that moment, for example after `hm down`: its databases and logins.
`docker system prune`, `docker container prune` and `docker network prune` remove the stopped containers or the networks of
projects that moved. You can still go back then, but not to programs that you installed by hand in the container.

The old containers, images and volumes take disk space. A later version will be able to remove them, after
showing you everything and asking.

## Turning the new setup off

First take the projects back that you moved: `hm update --undo app`. Then:

    hm setup --undo

This stops the new projects and hm's Docker service. Their data stays, and `hm setup` brings them back. A project that you moved can
also go back to the old setup then: `hm update --undo app`.
What is only in a new project, such as a commit that was not pushed or a database, is out of reach until then.

To have hm 0.2 again as well:

    curl -fsSL https://raw.githubusercontent.com/B00M3000/harness-manager/main/install.sh | HM_INSTALL_VERSION=0.2.9 bash

Any other 0.2 works too. Best is the one you had, or a newer one. This is refused while the new setup is on, because 0.2 does not have files
that your new projects start with. What an old project got meanwhile stays in it.

### Remove everything of the trial

**This deletes all new projects for good:** their databases, Git logins, conversations and accounts, the Git logins
you saved with `--save`, and `from-0.2`. Your code stays in its folders, and so do your old projects. First push what you
need, take the moved projects back, and run `hm setup --undo`. Then:

    sudo rm -rf --one-file-system /var/lib/hm-docker /var/lib/harness-manager /etc/hm
    sudo userdel hm-remap
    sudo sed -i '/^hm-remap:/d' /etc/subuid /etc/subgid
    sudo rm -rf ~/.local/share/harness-manager ~/.config/harness-manager/projects

If you keep hm 0.3 installed after that, `hm setup` prepares it again.

Do not delete `~/.config/harness-manager` itself: the `.env` files in it are the settings of your old projects.

To delete only the new copy of one project that you took back: `hm update app`, `hm rm app`, then `hm up app`.

## If something goes wrong

- `hm setup --check` names problems of this machine and of the new projects, and what to do. It also names a
  move that was cut off.
- `hm setup` can be run again at any time. If hm's Docker service does not start, it takes back what it
  changed.
- An old project does not react to `hm`? The scripts of 0.2 are in the package. This is the same `hm` that you had:
  `/usr/share/harness-manager/v02/hm enter app`. Do not start a project with it that has moved.
