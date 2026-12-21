#!/usr/bin/env python3
"""Add a single-lesson env file and matching docker-compose service."""

import argparse
import re
from pathlib import Path

REPO_DIR = Path(__file__).resolve().parent.parent
COMPOSE_FILE = REPO_DIR / "docker-compose.yaml"
ENV_DIR = REPO_DIR / "env-files"
MARKER = "  # --- Not started (kept for reference) ---"

SERVICE_TEMPLATE = """  single-lesson-{id}:
    container_name: single-lesson-{id}
    image: asvz-bot
    build:
      context: .
    env_file:
      - env-files/credentials.env
      - env-files/single-lesson-{id}.env
    restart: "no"
"""

ENV_TEMPLATE = """ASVZ_ENROLLMENT_TYPE=lesson
ASVZ_LESSON_ID={id}
ASVZ_RECURRING_EVENT=false
ASVZ_RETRY_FULL=true
"""


def add_lesson(lesson_id: str) -> None:
    service = f"single-lesson-{lesson_id}"
    env_path = ENV_DIR / f"{service}.env"

    if env_path.exists():
        print(f"Env file {env_path.relative_to(REPO_DIR)} already exists")
    else:
        env_path.write_text(ENV_TEMPLATE.format(id=lesson_id), encoding="utf-8")
        print(f"Created {env_path.relative_to(REPO_DIR)}")

    compose_text = COMPOSE_FILE.read_text(encoding="utf-8")
    service_pattern = re.compile(rf"^  {re.escape(service)}:\s*$", re.MULTILINE)
    if service_pattern.search(compose_text):
        print(f"Service {service} already exists in docker-compose.yaml")
        return

    block = SERVICE_TEMPLATE.format(id=lesson_id)
    if MARKER in compose_text:
        index = compose_text.index(MARKER)
        compose_text = compose_text[:index] + block + "\n" + compose_text[index:]
    else:
        compose_text = compose_text.rstrip() + "\n\n" + block
    COMPOSE_FILE.write_text(compose_text, encoding="utf-8")
    print(f"Added service {service} to docker-compose.yaml")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("lesson_id", help="ASVZ lesson ID, e.g. 797114")
    args = parser.parse_args()
    lesson_id = args.lesson_id.strip()
    if not lesson_id.isdigit():
        parser.error("lesson_id must be numeric")
    add_lesson(lesson_id)


if __name__ == "__main__":
    main()
