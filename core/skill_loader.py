
from __future__ import annotations

import re
import tomllib

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

class SkillLoaderError(RuntimeError):
    pass


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    path: Path
    root: Path
    metadata: dict[str, Any]

    @property
    def instruction_path(self) -> Path:
        return self.path / "SKILL.md"


@dataclass(frozen=True)
class LoadedSkill:
    skill: Skill
    instructions: str
    references: dict[str, str]


class SkillLoader:
    def __init__(
        self,
        brain_root: Path,
        config_path: Path | None = None,
    ):
        self.brain_root = brain_root.resolve()
        self.config_path = (
            config_path or self.brain_root / "config.toml"
        ).resolve()

        self.skills: dict[str, Skill] = {}
        self.failures: dict[str, str] = {}

        self.max_skill_size_kb = 256

    def _read_config(self) -> list[Path]:
        if not self.config_path.is_file():
            raise SkillLoaderError(
                f"Config not found: {self.config_path}"
            )

        with self.config_path.open("rb") as file:
            config = tomllib.load(file)

        section = config.get("skills", {})
        directories = section.get("directories", ["skills"])

        if not isinstance(directories, list) or not all(
            isinstance(item, str) for item in directories
        ):
            raise SkillLoaderError(
                "skills.directories must be an array of paths."
            )

        size_limit = section.get("max_skill_size_kb", 256)

        if (
            not isinstance(size_limit, int)
            or isinstance(size_limit, bool)
            or size_limit < 1
        ):
            raise SkillLoaderError(
                "skills.max_skill_size_kb must be a positive integer."
            )

        self.max_skill_size_kb = size_limit

        roots = []

        for directory in directories:
            path = Path(directory)

            if not path.is_absolute():
                path = self.brain_root / path

            roots.append(path.resolve())

        return roots

    @staticmethod
    def _parse_frontmatter(
        content: str,
    ) -> tuple[dict[str, Any], str]:

        lines = content.splitlines()

        if not lines or lines[0].strip() != "---":
            raise SkillLoaderError(
                "SKILL.md must begin with YAML frontmatter (---)."
            )

        end_index = None

        for index in range(1, len(lines)):
            if lines[index].strip() in ("---", "..."):
                end_index = index
                break

        if end_index is None:
            raise SkillLoaderError(
                "SKILL.md has unclosed YAML frontmatter."
            )

        frontmatter_text = "\n".join(lines[1:end_index])

        try:
            metadata = yaml.safe_load(frontmatter_text)
        except yaml.YAMLError as exc:
            raise SkillLoaderError(
                f"Invalid YAML frontmatter: {exc}"
            ) from exc

        if metadata is None:
            metadata = {}

        if not isinstance(metadata, dict):
            raise SkillLoaderError(
                "YAML frontmatter must contain a mapping."
            )

        instructions = "\n".join(
            lines[end_index + 1:]
        ).strip()

        return metadata, instructions

    def _read_skill_metadata(
        self,
        skill_dir: Path,
        root: Path,
    ) -> Skill:

        skill_dir = skill_dir.resolve()
        root = root.resolve()

        try:
            skill_dir.relative_to(root)
        except ValueError as exc:
            raise SkillLoaderError(
                "Skill directory escapes its configured root."
            ) from exc

        instruction_file = skill_dir / "SKILL.md"

        if not instruction_file.is_file():
            raise SkillLoaderError(
                f"Missing SKILL.md in {skill_dir}"
            )

        size_limit = self.max_skill_size_kb * 1024

        if instruction_file.stat().st_size > size_limit:
            raise SkillLoaderError(
                f"SKILL.md exceeds {self.max_skill_size_kb} KB."
            )

        content = instruction_file.read_text(encoding="utf-8")
        metadata, _ = self._parse_frontmatter(content)

        name = metadata.get("name")
        description = metadata.get("description")

        if not isinstance(name, str) or not name.strip():
            raise SkillLoaderError(
                "Skill metadata requires a non-empty name."
            )

        if not isinstance(description, str) or not description.strip():
            raise SkillLoaderError(
                "Skill metadata requires a description."
            )

        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", name):
            raise SkillLoaderError(
                f"Invalid skill name: {name}"
            )

        return Skill(
            name=name,
            description=description,
            path=skill_dir,
            root=root,
            metadata=metadata,
        )

    def discover(self) -> dict[str, Skill]:
        self.skills.clear()
        self.failures.clear()

        for root in self._read_config():
            if not root.exists():
                continue

            if not root.is_dir():
                self.failures[str(root)] = "Not a directory."
                continue

            for instruction_file in root.rglob("SKILL.md"):
                skill_dir = instruction_file.parent

                try:
                    skill = self._read_skill_metadata(
                        skill_dir,
                        root,
                    )

                    if skill.name in self.skills:
                        raise SkillLoaderError(
                            f"Duplicate skill name: {skill.name}"
                        )

                    self.skills[skill.name] = skill

                except Exception as exc:
                    self.failures[str(skill_dir)] = (
                        f"{type(exc).__name__}: {exc}"
                    )

        return dict(self.skills)

    def get(self, name: str) -> Skill:
        if not self.skills:
            self.discover()

        skill = self.skills.get(name)

        if skill is None:
            raise SkillLoaderError(
                f"Skill not found: {name}"
            )

        return skill

    def load(
        self,
        name: str,
        references: list[str] | None = None,
    ) -> LoadedSkill:

        skill = self.get(name)

        instruction_file = skill.instruction_path
        content = instruction_file.read_text(encoding="utf-8")

        _, instructions = self._parse_frontmatter(content)

        loaded_references: dict[str, str] = {}

        for relative_path in references or []:
            candidate = (
                skill.path / relative_path
            ).resolve()

            try:
                candidate.relative_to(skill.path.resolve())
            except ValueError as exc:
                raise SkillLoaderError(
                    f"Reference escapes skill directory: "
                    f"{relative_path}"
                ) from exc

            if not candidate.is_file():
                raise SkillLoaderError(
                    f"Reference not found: {relative_path}"
                )

            if candidate.stat().st_size > self.max_skill_size_kb * 1024:
                raise SkillLoaderError(
                    f"Reference too large: {relative_path}"
                )

            loaded_references[relative_path] = (
                candidate.read_text(encoding="utf-8")
            )

        return LoadedSkill(
            skill=skill,
            instructions=instructions,
            references=loaded_references,
        )

    def recommend(
        self,
        request: str,
        limit: int = 5,
    ) -> list[tuple[Skill, int]]:

        if not self.skills:
            self.discover()

        def words(value: str) -> set[str]:
            return set(
                re.findall(r"[a-z0-9_+-]+", value.lower())
            )

        request_words = words(request)
        ranked = []

        for skill in self.skills.values():
            metadata_tags = skill.metadata.get("tags", [])

            if not isinstance(metadata_tags, list):
                metadata_tags = []

            searchable = " ".join([
                skill.name,
                skill.description,
                " ".join(str(tag) for tag in metadata_tags),
            ])

            skill_words = words(searchable)
            score = len(request_words & skill_words)

            if score > 0:
                ranked.append((skill, score))

        ranked.sort(
            key=lambda item: (-item[1], item[0].name)
        )

        return ranked[:limit]
