#!/usr/bin/env python3
"""Remove single-lesson configs whose lesson has already taken place.

Checks every ``single-lesson-*`` service in ``docker-compose.yaml`` against
ASVZ, removes the service block and its env file when the lesson start is in
the past, and also removes orphaned ``env-files/single-lesson-*.env`` files
that are no longer referenced in compose.

Run locally before committing/pushing changes:
    python3 scripts/prune_lessons.py --dry-run
    python3 scripts/prune_lessons.py
"""

import argparse
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

REPO_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_DIR / "src"))

import asvz_bot  # noqa: E402

COMPOSE_FILE = REPO_DIR / "docker-compose.yaml"
ENV_DIR = REPO_DIR / "env-files"
SERVICE_HEADER_RE = re.compile(r"^  ([A-Za-z0-9_.-]+):\s*$")
ENV_FILE_LINE_RE = re.compile(r"^\s+-\s+(env-files/\S+)\s*$")


def read_services(lines):
    """Return dict of service name -> (start_line, end_line) indexes."""
    in_services = False
    starts = []
    for i, line in enumerate(lines):
        if line.rstrip("\r\n") == "services:":
            in_services = True
            continue
        if not in_services:
            continue
        if line.strip() and not line.startswith(" "):
            break
        match = SERVICE_HEADER_RE.match(line)
        if match:
            starts.append((match.group(1), i))

    blocks = {}
    for idx, (name, start) in enumerate(starts):
        end = starts[idx + 1][1] if idx + 1 < len(starts) else len(lines)
        # Stop before a two-space section comment or top-level content.
        for j in range(start + 1, end):
            line = lines[j]
            if line.startswith("  #") or (line.strip() and not line.startswith(" ")):
                end = j
                break
        blocks[name] = (start, end)
    return blocks


def read_lesson_id(env_path):
    if not env_path.is_file():
        return None
    for line in env_path.read_text(encoding="utf-8").splitlines():
        if line.startswith("ASVZ_LESSON_ID="):
            return line.split("=", 1)[1].strip()
    return None


def get_lesson_start(driver, lesson_id):
    url = f"{asvz_bot.LESSON_BASE_URL}/tn/lessons/{lesson_id}"
    driver.get(url)
    driver.implicitly_wait(asvz_bot.IMPLICIT_WAIT_SECONDS)
    if driver.execute_script(
        "return document.getElementsByTagName('app-page-not-found').length > 0"
    ):
        raise asvz_bot.AsvzBotException("Lesson not found")
    return asvz_bot.AsvzEnroller.get_lesson_start_time(driver)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Only print what would be removed",
    )
    parser.add_argument(
        "--compose-file",
        type=Path,
        default=COMPOSE_FILE,
        help="Path to docker-compose.yaml",
    )
    args = parser.parse_args()

    compose_path = args.compose_file.resolve()
    env_dir = compose_path.parent / "env-files"
    lines = compose_path.read_text(encoding="utf-8").splitlines(keepends=True)
    blocks = read_services(lines)

    referenced_env_files = set()
    lesson_services = []
    for service, (start, end) in blocks.items():
        block_text = "".join(lines[start:end])
        env_paths = [
            m.group(1)
            for m in (ENV_FILE_LINE_RE.match(line) for line in block_text.splitlines())
            if m
        ]
        referenced_env_files.update(env_paths)
        lesson_env = next(
            (p for p in env_paths if Path(p).name.startswith("single-lesson-")),
            None,
        )
        if lesson_env is not None:
            lesson_services.append(
                (service, compose_path.parent / lesson_env, start, end)
            )

    to_remove_services = {}
    to_remove_env_files = []

    if lesson_services:
        geckodriver = asvz_bot.get_geckodriver_path()
        driver = asvz_bot.AsvzEnroller.get_driver(geckodriver, headless=True)
        try:
            for service, env_path, start, end in lesson_services:
                lesson_id = read_lesson_id(env_path)
                if not lesson_id:
                    print(f"[skip] {service}: no ASVZ_LESSON_ID in {env_path.name}")
                    continue
                try:
                    lesson_start = get_lesson_start(driver, lesson_id)
                except Exception as exc:
                    print(f"[warn] {service}: could not read lesson {lesson_id}: {exc}")
                    continue

                if lesson_start < datetime.now():
                    print(
                        f"[prune] {service}: lesson {lesson_id} started "
                        f"{lesson_start.strftime('%d.%m.%Y %H:%M')}"
                    )
                    to_remove_services[service] = (start, end)
                    to_remove_env_files.append(env_path)
                else:
                    print(
                        f"[keep] {service}: lesson {lesson_id} starts "
                        f"{lesson_start.strftime('%d.%m.%Y %H:%M')}"
                    )
        finally:
            driver.quit()

    # Remove env files no longer referenced by any compose service.
    referenced_paths = {
        (compose_path.parent / p).resolve() for p in referenced_env_files
    }
    for env_path in sorted(env_dir.glob("single-lesson-*.env")):
        if (
            env_path.resolve() not in referenced_paths
            and env_path not in to_remove_env_files
        ):
            print(f"[orphan] {env_path.name} is not referenced in compose")
            to_remove_env_files.append(env_path)

    if not to_remove_services and not to_remove_env_files:
        print("Nothing to prune.")
        return

    if args.dry_run:
        print("Dry run: no files changed.")
        return

    # Remove service blocks bottom-up so line indexes stay valid.
    for start, end in sorted(to_remove_services.values(), reverse=True):
        del lines[start:end]
    new_text = "".join(lines)
    new_text = re.sub(r"\n{3,}", "\n\n", new_text)
    compose_path.write_text(new_text, encoding="utf-8")

    for env_path in to_remove_env_files:
        if env_path.is_file():
            env_path.unlink()
            print(f"[removed] {env_path.relative_to(compose_path.parent)}")

    for service in to_remove_services:
        try:
            subprocess.run(
                ["docker", "rm", "-f", service],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
        except FileNotFoundError:
            pass

    print(
        f"Pruned {len(to_remove_services)} service(s) and "
        f"{len(to_remove_env_files)} env file(s)."
    )


if __name__ == "__main__":
    main()
