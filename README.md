# The asvz bot

This repo contains a script to automatically enroll to ASVZ lessons.

## Features

- Enroll to lesson
  - based on lesson ID (for lessons visited once)
  - based on sport ID, day, time, trainer, level, facility (for lessons visited periodically)
- Enroll to lesson that is already full
- Login as a member of
  - ETH
  - UZH
  - ZHAW
  - PHZH
  - ASVZ
- Save your credentials locally and reuse them on the next run
- Note:
  UZH, ZHAW and PHZH use SWITCH edu-ID as login (*email* + password).
  ETH uses own login (*nethz* + password).
  ASVZ uses own login (*ASVZ-ID* + password).

## Local Python setup

A local virtual environment is only needed if you run the bot directly from
source. The Docker/NAS workflow and the maintenance scripts
(`scripts/prune_lessons.py`, `scripts/add_lesson.py`) only use the Python
standard library, so a local `.venv` is optional.

If you do want to run from source:

```bash
python3 -m venv .venv
# Windows: .venv\Scripts\activate
source .venv/bin/activate
python -m pip install -r src/requirements.txt
```

## Add a single lesson

From the repository folder:

```bash
./lesson.sh 797114
```

`lesson.sh` does everything:

1. creates `env-files/single-lesson-<ID>.env` and adds the service to
   `docker-compose.yaml`,
2. commits and pushes the change,
3. optionally triggers the deploy script on the NAS via SSH.

For instant deploys, create `.nas-deploy.env` in the repository root (it is
gitignored):

```dotenv
ASVZ_NAS_SSH=your_admin_user@100.71.153.119
ASVZ_NAS_REPO=/volume1/docker/asvz_bot
```

Without that file the command still commits and pushes; the NAS Task Scheduler
will pick up the change on its next run. Use
`./lesson.sh <ID> --no-push --no-deploy` to only update files locally.

## Run locally from source

### Prerequisites

- [Python 3](https://www.python.org/downloads/)
- [Firefox](https://www.firefox.com/en-US/browsers/desktop/)

### Examples

Enroll by lesson ID and save credentials (locally in `.asvz-bot.json`)

```bash
python src/asvz_bot.py --organisation "ETH" --username "your_username" --save-credentials lesson 196346
```

Enroll by lesson ID and use saved credentials

```bash
python src/asvz_bot.py lesson 196346
```

Enroll by lesson attributes and use saved credentials

```bash
python src/asvz_bot.py training \
  --weekday "Mo" \
  --start-time "18:15" \
  --trainer "Karin Hollenstein" \
  --level "Fortgeschrittene" \
  --facility "Sport Center Hönggerberg" \
  45743
```

## Docker

1. Install docker and docker compose (usually included) as explained on the official docker [website](https://docs.docker.com/engine/install/).
2. Create `env-files/credentials.env` with your login credentials (this file is gitignored):
   ```dotenv
   ASVZ_ORGANIZATION=ETH
   ASVZ_USERNAME=your_username
   ASVZ_PASSWORD=your_password
   ```
3. Configure the event/lesson parameters in the corresponding env file under `env-files/`. The service definitions in `docker-compose.yaml` combine `credentials.env` with the lesson-specific env file.
4. Build the image and start the services from the repository's base directory:
   ```bash
   docker compose up --build -d
   ```

Multiple recurring events and single lessons are supported by adding a new env
file under `env-files/` and a matching service in `docker-compose.yaml` (or use
`./lesson.sh`).

## Automatic updates on Synology NAS

`scripts/deploy.sh` runs **on the NAS** and is responsible for pulling the latest
changes, rebuilding the image, starting new services and skipping one-shot
lesson containers that already completed successfully. Failed one-shot
containers are retried up to 3 times (override with `ASVZ_DEPLOY_MAX_RETRIES`).

The DSM web interface on port 5000 is not an SSH endpoint. To use SSH, enable
it in DSM under **Control Panel → Terminal & SNMP → Enable SSH service** (port
22), then connect with an administrator account:
`ssh <admin-user>@<nas-ip>`.

1. Install the Container Manager package and Git (e.g. the Git Server package).
2. Clone the repository on the NAS, e.g. to `/volume1/docker/asvz_bot`, and
   create `env-files/credentials.env` once on the NAS (same content as above,
   then `chmod 600 env-files/credentials.env`).
   - If the NAS already has old untracked `.env` files in `env-files/`, move
     them aside before pulling this change for the first time: the lesson
     configs are tracked in git, so Git will refuse to overwrite untracked files.
3. Test the script manually. Docker access requires root, so use `sudo`:
   ```bash
   sudo /bin/sh /volume1/docker/asvz_bot/scripts/deploy.sh
   ```
   If you want `lesson.sh` to trigger remote deploys over SSH without a
   password prompt, allow passwordless sudo for this exact script (replace
   `Lazywave` with your NAS username):
   ```bash
   sudo visudo
   # add at the end:
   Lazywave ALL=(root) NOPASSWD: /bin/sh /volume1/docker/asvz_bot/scripts/deploy.sh
   ```
4. Open **Control Panel → Task Scheduler → Create → Scheduled Task →
   User-defined script**.
   - **General**: give it a name (e.g. `asvz-bot deploy`), choose user `root`.
   - **Schedule**: choose an interval (e.g. every 10–15 minutes), or daily if
     you only want to check once a day.
   - **Task Settings**: add the command below (adjust the repository path if
     needed):
     ```sh
     /bin/sh /volume1/docker/asvz_bot/scripts/deploy.sh >> /volume1/docker/asvz_bot/deploy.log 2>&1
     ```
   - Enable the task and save. Check `deploy.log` for the first runs. If the
     task does not appear to run, verify that the task is enabled, its user is
     `root`, and the path uses `asvz_bot`.
   - `deploy.sh` writes a timestamp at the start of each run and rotates
     `deploy.log` to `deploy.log.1` once it exceeds 1 MiB (override with
     `ASVZ_DEPLOY_LOG_MAX_BYTES`), so the log stays bounded.

If you prefer not to run Git on the NAS, sync this folder with Synology Drive
and run the task with `ASVZ_SKIP_GIT=1` in front of the command.

### Recurring lessons and cancellations

Recurring training containers no longer crash when a lesson is cancelled. If
the next occurrence cannot be found or the lesson page is unavailable, the bot
logs the error and retries later instead of exiting. The retry interval defaults
to 6 hours and can be configured with `ASVZ_RECURRING_RETRY_MINUTES`.

### Prune old single lessons

`scripts/prune_lessons.py` checks the lesson date of every configured
single-lesson service and removes lessons that have already taken place (env
file, Compose service, and any leftover container). Run it locally before
pushing:

```bash
python scripts/prune_lessons.py --dry-run
python scripts/prune_lessons.py
```
