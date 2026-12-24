
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from core.skill_loader import LoadedSkill
from core.skill_retriever import (
    SkillCandidate,
    SkillRetriever,
    SkillRetrieverError,
)


class SkillSelectionError(RuntimeError):
    pass


class SkillSelectionWorker(Protocol):
    async def select_skills(
        self,
        request: str,
        catalog: list[dict[str, Any]],
        project_context: str = "",
    ) -> dict[str, Any]:
        ...


@dataclass(frozen=True)
class SelectedSkill:
    name: str
    description: str
    reasons: tuple[str, ...]
    sources: tuple[str, ...]
    score: int


@dataclass
class SkillPreparationResult:
    round_number: int
    newly_loaded: list[LoadedSkill]
    all_loaded: list[LoadedSkill]
    selected_skills: list[SelectedSkill]
    search_terms: list[str]
    warnings: list[str] = field(default_factory=list)


class SkillSelector:
    """
    Coordinates Qwen skill selection and Python-side retrieval.

    One instance should be maintained for the lifetime of a task.

    Full skill instructions are loaded only once per instance.
    Later rounds can add skills without reloading existing ones.
    """

    def __init__(
        self,
        worker: SkillSelectionWorker,
        retriever: SkillRetriever,
        retrieval_limit: int = 20,
        relationship_depth: int = 2,
    ):
        if retrieval_limit < 1:
            raise ValueError("retrieval_limit must be at least 1")

        if relationship_depth < 0:
            raise ValueError("relationship_depth cannot be negative")

        self.worker = worker
        self.retriever = retriever
        self.retrieval_limit = retrieval_limit
        self.relationship_depth = relationship_depth

        self._round_number = 0
        self._loaded: dict[str, LoadedSkill] = {}
        self._selected: dict[str, SelectedSkill] = {}
        self._search_terms: list[str] = []
        self._warnings: list[str] = []

    @property
    def loaded_names(self) -> set[str]:
        return set(self._loaded)

    @property
    def loaded_skills(self) -> list[LoadedSkill]:
        return list(self._loaded.values())

    @property
    def selected_skills(self) -> list[SelectedSkill]:
        return list(self._selected.values())

    @property
    def search_terms(self) -> list[str]:
        return list(self._search_terms)

    async def prepare(
        self,
        request: str,
        project_context: str = "",
    ) -> SkillPreparationResult:
        """
        Perform the first skill-selection and preparation round.
        """
        if self._round_number != 0:
            raise SkillSelectionError(
                "Skill preparation has already started. "
                "Use retrieve_additional() for subsequent rounds."
            )

        return await self._run_selection(
            request=request,
            project_context=project_context,
        )

    async def retrieve_additional(
        self,
        request: str,
        project_context: str = "",
    ) -> SkillPreparationResult:
        """
        Run another Qwen selection round using updated project context.

        Existing selections and loaded instructions are retained.
        Newly discovered skills are added.
        """
        if self._round_number == 0:
            raise SkillSelectionError(
                "Call prepare() before retrieve_additional()."
            )

        return await self._run_selection(
            request=request,
            project_context=project_context,
        )

    async def _run_selection(
        self,
        request: str,
        project_context: str,
    ) -> SkillPreparationResult:
        if not isinstance(request, str) or not request.strip():
            raise SkillSelectionError(
                "Skill selection requires a non-empty request."
            )

        self._round_number += 1
        new_names: list[str] = []

        try:
            # Only lightweight metadata enters the selection prompt.
            catalog = self.retriever.catalog()

            catalog_names = {
                item["name"]
                for item in catalog
            }

            # Ask the existing QwenWorker to select skills.
            selection = await self.worker.select_skills(
                request=request,
                catalog=catalog,
                project_context=project_context,
            )

            if not isinstance(selection, dict):
                raise SkillSelectionError(
                    "Qwen returned a non-object skill selection."
                )

            selected_items = selection.get("selected_skills")
            search_terms = selection.get("additional_search_terms")

            if not isinstance(selected_items, list):
                raise SkillSelectionError(
                    "Qwen response is missing selected_skills."
                )

            if not isinstance(search_terms, list):
                raise SkillSelectionError(
                    "Qwen response is missing additional_search_terms."
                )

            # Validate selections against the actual catalog.
            explicit_names: list[str] = []
            reasons_by_name: dict[str, str] = {}

            for item in selected_items:
                if not isinstance(item, dict):
                    raise SkillSelectionError(
                        "A selected skill must be an object."
                    )

                name = item.get("name")
                reason = item.get("reason", "")

                if not isinstance(name, str) or not name.strip():
                    raise SkillSelectionError(
                        "A selected skill has an invalid name."
                    )

                if not isinstance(reason, str):
                    raise SkillSelectionError(
                        f"Invalid reason for selected skill {name!r}."
                    )

                name = name.strip()

                if name not in catalog_names:
                    raise SkillSelectionError(
                        f"Qwen selected unavailable skill: {name}"
                    )

                if name not in reasons_by_name:
                    explicit_names.append(name)
                    reasons_by_name[name] = reason.strip()

            # Validate and deduplicate search terms.
            normalized_terms: list[str] = []

            for term in search_terms:
                if not isinstance(term, str):
                    raise SkillSelectionError(
                        "Every additional search term must be a string."
                    )

                term = term.strip()

                if term and term not in normalized_terms:
                    normalized_terms.append(term)

            # Preserve search terms across retrieval rounds.
            for term in normalized_terms:
                if term not in self._search_terms:
                    self._search_terms.append(term)

            # Combine Qwen selections with automatic Python retrieval.
            candidates = self.retriever.retrieve(
                query=request,
                search_terms=normalized_terms,
                selected_names=explicit_names,
                limit=self.retrieval_limit,
                relationship_depth=self.relationship_depth,
            )

            for candidate in candidates:
                sources = self._identify_sources(
                    candidate=candidate,
                    explicit_names=set(explicit_names),
                )

                reasons = list(candidate.reasons)

                if candidate.name in reasons_by_name:
                    reasons.insert(
                        0,
                        reasons_by_name[candidate.name],
                    )

                existing = self._selected.get(candidate.name)

                if existing is not None:
                    merged_reasons = list(existing.reasons)
                    merged_sources = list(existing.sources)

                    for reason in reasons:
                        if reason and reason not in merged_reasons:
                            merged_reasons.append(reason)

                    for source in sources:
                        if source not in merged_sources:
                            merged_sources.append(source)

                    self._selected[candidate.name] = SelectedSkill(
                        name=candidate.name,
                        description=candidate.description,
                        reasons=tuple(merged_reasons),
                        sources=tuple(merged_sources),
                        score=max(existing.score, candidate.score),
                    )

                else:
                    self._selected[candidate.name] = SelectedSkill(
                        name=candidate.name,
                        description=candidate.description,
                        reasons=tuple(
                            reason for reason in reasons if reason
                        ),
                        sources=tuple(sources),
                        score=candidate.score,
                    )

                if candidate.name not in self._loaded:
                    new_names.append(candidate.name)

            # Load only skills that have not been loaded in earlier rounds.
            newly_loaded = self.retriever.load_selected(new_names)

            for loaded_skill in newly_loaded:
                name = loaded_skill.skill.name
                self._loaded[name] = loaded_skill

            return SkillPreparationResult(
                round_number=self._round_number,
                newly_loaded=newly_loaded,
                all_loaded=self.loaded_skills,
                selected_skills=self.selected_skills,
                search_terms=self.search_terms,
                warnings=list(self._warnings),
            )

        except SkillRetrieverError as exc:
            self._round_number -= 1
            raise SkillSelectionError(
                f"Python skill retrieval failed: {exc}"
            ) from exc

        except Exception:
            # A failed round must not silently look successful.
            self._round_number -= 1
            raise

    @staticmethod
    def _identify_sources(
        candidate: SkillCandidate,
        explicit_names: set[str],
    ) -> list[str]:
        sources: list[str] = []

        if candidate.name in explicit_names:
            sources.append("qwen")

        if candidate.score > 0:
            sources.append("python_retrieval")

        if any(
            reason.startswith("related to ")
            for reason in candidate.reasons
        ):
            sources.append("relationship")

        return sources or ["python_retrieval"]

    def build_context(
        self,
        *,
        max_skills: int | None = None,
        max_chars: int | None = None,
    ) -> str:
        """
        Render loaded skill instructions for the reasoning worker.

        With no bounds this behaves as before (every loaded skill).
        When ``max_skills`` or ``max_chars`` is set, only the most
        recently loaded skills that fit within the budget are included,
        which keeps the stage system prompt from growing without bound
        across retrieval rounds.
        """
        items = list(self._loaded.items())
        if max_skills is not None:
            items = items[-max_skills:]

        sections: list[str] = []
        remaining = max_chars

        for name, loaded in items:
            section = f"## Skill: {name}\n\n{loaded.instructions}"

            for reference_name, reference_content in (
                loaded.references.items()
            ):
                section += (
                    f"\n\n### Reference: {reference_name}\n\n"
                    f"{reference_content}"
                )

            if remaining is not None:
                if remaining <= 0:
                    break
                if len(section) > remaining:
                    continue
                remaining -= len(section)

            sections.append(section)

        return "\n\n---\n\n".join(sections)
