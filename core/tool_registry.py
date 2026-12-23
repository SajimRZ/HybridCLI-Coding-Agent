from __future__ import annotations

import asyncio
import json
import tomllib

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable

from jsonschema import Draft202012Validator


class ToolRegistryError(Exception):
    pass


class ToolPermissionError(ToolRegistryError):
    pass


class ToolValidationError(ToolRegistryError):
    pass


@dataclass(frozen=True)
class ToolSpec:
    tool_id: str
    server: str
    name: str
    description: str
    input_schema: dict[str, Any]


ToolExecutor = Callable[
    [str, str, dict[str, Any]],
    Awaitable[Any],
]


class ToolPermissionPolicy:
    def __init__(self, config_path: Path):
        with config_path.open("rb") as file:
            config = tomllib.load(file)

        settings = config.get("permissions", {})

        self.allow_all = settings.get(
            "allow_all_tools", False
        )

        self.allowed_tools = set(
            settings.get("allowed_tools", [])
        )

        self.denied_tools = set(
            settings.get("denied_tools", [])
        )

    def authorize(self, tool_id: str) -> None:
        if tool_id in self.denied_tools:
            raise ToolPermissionError(
                f"Tool explicitly denied: {tool_id}"
            )

        if self.allow_all:
            return

        if tool_id not in self.allowed_tools:
            raise ToolPermissionError(
                f"Tool is not allowlisted: {tool_id}"
            )
    def is_allowed(self, tool_id: str) -> bool:
        if tool_id in self.denied_tools:
            return False

        return self.allow_all or tool_id in self.allowed_tools


class ToolRegistry:
    def __init__(
        self,
        config_path: Path,
        timeout_seconds: int = 120,
    ):
        self.tools: dict[str, ToolSpec] = {}
        self.policy = ToolPermissionPolicy(config_path)
        self.timeout_seconds = timeout_seconds
        self.workflow_allowlist: set[str] | None = None

    def register_mcp_tools(
        self,
        server_name: str,
        mcp_tools: list[Any],
    ) -> None:
        for tool in mcp_tools:

            if isinstance(tool, dict):
                name = tool.get("name")
                description = tool.get("description", "") or ""
                input_schema = tool.get(
                    "input_schema",
                    tool.get("inputSchema"),
                )
            else:
                name = getattr(tool, "name", None)
                description = getattr(tool, "description", "") or ""

                input_schema = getattr(
                    tool,
                    "inputSchema",
                    None,
                )

                if input_schema is None:
                    input_schema = getattr(
                        tool,
                        "input_schema",
                        None,
                    )

            if not name:
                raise ToolRegistryError(
                    f"Tool from {server_name} has no name."
                )

            if not isinstance(input_schema, dict):
                raise ToolRegistryError(
                    f"Tool {server_name}.{name} "
                    "has no valid input schema."
                )

            tool_id = f"{server_name}.{name}"

            if tool_id in self.tools:
                raise ToolRegistryError(
                    f"Duplicate tool ID: {tool_id}"
                )

            try:
                Draft202012Validator.check_schema(
                    input_schema
                )
            except Exception as exc:
                raise ToolRegistryError(
                    f"Invalid schema for {tool_id}: {exc}"
                ) from exc

            self.tools[tool_id] = ToolSpec(
                tool_id=tool_id,
                server=server_name,
                name=name,
                description=description,
                input_schema=input_schema,
            )

    def get(self, tool_id: str) -> ToolSpec:
        try:
            return self.tools[tool_id]
        except KeyError as exc:
            raise ToolRegistryError(
                f"Unknown tool: {tool_id}"
            ) from exc

    def list_tools(self) -> list[ToolSpec]:
        return sorted(
            self.tools.values(),
            key=lambda tool: tool.tool_id,
        )

    def validate_arguments(
        self,
        spec: ToolSpec,
        arguments: dict[str, Any],
    ) -> None:
        if not isinstance(arguments, dict):
            raise ToolValidationError(
                "Tool arguments must be a JSON object."
            )

        validator = Draft202012Validator(
            spec.input_schema
        )

        errors = sorted(
            validator.iter_errors(arguments),
            key=lambda error: list(error.absolute_path),
        )

        if errors:
            details = []

            for error in errors[:5]:
                path = ".".join(
                    str(part)
                    for part in error.absolute_path
                )

                location = path or "<root>"

                details.append(
                    f"{location}: {error.message}"
                )

            raise ToolValidationError(
                "Invalid arguments for "
                f"{spec.tool_id}: "
                + "; ".join(details)
            )

    async def execute(
        self,
        tool_id: str,
        arguments: dict[str, Any],
        executor: ToolExecutor,
    ) -> Any:
        spec = self.get(tool_id)

        # Permission check happens before execution.
        if not self.policy.is_allowed(tool_id):
            raise ToolPermissionError(
                f"Tool is not allowed by global permissions: {tool_id}"
            )

        workflow_allowlist = getattr(
            self,
            "workflow_allowlist",
            None,
        )

        if (
            workflow_allowlist is not None
            and tool_id not in workflow_allowlist
        ):
            raise ToolPermissionError(
                f"Tool is not allowed by this workflow: {tool_id}"
            )

        # Validate the arguments before contacting MCP.
        self.validate_arguments(spec, arguments)

        try:
            return await asyncio.wait_for(
                executor(
                    spec.server,
                    spec.name,
                    arguments,
                ),
                timeout=self.timeout_seconds,
            )

        except asyncio.TimeoutError as exc:
            raise ToolRegistryError(
                f"Tool timed out after "
                f"{self.timeout_seconds} seconds: "
                f"{tool_id}"
            ) from exc

    def describe_tools(self) -> list[dict[str, Any]]:
        return [
            {
                "id": tool.tool_id,
                "description": tool.description,
                "input_schema": tool.input_schema,
            }
            for tool in self.list_tools()
            if self.is_allowed(tool.tool_id)
        ]
    def set_workflow_allowlist(
        self,
        allowed_tools: set[str] | None,
    ) -> None:
        """
        Restrict this registry to the tools allowed by the active workflow.

        None means no additional workflow restriction.
        An empty set means the workflow may use no tools.
        Global permissions still apply.
        """
        self.workflow_allowlist = (
            None if allowed_tools is None else set(allowed_tools)
        )


    def is_allowed(self, tool_id: str) -> bool:
        if not self.policy.is_allowed(tool_id):
            return False

        workflow_allowlist = getattr(
            self,
            "workflow_allowlist",
            None,
        )

        if workflow_allowlist is not None:
            return tool_id in workflow_allowlist

        return True