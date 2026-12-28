# Moving to a newer hm

`hm update` is the one command for every upgrade. It shows what is new, what it carries over
and what it does not, and asks before it changes anything. It deletes none of your old data.

    hm update --check      only look for a new version
    hm update --dry-run    show everything it would do, and change nothing
    hm update              do it
    hm update --undo       take the last change to your data back

If it is cut off, run `hm update` again. It goes on where it stopped.
You can skip versions: it does the steps in between by itself.

`app` below is the name of your project. In 0.2, `hm ls` shows `hm-app` and `hm-app-docker` for it:
leave out `hm-` and `-docker`. From 0.3.0 on, `hm ls` shows the name itself.

## 0.2.2 (or older) to 0.3.0

This is the big one. In 0.3.0 a project is one container that stays, with its own Docker inside.
Docker's settings on your machine change too, so all of its containers stop and are hidden.

| Carried over | NOT carried over |
|---|---|
| Your code: it stays where it is | Databases, volumes, images and containers in a project's private Docker |
| Logins, settings and history of Claude, Qwen and Antigravity | Agents that are running: they are stopped |
| Git logins and Git settings of each project | Packages you installed by hand in a container |
| Project settings: folder, base image, packages, ports, memory | Files in a container outside the project folder, `~/.config` and the tool logins |

Containers of your own, outside hm, are hidden as well. `hm update` lists them before it asks.
They are not deleted, and `hm update --undo` shows them again. They stay stopped then: start them
with `docker start NAME`. The names are in what `hm update --undo` prints.

Did you use 0.1.0 or 0.2.0, and log in by typing `claude`, `qwen` or `agy` in `hm enter`? That login and
its history are only in the old container, and are not carried over. Log in once more. To keep a copy
of the history, before you update: `docker cp hm-app:/home/dev/.claude ~/app-claude` (or `.qwen`, `.gemini`).

### 1. Save your databases and volumes first

Do this for every project that uses Docker, while you still have the old hm. Look at all of them, also
the stopped ones:

    hm enter app -- docker ps -a
    hm enter app -- docker volume ls

A database must run to be exported. Start a stopped one first: `hm enter app -- docker start DB`,
where `DB` is the name of its container.

Postgres:

    hm enter app -- docker exec DB sh -c 'pg_dumpall -U "${POSTGRES_USER:-postgres}"' > ~/app-db.sql
    tail -n 5 ~/app-db.sql

MySQL:

    hm enter app -- docker exec DB sh -c \
      'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysqldump -uroot --all-databases --single-transaction --routines --events' > ~/app-db.sql
    tail -n 5 ~/app-db.sql

For MariaDB, use `MARIADB_ROOT_PASSWORD` and `mariadb-dump` instead.

The end of the file must say `PostgreSQL database cluster dump complete` or `Dump completed`.
If it does not, the export is not complete: do not go on. The file holds all your data, so keep it private.

Anything else in a volume, such as MongoDB, Redis or uploaded files: stop the container that uses the
volume, here `NAME`, then copy the volume, here `VOLUME`:

    hm enter app -- docker stop NAME
    hm enter app -- docker run --rm -v VOLUME:/from:ro debian:13-slim tar -C /from -cf - . > ~/app-VOLUME.tar
    tar -tf ~/app-VOLUME.tar | tail -n 5

The last command must list files and give no error.

### 2. Finish your agents

Let them finish, then exit them. Close editors that are connected to a project.

### 3. Update

From 0.2.1, 0.2.0 or 0.1.0, which have no `hm update` yet, install once more, then update:

    curl -fsSL https://raw.githubusercontent.com/B00M3000/harness-manager/main/install.sh | bash
    hm update

From 0.2.2:

    hm update

Read what it shows before you say yes. It needs `sudo`, and about 5 GB of free disk space.
If it says that a tool is still running, finish there first, or use `hm update --stop-running`.

### 4. Start and check

Start every project. The first time takes a few minutes, because its new container is made then.
Until that is done, `hm ls` and `hm doctor` say that it has no container.

    hm start app

Then check:

    hm ls
    hm doctor
    hm enter app -- git fetch
    hm run app claude

### 5. Put your databases and volumes back

Start the database in the project again as you did before, for example with `docker compose up -d`.
Then, for Postgres:

    hm enter app -- docker exec -i DB sh -c 'psql -U "${POSTGRES_USER:-postgres}" -d postgres' < ~/app-db.sql

It may say that a role or database already exists. That is normal.

For MySQL:

    hm enter app -- docker exec -i DB sh -c 'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysql -uroot' < ~/app-db.sql

For MariaDB, use `MARIADB_ROOT_PASSWORD` and `mariadb` instead.

For a volume that you copied, start its container once so that the volume exists, then stop it and fill the volume:

    hm enter app -- docker stop NAME
    hm enter app -- docker run --rm -i -v VOLUME:/to debian:13-slim tar -C /to -xf - < ~/app-VOLUME.tar
    hm enter app -- docker start NAME

Services in a project are now at `localhost`, for example `localhost:5432`. In 0.2 that was `docker:5432`.

### Going back before anything was moved

You installed 0.3.0, but `hm update` says that something is in the way, or you answered no. Your projects
are as they were. Only install the old version again:

    curl -fsSL https://raw.githubusercontent.com/B00M3000/harness-manager/main/install.sh | HM_INSTALL_VERSION=0.2.2 bash
    hm up app

0.2.2 works with the projects of every older version, and has `hm update` for the next try.

### Going back after the move

Take the move back first. 0.2.2 cannot do that, and without it, it does not find your projects.

    hm update --undo
    curl -fsSL https://raw.githubusercontent.com/B00M3000/harness-manager/main/install.sh | HM_INSTALL_VERSION=0.2.2 bash
    hm up app

The first command gives Docker its old settings back and restarts it, so everything that runs in your
projects stops. Then your old projects are there again, with their databases. It also works when
Docker does not start any more with the new settings.

- Your code is the same in both. Changes to it stay.
- Other changes that you made to `/etc/docker/daemon.json` stay.
- Databases and other things you made with 0.3.0 are hidden, not deleted. A later `hm update` shows them again.
- You may have to log in to a tool again, because logins used since the move were renewed in 0.3.0 only.

### Going forward again

Run `hm update`. It compares both sides with how they were at the last move:

- A login, history file or setting that only 0.2 changed comes from 0.2. The one it replaces is in the backup folder.
- If only 0.3 changed it, 0.3's stays.
- If both changed it, 0.3's stays. hm lists it, and puts 0.2's version of a file in the backup folder.
- Git logins and settings of a project that 0.2 changed come from 0.2 as well. Those of 0.3 stay in the project's
  home folder, as `~/.config-before-update-DATE`.
- A project that was started in 0.3 keeps its base image. To use another one, make the project again.

### If something goes wrong

- It says what is in the way, and what to do. Then run `hm update` again.
- Copies of your old settings are in `~/.local/share/harness-manager/backup/`.
- Forgot to save a database? Go back as above, save it, and update again.
- You installed 0.2 again without `hm update --undo`, and made projects with it? Install the newest hm.
  `hm update` then offers to carry their settings over.
- The old containers and volumes stay on the disk and take space. No hm command removes them.
