## Changes in this fork
* Added a few usability features (support for recurrent lessons, enrollment pre-checks, more logging)
* Use Firefox bot instead of Chrome/Chromium

(Only tested for ETHZ login)

## :warning: **asvz bot is no longer maintained**

This repository has been archived on Dec 18th, 2023.

The ASVZ IT department has kindly asked me to discontinue this project in compliance with their [Fair Play Rules](https://asvz.ch/59666-willkommen-im-asvz#details1-fold-5492-0).

# The asvz bot

This repo contains a script to automatically enroll to ASVZ lessons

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
  ETH uses own login (*nethz* + password)
  ASVZ uses own login (*ASVZ-ID* + password)

## Run

### Prerequisites

You need to install the following:

- [Python 3](https://www.python.org/downloads/)
- [Firefox](https://www.firefox.com/en-US/browsers/desktop/)

### First time

```bash
cd src
python3 -m pip install virtualenv
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r requirements.txt
python3 asvz_bot.py -h
```

### After the first time

```bash
cd src
source .venv/bin/activate
python3 asvz_bot.py -h
```

### Examples

Enroll by lesson ID and save credentials (locally in `.asvz-bot.json`)

```bash
python3 asvz_bot.py --organisation "ETH" --username "flbuetle" --save-credentials lesson 196346
```

Enroll by lesson ID and use saved credentials

```bash
python3 asvz_bot.py lesson 196346
```

Enroll by lesson attributes and use saved credentials

```bash
python3 asvz_bot.py training \
  --weekday "Mo" \
  --start-time "18:15" \
  --trainer "Karin Hollenstein" \
  --level "Fortgeschrittene" \
  --facility "Sport Center Hönggerberg" \
  45743
```

## Docker

In order to run the script using docker, follow these steps:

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

Multiple recurring events and single lessons are supported by adding a new env file under `env-files/` and a matching service in `docker-compose.yaml`.

## Automatic updates on Synology NAS

`scripts/deploy.sh` pulls the latest changes, rebuilds the image, starts new
services and skips one-shot lesson containers that already completed
successfully. Set up DSM to run it periodically:

1. Install the Container Manager package (and Git if the NAS should pull the
   repository itself).
2. Clone the repository on the NAS, e.g. to `/volume1/docker/asvz-bot`, and
   create `env-files/credentials.env` once on the NAS (same content as above,
   then `chmod 600 env-files/credentials.env`).
   - If the NAS already has old untracked `.env` files in `env-files/`, move
     them aside before pulling this change for the first time: the lesson configs
     are now tracked in git, so Git will refuse to overwrite untracked files.
3. Test the script manually from an SSH session:
   ```bash
   /bin/sh /volume1/docker/asvz-bot/scripts/deploy.sh
   ```
4. Open **Control Panel → Task Scheduler → Create → Scheduled Task →
   User-defined script**.
   - **General**: give it a name (e.g. `asvz-bot deploy`), choose user `root`.
   - **Schedule**: choose an interval (e.g. every 10–15 minutes), or daily if
     you only want to check once a day.
   - **Task Settings**: add the command below (adjust the repository path if
     needed):
     ```sh
     /bin/sh /volume1/docker/asvz-bot/scripts/deploy.sh >> /volume1/docker/asvz-bot/deploy.log 2>&1
     ```
   - Enable the task and save. Check `deploy.log` for the first runs.

Committing a new `single-lesson-<ID>.env` and its service entry to git is then
enough for the NAS to pick it up on the next scheduled run. Completed lessons
are skipped; failed one-shot containers are retried up to 3 times (override
with `ASVZ_DEPLOY_MAX_RETRIES`).

## Make commands
You can also use make commands. Get an overview of the commands with `make help`
