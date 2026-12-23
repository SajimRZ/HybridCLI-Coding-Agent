
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path


class WorkflowError(Exception):
    """Raised when a workflow is missing or invalid."""


@dataclass(frozen=True)
class WorkflowStage:
    id: str
    instructions: str
    next_stage: str | None


@dataclass(frozen=True)
class WorkflowRuntime:
    mcp_servers: tuple[str, ...] = ()
    required_capabilities: tuple[str, ...] = ()
    allowed_tools: tuple[str, ...] | None = None
    reconnaissance_tools: tuple[str, ...] = ()


@dataclass(frozen=True)
class Workflow:
    name: str
    version: str
    description: str
    directory: Path
    stages: tuple[WorkflowStage, ...]
    runtime: WorkflowRuntime = WorkflowRuntime()

    @property
    def first_stage(self) -> WorkflowStage:
        return self.stages[0]


class WorkflowLoader:
    """Discovers and validates filesystem-defined workflow packages."""

    def __init__(self, workflows_dir: Path):
        self.workflows_dir = workflows_dir.resolve()

    def discover(self) -> list[Workflow]:
        if not self.workflows_dir.exists():
            return []

        workflows = []
        for child in sorted(self.workflows_dir.iterdir()):
            if child.is_dir() and (child / "workflow.json").is_file():
                workflows.append(self.load(child.name))
        return workflows

    def load(self, workflow_name: str) -> Workflow:
        if not workflow_name or workflow_name in {".", ".."}:
            raise WorkflowError("Invalid workflow name.")

        directory = (self.workflows_dir / workflow_name).resolve()
        if directory.parent != self.workflows_dir:
            raise WorkflowError(
                "Workflow path must be a direct child of workflows/."
            )
        if not directory.is_dir():
            raise WorkflowError(f"Workflow not found: {workflow_name}")

        definition_path = directory / "workflow.json"
        if not definition_path.is_file():
            raise WorkflowError(f"Missing workflow.json in {directory}")

        try:
            data = json.loads(
                definition_path.read_text(encoding="utf-8")
            )
        except json.JSONDecodeError as exc:
            raise WorkflowError(
                f"Invalid JSON in {definition_path}: {exc}"
            ) from exc

        if not isinstance(data, dict):
            raise WorkflowError(
                "workflow.json must contain a JSON object."
            )

        name = self._required_string(data, "name")
        version = self._required_string(data, "version")
        description = self._required_string(data, "description")

        if name != workflow_name:
            raise WorkflowError(
                f"Workflow folder is '{workflow_name}' "
                f"but definition name is '{name}'."
            )

        runtime = self._parse_runtime(data.get("runtime"))

        raw_stages = data.get("stages")
        if not isinstance(raw_stages, list) or not raw_stages:
            raise WorkflowError(
                "A workflow must define a non-empty stages array."
            )

        stages: list[WorkflowStage] = []
        stage_ids: set[str] = set()

        for raw in raw_stages:
            if not isinstance(raw, dict):
                raise WorkflowError(
                    "Each stage must be a JSON object."
                )

            stage_id = self._required_string(raw, "id")
            instructions = self._required_string(
                raw, "instructions"
            )
            next_value = raw.get("next")

            if next_value is not None and (
                not isinstance(next_value, str)
                or not next_value.strip()
            ):
                raise WorkflowError(
                    f"Stage '{stage_id}': "
                    "next must be a string or null."
                )

            if stage_id in stage_ids:
                raise WorkflowError(
                    f"Duplicate stage id: {stage_id}"
                )
            stage_ids.add(stage_id)

            instruction_path = (
                directory / instructions
            ).resolve()

            if directory not in instruction_path.parents:
                raise WorkflowError(
                    f"Stage '{stage_id}' instructions must "
                    "stay inside its workflow folder."
                )

            if not instruction_path.is_file():
                raise WorkflowError(
                    f"Stage '{stage_id}' instruction file "
                    f"does not exist: {instructions}"
                )

            stages.append(
                WorkflowStage(
                    id=stage_id,
                    instructions=instructions,
                    next_stage=next_value,
                )
            )

        for stage in stages:
            if (
                stage.next_stage is not None
                and stage.next_stage not in stage_ids
            ):
                raise WorkflowError(
                    f"Stage '{stage.id}' points to unknown "
                    f"next stage '{stage.next_stage}'."
                )

        terminal_stages = [
            stage for stage in stages
            if stage.next_stage is None
        ]

        if len(terminal_stages) != 1:
            raise WorkflowError(
                "A workflow must have exactly one terminal stage."
            )

        visited: set[str] = set()
        current = stages[0].id
        by_id = {stage.id: stage for stage in stages}

        while current is not None:
            if current in visited:
                raise WorkflowError(
                    f"Cycle detected at stage '{current}'."
                )
            visited.add(current)
            current = by_id[current].next_stage

        if visited != stage_ids:
            unreachable = ", ".join(
                sorted(stage_ids - visited)
            )
            raise WorkflowError(
                f"Unreachable stages found: {unreachable}"
            )

        return Workflow(
            name=name,
            version=version,
            description=description,
            directory=directory,
            stages=tuple(stages),
            runtime=runtime,
        )

    @classmethod
    def _parse_runtime(cls, raw) -> WorkflowRuntime:
        if raw is None:
            return WorkflowRuntime()

        if not isinstance(raw, dict):
            raise WorkflowError(
                "'runtime' must be a JSON object."
            )

        mcp_servers = cls._string_list(
            raw, "mcp_servers", default=[]
        )
        capabilities = cls._string_list(
            raw, "required_capabilities", default=[]
        )
        reconnaissance_tools = cls._string_list(
            raw, "reconnaissance_tools", default=[]
        )

        allowed_tools = None
        if "allowed_tools" in raw:
            allowed_tools = tuple(
                cls._string_list(
                    raw, "allowed_tools", default=[]
                )
            )

        if (
            allowed_tools is not None
            and reconnaissance_tools
            and not set(reconnaissance_tools).issubset(
                set(allowed_tools)
            )
        ):
            raise WorkflowError(
                "Every reconnaissance tool must also appear "
                "in runtime.allowed_tools."
            )

        return WorkflowRuntime(
            mcp_servers=tuple(mcp_servers),
            required_capabilities=tuple(capabilities),
            allowed_tools=allowed_tools,
            reconnaissance_tools=tuple(
                reconnaissance_tools
            ),
        )

    @staticmethod
    def _string_list(
        data: dict,
        key: str,
        default: list[str],
    ) -> list[str]:
        value = data.get(key, default)

        if not isinstance(value, list):
            raise WorkflowError(
                f"runtime.{key} must be an array of strings."
            )

        result = []
        seen = set()

        for item in value:
            if (
                not isinstance(item, str)
                or not item.strip()
            ):
                raise WorkflowError(
                    f"runtime.{key} must contain "
                    "non-empty strings."
                )

            item = item.strip()

            if item in seen:
                raise WorkflowError(
                    f"Duplicate entry in runtime.{key}: {item}"
                )

            seen.add(item)
            result.append(item)

        return result

    @staticmethod
    def _required_string(data: dict, key: str) -> str:
        value = data.get(key)
        if not isinstance(value, str) or not value.strip():
            raise WorkflowError(
                f"Missing or invalid required field: '{key}'."
            )
        return value.strip()
