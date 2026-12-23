
from __future__ import annotations

import re
from collections import deque
from dataclasses import dataclass
from typing import Any, Iterable

from core.skill_loader import Skill, SkillLoader, LoadedSkill


class SkillRetrieverError(RuntimeError):
    pass


@dataclass(frozen=True)
class SkillCandidate:
    name: str
    description: str
    score: int
    reasons: tuple[str, ...]
    related: tuple[str, ...] = ()


class SkillRetriever:
    """
    Retrieves relevant skills without loading every skill's full instructions.

    The catalog contains lightweight metadata.
    Retrieval combines:
      - exact skill-name matches
      - description matches
      - tags, keywords, triggers and categories
      - a small synonym expansion
      - declared related/dependency relationships

    Full SKILL.md bodies are loaded only by load_selected().
    """

    SYNONYMS = {
        "animation": {
            "animate", "animated", "animations", "sprite",
            "sprites", "frames", "motion", "animationtree",
        },
        "movement": {
            "move", "moving", "walk", "walking", "run",
            "running", "locomotion", "character",
        },
        "ui": {
            "interface", "menu", "hud", "controls",
            "widgets", "layout", "userinterface",
        },
        "physics": {
            "collision", "collisions", "rigidbody", "body",
            "force", "velocity", "gravity",
        },
        "audio": {
            "sound", "music", "sfx", "effects", "soundeffects",
        },
        "shader": {
            "shaders", "materials", "visualeffects", "rendering",
        },
        "scene": {
            "nodes", "hierarchy", "instantiate", "instancing",
            "prefab", "prefabs",
        },
        "script": {
            "gdscript", "programming", "functions", "methods",
            "coding",
        },
        "network": {
            "multiplayer", "networking", "rpc", "online",
            "synchronization",
        },
        "testing": {
            "debug", "debugging", "diagnostics", "validate",
            "validation", "errors",
        },
    }

    METADATA_FIELDS = (
        "tags",
        "keywords",
        "triggers",
        "category",
        "related",
        "dependencies",
    )

    def __init__(self, loader: SkillLoader):
        self.loader = loader
        self._skills_by_name: dict[str, Skill] = {}
        self.refresh()

    @staticmethod
    def _words(value: str) -> set[str]:
        return {
            word.lower()
            for word in re.findall(r"[a-zA-Z0-9_+-]+", value)
            if len(word) > 1
        }

    @staticmethod
    def _as_strings(value: Any) -> list[str]:
        if isinstance(value, str):
            return [value] if value.strip() else []

        if isinstance(value, (list, tuple, set)):
            return [
                item.strip()
                for item in value
                if isinstance(item, str) and item.strip()
            ]

        return []

    @classmethod
    def _metadata_strings(cls, metadata: dict[str, Any]) -> dict[str, list[str]]:
        result: dict[str, list[str]] = {}

        for field in cls.METADATA_FIELDS:
            result[field] = cls._as_strings(metadata.get(field))

        return result

    
    def refresh(self) -> None:
        """Rediscover skills and rebuild the in-memory metadata index."""
        discovered = self.loader.discover()

        self._skills_by_name = dict(discovered)


    def catalog(self) -> list[dict[str, Any]]:
        """
        Return lightweight skill metadata for a model selection call.

        No SKILL.md bodies or reference files are loaded here.
        """
        entries = []

        for skill in sorted(
            self._skills_by_name.values(),
            key=lambda item: item.name,
        ):
            metadata = self._metadata_strings(skill.metadata)

            entries.append({
                "name": skill.name,
                "description": skill.description,
                "tags": metadata["tags"],
                "keywords": metadata["keywords"],
                "triggers": metadata["triggers"],
                "category": metadata["category"],
                "related": metadata["related"],
                "dependencies": metadata["dependencies"],
            })

        return entries

    @classmethod
    def _expand_query(cls, query: str) -> set[str]:
        words = cls._words(query)
        expanded = set(words)

        for canonical, synonyms in cls.SYNONYMS.items():
            if canonical in words or words.intersection(synonyms):
                expanded.add(canonical)
                expanded.update(synonyms)

        return expanded

    @staticmethod
    def _relationship_names(skill: Skill) -> list[str]:
        names: list[str] = []

        for field in ("related", "dependencies"):
            value = skill.metadata.get(field)

            if isinstance(value, str):
                if value.strip():
                    names.append(value.strip())

            elif isinstance(value, (list, tuple, set)):
                names.extend(
                    item.strip()
                    for item in value
                    if isinstance(item, str) and item.strip()
                )

        return names

    def retrieve(
        self,
        query: str,
        limit: int = 20,
        selected_names: Iterable[str] | None = None,
        search_terms: Iterable[str] | None = None,
        relationship_depth: int = 2,
    ) -> list[SkillCandidate]:
        """
        Combine automatic retrieval with explicit model selections.

        Explicitly selected skills are never removed by the automatic
        result limit. Related/dependency skills are expanded recursively
        up to relationship_depth.
        """
        if limit < 1:
            raise ValueError("limit must be at least 1")

        if relationship_depth < 0:
            raise ValueError("relationship_depth cannot be negative")

        if not self._skills_by_name:
            self.refresh()

        combined_query = " ".join(
            [query]
            + [
                term
                for term in (search_terms or [])
                if isinstance(term, str)
            ]
        )

        query_words = self._expand_query(combined_query)

        explicit_names = list(dict.fromkeys(
            name.strip()
            for name in (selected_names or [])
            if isinstance(name, str) and name.strip()
        ))

        unknown = [
            name for name in explicit_names
            if name not in self._skills_by_name
        ]

        if unknown:
            raise SkillRetrieverError(
                "Unknown skill name(s) selected: " + ", ".join(unknown)
            )

        scored: dict[str, SkillCandidate] = {}

        for skill in self._skills_by_name.values():
            metadata = self._metadata_strings(skill.metadata)

            name_words = self._words(skill.name.replace("-", " "))
            description_words = self._words(skill.description)

            score = 0
            reasons: list[str] = []

            name_matches = query_words.intersection(name_words)
            if name_matches:
                score += len(name_matches) * 5
                reasons.append(
                    "name match: " + ", ".join(sorted(name_matches))
                )

            description_matches = query_words.intersection(description_words)
            if description_matches:
                score += len(description_matches)
                reasons.append(
                    "description match: "
                    + ", ".join(sorted(description_matches))
                )

            for field, weight in (
                ("tags", 4),
                ("keywords", 4),
                ("triggers", 5),
                ("category", 2),
            ):
                values = metadata[field]
                field_text = " ".join(values)
                field_words = self._words(field_text)
                matches = query_words.intersection(field_words)

                if matches:
                    score += len(matches) * weight
                    reasons.append(
                        f"{field} match: " + ", ".join(sorted(matches))
                    )

                # Give a bonus when a complete metadata phrase appears.
                query_lower = combined_query.lower()
                for value in values:
                    phrase = value.lower().strip()
                    if len(phrase) > 2 and phrase in query_lower:
                        score += weight * 2
                        reasons.append(f"{field} phrase: {phrase}")

            if score > 0:
                scored[skill.name] = SkillCandidate(
                    name=skill.name,
                    description=skill.description,
                    score=score,
                    reasons=tuple(dict.fromkeys(reasons)),
                    related=tuple(self._relationship_names(skill)),
                )

        # Preserve all explicit model selections, even if they scored zero.
        for name in explicit_names:
            if name not in scored:
                skill = self._skills_by_name[name]
                scored[name] = SkillCandidate(
                    name=name,
                    description=skill.description,
                    score=0,
                    reasons=("explicitly selected by model",),
                    related=tuple(self._relationship_names(skill)),
                )
            else:
                current = scored[name]
                scored[name] = SkillCandidate(
                    name=current.name,
                    description=current.description,
                    score=current.score,
                    reasons=tuple(dict.fromkeys(
                        current.reasons + ("explicitly selected by model",)
                    )),
                    related=current.related,
                )

        # Apply the automatic limit, but never truncate explicit selections.
        automatic = sorted(
            (
                candidate
                for name, candidate in scored.items()
                if name not in explicit_names
            ),
            key=lambda candidate: (-candidate.score, candidate.name),
        )[:limit]

        selected: dict[str, SkillCandidate] = {
            candidate.name: candidate
            for candidate in automatic
        }

        for name in explicit_names:
            selected[name] = scored[name]

        # Expand related skills and dependencies with cycle protection.
        queue = deque(
            (name, 0)
            for name in selected
        )
        visited = set(selected)

        while queue:
            current_name, depth = queue.popleft()

            if depth >= relationship_depth:
                continue

            current_skill = self._skills_by_name[current_name]

            for related_name in self._relationship_names(current_skill):
                if related_name in visited:
                    continue

                related_skill = self._skills_by_name.get(related_name)

                # Ignore stale relationship metadata rather than failing
                # the entire retrieval operation.
                if related_skill is None:
                    continue

                visited.add(related_name)

                related_candidate = SkillCandidate(
                    name=related_name,
                    description=related_skill.description,
                    score=0,
                    reasons=(f"related to {current_name}",),
                    related=tuple(
                        self._relationship_names(related_skill)
                    ),
                )

                selected[related_name] = related_candidate
                queue.append((related_name, depth + 1))

        return sorted(
            selected.values(),
            key=lambda candidate: (
                candidate.name not in explicit_names,
                -candidate.score,
                candidate.name,
            ),
        )

    def load_selected(
        self,
        names: Iterable[str],
    ) -> list[LoadedSkill]:
        """Load full instructions for a deduplicated list of skill names."""
        unique_names = list(dict.fromkeys(
            name.strip()
            for name in names
            if isinstance(name, str) and name.strip()
        ))

        loaded: list[LoadedSkill] = []

        for name in unique_names:
            if name not in self._skills_by_name:
                raise SkillRetrieverError(
                    f"Cannot load unknown skill: {name}"
                )

            loaded.append(self.loader.load(name))

        return loaded
