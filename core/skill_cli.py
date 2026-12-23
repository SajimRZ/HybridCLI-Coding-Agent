
from __future__ import annotations

from pathlib import Path

from core.skill_loader import (
    SkillLoader,
    SkillLoaderError,
)


def run_skill_cli(
    root: Path,
    command: str,
    skill_name: str | None = None,
    references: list[str] | None = None,
    request: str | None = None,
) -> int:

    loader = SkillLoader(root)

    try:
        skills = loader.discover()

        if command == "list":
            if not skills:
                print("No valid skills discovered.")

            for name, skill in sorted(skills.items()):
                print(f"{name}")
                print(f"  {skill.description}")
                print(f"  Path: {skill.path}")

            if loader.failures:
                print("\nDiscovery warnings:")
                for path, error in loader.failures.items():
                    print(f"  {path}: {error}")

            return 0

        if command == "show":
            if not skill_name:
                print("A skill name is required.")
                return 2

            skill = loader.get(skill_name)

            print(f"Name: {skill.name}")
            print(f"Description: {skill.description}")
            print(f"Path: {skill.path}")
            print(f"Metadata: {skill.metadata}")

            return 0

        if command == "load":
            if not skill_name:
                print("A skill name is required.")
                return 2

            loaded = loader.load(
                skill_name,
                references=references,
            )

            print(f"Loaded skill: {loaded.skill.name}")
            print("\n--- INSTRUCTIONS ---\n")
            print(loaded.instructions)

            for name, content in loaded.references.items():
                print(f"\n--- REFERENCE: {name} ---\n")
                print(content)

            return 0

        if command == "recommend":
            if not request:
                print("A request is required.")
                return 2

            results = loader.recommend(request)

            if not results:
                print("No matching skills.")
                return 0

            for skill, score in results:
                print(f"{skill.name} (score: {score})")
                print(f"  {skill.description}")

            return 0

        print(f"Unknown skills command: {command}")
        return 2

    except SkillLoaderError as exc:
        print(f"Skill error: {exc}")
        return 1
