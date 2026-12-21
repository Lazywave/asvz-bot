#!/bin/sh
# Add a single-lesson config, commit + push it, and optionally trigger the
# deploy script on the NAS over SSH.
#
# Usage:
#   ./lesson.sh <lesson-id>
#   ./lesson.sh <lesson-id> --no-push --no-deploy
set -eu

# When launched directly from PowerShell via Git's sh.exe, /usr/bin may not
# be on PATH yet. Add it so standard tools (dirname, ssh, ...) resolve.
case ":$PATH:" in
    *":/usr/bin:"*) ;;
    *) PATH="/usr/bin:/bin:$PATH" ;;
esac
export PATH

if [ "$#" -lt 1 ] || [ -z "${1:-}" ]; then
    echo "Usage: $0 <lesson-id> [--no-push] [--no-deploy]" >&2
    exit 1
fi

LESSON_ID="$1"
shift

NO_PUSH=0
NO_DEPLOY=0
for arg in "$@"; do
    case "$arg" in
        --no-push) NO_PUSH=1 ;;
        --no-deploy) NO_DEPLOY=1 ;;
        *)
            echo "Unknown option: $arg" >&2
            exit 1
            ;;
    esac
done

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
cd "$SCRIPT_DIR"

if [ -x .venv/Scripts/python.exe ]; then
    PYTHON=".venv/Scripts/python.exe"
elif [ -x .venv/bin/python ]; then
    PYTHON=".venv/bin/python"
elif command -v python3 >/dev/null 2>&1 && python3 --version >/dev/null 2>&1; then
    PYTHON="python3"
elif command -v python >/dev/null 2>&1 && python --version >/dev/null 2>&1; then
    PYTHON="python"
elif command -v py >/dev/null 2>&1 && py --version >/dev/null 2>&1; then
    PYTHON="py"
else
    echo "Python not found (looked for .venv, python3, python and py)." >&2
    exit 1
fi

"$PYTHON" scripts/add_lesson.py "$LESSON_ID"

git add docker-compose.yaml "env-files/single-lesson-$LESSON_ID.env"
if git diff --cached --quiet; then
    echo "Lesson config is already committed."
else
    GIT_EDITOR=true git commit -m "Add single lesson $LESSON_ID"
fi

if [ "$NO_PUSH" -eq 0 ]; then
    echo "Pushing to git remote..."
    git push
fi

if [ "$NO_DEPLOY" -eq 0 ]; then
    if [ -f "$SCRIPT_DIR/.nas-deploy.env" ]; then
        set -a
        # shellcheck disable=SC1091
        . "$SCRIPT_DIR/.nas-deploy.env"
        set +a
    fi
    if [ -n "${ASVZ_NAS_SSH:-}" ]; then
        NAS_REPO="${ASVZ_NAS_REPO:-/volume1/docker/asvz_bot}"
        echo "Triggering deploy on $ASVZ_NAS_SSH..."
        ssh "$ASVZ_NAS_SSH" "/bin/sh '$NAS_REPO/scripts/deploy.sh'"
    else
        echo "ASVZ_NAS_SSH not configured; the NAS Task Scheduler will pick up the push."
        echo "For instant deploys create .nas-deploy.env with ASVZ_NAS_SSH and ASVZ_NAS_REPO."
    fi
fi

echo "Done. Lesson $LESSON_ID is configured."
