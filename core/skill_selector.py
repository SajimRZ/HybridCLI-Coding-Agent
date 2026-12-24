
from __future__ import annotations

import difflib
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
        *,
        prune_catalog_after_selection: bool = False,
    ):
        if retrieval_limit < 1:
            raise ValueError("retrieval_limit must be at least 1")

        if relationship_depth < 0:
            raise ValueError("relationship_depth cannot be negative")

        self.worker = worker
        self.retriever = retriever
        self.retrieval_limit = retrieval_limit
        self.relationship_depth = relationship_depth
        self._prune_catalog_after_selection = prune_catalog_after_selection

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
            # Round 1 sends the full catalog so the model can discover skills.
            # Later rounds send only previously-selected skills when pruning is
            # enabled, so the whole list is not re-transmitted on every call.
            if (
                self._prune_catalog_after_selection
                and self._round_number > 1
                and self._selected
            ):
                selected_names = set(self._selected.keys())
                catalog = [
                    entry
                    for entry in self.retriever.catalog()
                    if entry["name"] in selected_names
                ]
            else:
                catalog = self.retriever.catalog()

            catalog_names = {
                item["name"]
                for item in catalog
            }

            # Skill-selection recovery with a three-option fallback chain:
            #   1. Fuzzy match unknown skill names to the closest catalog entry.
            #   2. If fuzzy matching is incomplete, return suggestions to Qwen
            #      and retry select_skills().
            #   3. If that also fails, retry with the full list of valid names.
            max_selection_attempts = 3
            current_project_context = project_context
            selected_items: list[Any] | None = None
            search_terms: Any = None

            for selection_attempt in range(1, max_selection_attempts + 1):
                selection = await self.worker.select_skills(
                    request=request,
                    catalog=catalog,
                    project_context=current_project_context,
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
                unknown_names: list[str] = []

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

                    if name in catalog_names:
                        if name not in reasons_by_name:
                            explicit_names.append(name)
                            reasons_by_name[name] = reason.strip()
                    else:
                        unknown_names.append(name)

                # Option 1: fuzzy match unknown names to closest catalog entries.
                if unknown_names and selection_attempt == 1:
                    fuzzy_resolved: dict[str, str] = {}
                    still_unknown: list[str] = []

                    for unknown in unknown_names:
                        matches = difflib.get_close_matches(
                            unknown,
                            catalog_names,
                            n=1,
                            cutoff=0.8,
                        )
                        if matches:
                            fuzzy_resolved[unknown] = matches[0]
                        else:
                            still_unknown.append(unknown)

                    for unknown, matched in fuzzy_resolved.items():
                        if matched not in reasons_by_name:
                            explicit_names.append(matched)
                            reasons_by_name[matched] = (
                                f"fuzzy-matched from '{unknown}'"
                            )
                    unknown_names = still_unknown

                # If unknown skills remain, attempt recovery options 2 and 3.
                if unknown_names:
                    if selection_attempt == 1:
                        # Option 2: return suggestions and retry.
                        suggestions: list[str] = []
                        for unknown in unknown_names:
                            close_matches = difflib.get_close_matches(
                                unknown,
                                catalog_names,
                                n=3,
                                cutoff=0.3,
                            )
                            if close_matches:
                                suggestions.append(
                                    f"'{unknown}' → closest valid names: "
                                    + ", ".join(close_matches)
                                )
                            else:
                                suggestions.append(
                                    f"'{unknown}' → no close match found"
                                )

                        current_project_context = (
                            f"{current_project_context}\n\n"
                            "The following skill names were not found in the "
                            "catalog:\n"
                            + "\n".join(suggestions)
                            + "\n\nPlease re-select using only valid skill "
                            "names from the catalog."
                        )
                        continue

                    if selection_attempt == 2:
                        # Option 3: retry with the full list of valid names.
                        current_project_context = (
                            f"{current_project_context}\n\n"
                            "ERROR: The following skill names are not valid: "
                            + ", ".join(unknown_names)
                            + "\nYou must choose only from these exact "
                            "skill names: "
                            + ", ".join(sorted(catalog_names))
                            + "\nPlease re-select using only valid names "
                            "from the list above."
                        )
                        continue

                    # All attempts exhausted.
                    raise SkillSelectionError(
                        "Qwen selected unavailable skill(s): "
                        + ", ".join(unknown_names)
                    )

                # All names are valid.
                break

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

    def build_index(self) -> list[dict[str, str]]:
        """
        Lightweight skill index sent on every turn.

        Each entry: {name, one_line_description, query}.
        This is the "how to use" JSON for every loaded skill — small
        enough to include in every LLM call without bloating the prompt.
        """
        items: list[dict[str, str]] = []
        for name, loaded in self._loaded.items():
            tags = loaded.skill.metadata.get("tags", [])
            keywords = loaded.skill.metadata.get("keywords", [])
            if isinstance(tags, list):
                tag_strs = [str(t) for t in tags]
            else:
                tag_strs = [str(tags)]
            if isinstance(keywords, list):
                kw_strs = [str(k) for k in keywords]
            else:
                kw_strs = [str(keywords)]
            items.append(
                {
                    "name": name,
                    "one_line_description": loaded.skill.description,
                    "query": " ".join(tag_strs + kw_strs),
                }
            )
        return items

    def get_full_instructions(
        self,
        names: list[str],
    ) -> dict[str, str]:
        """
        Return full SKILL_VAR instructions for the given skill names.

        Only skills that have been loaded are returned. This is the
        heavy content that should be sent selectively, not on every turn.
        """
        result: dict[str, str] = {}
        for name in names:
            loaded = self._loaded.get(name)
            if loaded is None:
                continue
            section = f"## Skill: {name}\n\n{loaded.instructions}"
            for reference_name, reference_content in (
                loaded.references.items()
            ):
                section += (
                    f"\n\n### Reference: {reference_name}\n\n"
                    f"{reference_content}"
                )
            result[name] = section
        return result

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

    def select_relevant_skills(
        self,
        stage_instructions: str,
        max_skills: int = 3,
    ) -> list[str]:
        """
        Pick up to ``max_skills`` loaded skills whose tags/keywords
        match words in the stage instructions.

        Used to decide which skills get full SKILL_VAR instructions
        injected into the stage context.
        """
        if not stage_instructions:
            return list(self._loaded.keys())[:max_skills]

        instruction_words = set(
            w.lower()
            for w in __import__("re").findall(r"[a-zA-Z0-9_+-]+", stage_instructions)
            if len(w) > 1
        )

        scored: list[tuple[int, str]] = []
        for name, loaded in self._loaded.items():
            tags = loaded.skill.metadata.get("tags", [])
            keywords = loaded.skill.metadata.get("keywords", [])
            skill_words = set(
                w.lower()
                for w in __import__("re").findall(
                    r"[a-zA-Z0-9_+-]+",
                    " ".join(str(t) for t in (tags or []))
                    + " "
                    + " ".join(str(k) for k in (keywords or []))
                    + " "
                    + loaded.skill.description,
                )
                if len(w) > 1
            )
            matches = len(instruction_words & skill_words)
            if matches > 0:
                scored.append((matches, name))

        scored.sort(reverse=True)
        return [name for _, name in scored[:max_skills]]
