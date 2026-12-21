#!/bin/sh
# Pull the latest repository state, rebuild the bot image and converge the
# docker compose services.
#
# Intended to be run periodically (e.g. from Synology Task Scheduler or cron).
# One-shot lesson containers that exited successfully are skipped, so lessons
# are not re-run on every invocation. Failed one-shot containers are retried a
# limited number of times.
set -eu

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
REPO_DIR="${ASVZ_BOT_DIR:-$(CDPATH= cd -- "$SCRIPT_DIR/.." && pwd)}"
STATE_DIR="$REPO_DIR/.deploy-state"
MAX_RETRIES="${ASVZ_DEPLOY_MAX_RETRIES:-3}"
IMAGE="asvz-bot:latest"
LOG_FILE="${ASVZ_DEPLOY_LOG:-$REPO_DIR/deploy.log}"
MAX_LOG_BYTES="${ASVZ_DEPLOY_LOG_MAX_BYTES:-1048576}"

export PATH="/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:$PATH"
cd "$REPO_DIR"

# Keep deploy.log bounded (one backup). Safe while the scheduler appends to it.
if [ -f "$LOG_FILE" ]; then
    log_size=$(wc -c < "$LOG_FILE" 2>/dev/null || echo 0)
    case "$log_size" in
        ''|*[!0-9]*) log_size=0 ;;
    esac
    if [ "$log_size" -ge "$MAX_LOG_BYTES" ]; then
        cp "$LOG_FILE" "$LOG_FILE.1" 2>/dev/null || true
        : > "$LOG_FILE" 2>/dev/null || true
    fi
fi

if ! command -v docker >/dev/null 2>&1; then
    echo "[deploy] ERROR: docker not found in PATH" >&2
    exit 1
fi

if ! docker info >/dev/null 2>&1; then
    if [ "$(id -u)" -ne 0 ] && command -v sudo >/dev/null 2>&1; then
        SCRIPT_PATH="$SCRIPT_DIR/$(basename -- "$0")"
        echo "[deploy] Docker daemon requires elevated privileges; retrying via sudo -n..."
        if sudo -n /bin/sh "$SCRIPT_PATH" "$@"; then
            exit 0
        fi
        echo "[deploy] ERROR: sudo -n failed. Either run manually with 'sudo sh $SCRIPT_PATH' or allow passwordless sudo for this script." >&2
        exit 1
    fi
    echo "[deploy] ERROR: no permission to access Docker daemon. Run as root or with sudo." >&2
    exit 1
fi

if docker compose version >/dev/null 2>&1; then
    COMPOSE="docker compose"
elif command -v docker-compose >/dev/null 2>&1; then
    COMPOSE="docker-compose"
else
    echo "[deploy] ERROR: docker compose/docker-compose not found" >&2
    exit 1
fi

if [ ! -f "$REPO_DIR/env-files/credentials.env" ]; then
    echo "[deploy] ERROR: $REPO_DIR/env-files/credentials.env is missing." >&2
    exit 1
fi

echo "[deploy] ===== Run at $(date '+%Y-%m-%d %H:%M:%S') ====="

if [ "${ASVZ_SKIP_GIT:-0}" != "1" ]; then
    if ! command -v git >/dev/null 2>&1; then
        echo "[deploy] ERROR: git not found. Install Git or set ASVZ_SKIP_GIT=1." >&2
        exit 1
    fi
    echo "[deploy] Pulling latest changes..."
    git -c safe.directory="$REPO_DIR" pull --ff-only
fi

echo "[deploy] Building image $IMAGE..."
docker build -t "$IMAGE" .

mkdir -p "$STATE_DIR"

services_to_start=""
force_recreate=""

add_service() {
    service="$1"
    cid="$2"

    if [ -n "$cid" ]; then
        container_image=$(docker inspect -f '{{.Image}}' "$cid")
        local_image=$(docker image inspect -f '{{.Id}}' "$IMAGE")
        if [ "$container_image" != "$local_image" ]; then
            force_recreate="$force_recreate $service"
            return
        fi
    fi

    services_to_start="$services_to_start $service"
}

services=$($COMPOSE config --services)

for service in $services; do
    cids=$($COMPOSE ps -a -q "$service" 2>/dev/null || true)
    cid=""

    # Compose can leave old containers named "<old-id>_<container_name>"
    # behind after an interrupted recreate. Keep only the exact-name container
    # (every service here sets container_name equal to its service name).
    for candidate in $cids; do
        actual_name=$(docker inspect -f '{{.Name}}' "$candidate" 2>/dev/null || true)
        actual_name=${actual_name#/}
        if [ "$actual_name" = "$service" ] && [ -z "$cid" ]; then
            cid="$candidate"
        else
            echo "[deploy] $service: removing unexpected/duplicate container '$actual_name'"
            docker rm -f "$candidate" >/dev/null 2>&1 || true
        fi
    done

    if [ -z "$cid" ] && docker inspect "$service" >/dev/null 2>&1; then
        echo "[deploy] $service: removing stale container with conflicting name"
        docker rm -f "$service" >/dev/null 2>&1 || true
    fi

    if [ -z "$cid" ]; then
        echo "[deploy] $service: container missing -> starting"
        rm -f "$STATE_DIR/$service.retries"
        add_service "$service" ""
        continue
    fi

    state=$(docker inspect -f '{{.State.Status}}' "$cid")
    exit_code=$(docker inspect -f '{{.State.ExitCode}}' "$cid")
    restart_policy=$(docker inspect -f '{{.HostConfig.RestartPolicy.Name}}' "$cid")

    if [ "$restart_policy" = "no" ] && [ "$state" = "exited" ]; then
        if [ "$exit_code" = "0" ]; then
            echo "[deploy] $service: completed successfully -> skipping"
            rm -f "$STATE_DIR/$service.retries"
            continue
        fi

        retries=$(cat "$STATE_DIR/$service.retries" 2>/dev/null || echo 0)
        case "$retries" in
            ''|*[!0-9]*) retries=0 ;;
        esac
        if [ "$retries" -ge "$MAX_RETRIES" ]; then
            echo "[deploy] $service: exited with $exit_code, retry limit ($MAX_RETRIES) reached -> skipping"
            continue
        fi

        retries=$((retries + 1))
        echo "$retries" > "$STATE_DIR/$service.retries"
        echo "[deploy] $service: exited with $exit_code -> retry $retries/$MAX_RETRIES"
        add_service "$service" "$cid"
        continue
    fi

    echo "[deploy] $service: state=$state -> ensuring up to date"
    add_service "$service" "$cid"
done

# Remove leftover single-lesson/ph-volley containers no longer defined,
# including "<id>_<name>" leftovers from interrupted Compose recreates.
for container in $(docker ps -a --format '{{.Names}}' | grep -E '(^|_)(single-lesson-[0-9]+|ph-volley)$' || true); do
    active=0
    for service in $services; do
        if [ "$container" = "$service" ]; then
            active=1
            break
        fi
    done
    if [ "$active" -eq 0 ]; then
        echo "[deploy] removing stale container: $container"
        docker rm -f "$container" >/dev/null 2>&1 || true
    fi
done

if [ -n "$services_to_start" ]; then
    # shellcheck disable=SC2086
    $COMPOSE up -d --no-build --remove-orphans $services_to_start
fi

if [ -n "$force_recreate" ]; then
    # shellcheck disable=SC2086
    $COMPOSE up -d --no-build --force-recreate --remove-orphans $force_recreate
fi

echo "[deploy] Done."
