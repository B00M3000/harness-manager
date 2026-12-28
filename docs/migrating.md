# From hm 0.2 to 0.3

In 0.3 a project works differently inside: it is one container that stays, with its own Docker in it.
So 0.3 runs **next to** your 0.2 projects, in a Docker service of its own. One `hm` command works for both.

- Installing 0.3 and running `hm setup` changes nothing in your 0.2 projects. They keep running, with
  the same containers, databases and logins.
- The Docker that your machine has does not change or restart. Containers that are not from hm stay too.
- Nothing old is deleted.

`hm ls` shows both kinds. The old ones are under "Old setup (0.2)":

    NAME      STATE    AGENTS  PORTS      MEMORY  FOLDER
    app-try   running  -       8080:3000  8 GB    ~/ws/app-try

    Old setup (0.2)
    NAME      STATE    PORTS  FOLDER
    app       running  3000   ~/ws/app

`app` below is the name of your project.

## 1. Set up

    hm setup

It shows everything that it would add, and asks first. It needs `sudo`, Docker 28 or newer, and
about 15 GB of free disk space. New projects and their images come on top of that.

It stops without a change if something does not fit, such as firewalld or an older Docker. Updating Docker
restarts the containers of your old projects, so do that when no agent works.

## 2. Try it with a second clone

An old and a new project cannot use the same folder, name or port. Commit and push your work, then clone
it once more:

    hm init ~/ws/app-try --repo https://github.com/you/app --ports 8080:3000 --memory 8g
    hm window app-try

- `8080:3000` makes port 3000 of the project port 8080 on this machine, as 3000 belongs to `app`.
- The memory cap keeps the new project from taking memory that your old ones need.
- Accounts are new as well: log in once more. Your logins in the old setup stay as they are.

Give it a day of real work. These are worth a look:

    hm enter app-try -- git fetch
    hm enter app-try -- docker compose up -d
    hm restart app-try
    hm setup --check

Services in a project are now at `localhost`, for example `localhost:5432`. In 0.2 that was `docker:5432`.

## 3. Copy a database, if you want to try with your data

This only reads the old one. Find its container, here `DB`, with `hm enter app -- docker ps`. Postgres:

    hm enter app -- docker exec DB sh -c 'pg_dumpall -U "${POSTGRES_USER:-postgres}"' > ~/app-db.sql
    tail -n 5 ~/app-db.sql

MySQL:

    hm enter app -- docker exec DB sh -c \
      'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysqldump -uroot --all-databases --single-transaction --routines --events' > ~/app-db.sql
    tail -n 5 ~/app-db.sql

For MariaDB, use `MARIADB_ROOT_PASSWORD` and `mariadb-dump` instead.

The end of the file must say `PostgreSQL database cluster dump complete` or `Dump completed`. If it does
not, the copy is not complete. The file holds all your data, so keep it private.

Start the database in the new project, then put the copy into it. Postgres:

    hm enter app-try -- docker exec -i DB sh -c 'psql -U "${POSTGRES_USER:-postgres}" -d postgres' < ~/app-db.sql

It may say that a role or database already exists. That is normal. MySQL:

    hm enter app-try -- docker exec -i DB sh -c 'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysql -uroot' < ~/app-db.sql

For MariaDB, use `MARIADB_ROOT_PASSWORD` and `mariadb` instead.

Anything else in a volume, here `VOLUME`: stop what writes to it in the old project, copy it, and start that
again. In the new project, start its container once so that the volume exists, stop it, and fill the volume:

    hm enter app -- docker run --rm -v VOLUME:/from:ro debian:13-slim tar -C /from -cf - . > ~/app-VOLUME.tar
    hm enter app-try -- docker run --rm -i -v VOLUME:/to debian:13-slim tar -C /to -xf - < ~/app-VOLUME.tar

## Your old projects

They keep the commands of 0.2: `hm up`, `down`, `run`, `enter`, `auth`, `acp`, `accounts`, `config` and
`build`. Commands that only 0.3 has, such as `hm window` or `hm port`, say what to use instead.

This version cannot move an old project into the new setup yet, and cannot copy your old logins. Both are
planned: a project at a time, only when you ask for it, and with a way back.

**Do not run `docker volume prune -a`.** It has nothing to do with hm, but it deletes the volumes of every old
project that has no container at that moment, for example after `hm down`: its databases and logins.

## Going back

Old projects need nothing: they never moved. To turn the new setup off:

    hm setup --undo

This stops the new projects and hm's Docker service. Their data stays, and `hm setup` brings them back.
What is only in a new project, such as a commit that was not pushed or a database, is out of reach until then.

To have hm 0.2 again as well:

    curl -fsSL https://raw.githubusercontent.com/B00M3000/harness-manager/main/install.sh | HM_INSTALL_VERSION=0.2.2 bash

This is refused while the new setup is on, because 0.2 does not have files that your new projects start with.

## If something goes wrong

- `hm setup --check` names problems of this machine and of the new projects, and what to do.
- `hm setup` can be run again at any time. If hm's Docker service does not start, it takes back what it
  changed.
- An old project does not react to `hm`? The scripts of 0.2 are in the package. This is the same `hm` that you had:
  `/usr/share/harness-manager/v02/hm enter app`
