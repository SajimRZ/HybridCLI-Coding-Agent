
from __future__ import annotations

import asyncio
import json
import tomllib
import inspect

from pathlib import Path
from typing import Any

from core.agent_harness import AgentHarness
from core.execution_engine import (
    ExecutionEngine,
    StageContext,
    StageResult,
)
from core.mcp_manager import MCPClientManager
from core.qwen_worker import QwenWorker
from core.skill_loader import SkillLoader
from core.skill_retriever import SkillRetriever
from core.skill_selector import SkillSelector
from core.tool_registry import (
    ToolPermissionError,
    ToolRegistry,
)
from core.workflow_loader import WorkflowLoader


class AgentControllerError(RuntimeError):
    pass


class AgentStageWorker:
    """Adapts AgentHarness to the ExecutionEngine Worker interface."""

    def __init__(
        self,
        worker: QwenWorker,
        registry: ToolRegistry,
        executor,
        selector: SkillSelector,
        max_turns: int,
        max_tool_calls: int,
        *,
        compact_tools: bool = True,
        full_schema_tools: int = 8,
        max_context_chars: int | None = None,
        skill_max_skills: int | None = None,
        skill_max_chars: int | None = None,
    ):
        self.worker = worker
        self.registry = registry
        self.executor = executor
        self.selector = selector
        self.max_turns = max_turns
        self.max_tool_calls = max_tool_calls
        self.compact_tools = compact_tools
        self.full_schema_tools = full_schema_tools
        self.max_context_chars = max_context_chars
        self.skill_max_skills = skill_max_skills
        self.skill_max_chars = skill_max_chars

    async def execute_stage(
        self,
        context: StageContext,
    ) -> StageResult:
        previous_outputs = json.dumps(
            context.previous_outputs,
            indent=2,
            ensure_ascii=False,
        )

        skill_context = self.selector.build_context(
            max_skills=self.skill_max_skills,
            max_chars=self.skill_max_chars,
        )

        stage_context = (
            f"# Workflow stage\n"
            f"Workflow: {context.workflow_name} "
            f"v{context.workflow_version}\n"
            f"Stage: {context.stage_id} "
            f"({context.stage_number}/{context.stage_count})\n\n"
            f"## Stage instructions\n"
            f"{context.instruction_text}\n\n"
            f"## Loaded skills\n"
            f"{skill_context or 'No skills loaded.'}\n\n"
            f"## Previous stage outputs\n"
            f"```json\n{previous_outputs}\n```\n\n"
            f"## Execution rules\n"
            f"- Follow the stage instructions.\n"
            f"- Use available MCP tools when necessary.\n"
            f"- Do not claim that an operation succeeded unless "
            f"you have checked its result.\n"
            f"- Do not claim independent verification merely "
            f"because you believe the work is complete.\n"
            f"- Report what you actually did and what remains."
        )

        harness = AgentHarness(
            registry=self.registry,
            executor=self.executor,
            worker=self.worker,
            max_turns=self.max_turns,
            max_tool_calls=self.max_tool_calls,
            compact_tools=self.compact_tools,
            full_schema_tools=self.full_schema_tools,
            max_context_chars=self.max_context_chars,
        )

        result = await harness.run(
            request=context.user_request,
            context=stage_context,
        )

        content = result.content or ""

        # Use the stage result as context for a later skill retrieval
        # round. Already-loaded skills are not loaded again.
        retrieval_error = None

        try:
            retrieval = self.selector.retrieve_additional(
                request=context.user_request,
                project_context=content,
            )
            if inspect.isawaitable(retrieval):
                await retrieval
        except Exception as exc:
            retrieval_error = f"{type(exc).__name__}: {exc}"

        successful = result.status == "COMPLETED"

        return StageResult(
            status="COMPLETED" if successful else "FAILED",
            summary=content[:2000] or (
                f"Stage {context.stage_id} finished "
                f"with status {result.status}."
            ),
            data={
                "harness_status": result.status,
                "content": content,
                "tool_calls": result.tool_calls,
                "turns": result.turns,
                "loaded_skills": sorted(
                    self.selector.loaded_names
                ),
                "skill_retrieval_error": retrieval_error,
            },
            error=None if successful else (
                f"Agent harness ended with status "
                f"{result.status}."
            ),
        )


class AgentController:
    """Coordinates one complete workflow task execution."""

    def __init__(
        self,
        brain_root: Path,
        config_path: Path,
        engine: ExecutionEngine,
        workflow_loader: WorkflowLoader,
    ):
        self.brain_root = brain_root.resolve()
        self.config_path = config_path.resolve()
        self.engine = engine
        self.workflow_loader = workflow_loader

        with self.config_path.open("rb") as file:
            self.config = tomllib.load(file)

    def run(
        self,
        task_id: str,
        max_stages: int | None = None,
    ) -> dict:
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(
                self.run_async(task_id, max_stages)
            )

        raise AgentControllerError(
            "AgentController.run() cannot be called inside "
            "an active event loop. Use await run_async()."
        )

    async def run_async(
        self,
        task_id: str,
        max_stages: int | None = None,
    ) -> dict:
        task = self.engine.manager.get_task(task_id)

        if task is None:
            raise AgentControllerError(
                f"Task not found: {task_id}"
            )

        if task["status"] in {"COMPLETED", "FAILED"}:
            raise AgentControllerError(
                f"Task is already {task['status']}."
            )

        workflow = self.workflow_loader.load(
            task["workflow_name"]
        )

        if workflow.version != task["workflow_version"]:
            raise AgentControllerError(
                "Workflow version changed since task creation."
            )

        runtime = workflow.runtime
        required_capabilities = set(
            runtime.required_capabilities
        )

        unsupported = required_capabilities - {"mcp"}
        if unsupported:
            raise AgentControllerError(
                "Unsupported required capabilities: "
                + ", ".join(sorted(unsupported))
            )

        if (
            "mcp" in required_capabilities
            and not runtime.mcp_servers
        ):
            raise AgentControllerError(
                "Workflow requires MCP but declares no MCP servers."
            )

        harness_config = self.config.get("harness", {})
        mcp_config = self.config.get("mcp", {})
        skills_config = self.config.get("skills", {})

        worker = QwenWorker(self.config_path)
        mcp_manager = None

        try:
            registry = ToolRegistry(
                self.config_path,
                timeout_seconds=harness_config.get(
                    "tool_timeout_seconds",
                    mcp_config.get(
                        "tool_timeout_seconds",
                        120,
                    ),
                ),
            )

            if runtime.mcp_servers:
                mcp_manager = MCPClientManager(
                    self.config_path
                )

                await mcp_manager.connect_enabled(
                    set(runtime.mcp_servers)
                )

                missing_servers = [
                    name
                    for name in runtime.mcp_servers
                    if name not in mcp_manager.connections
                ]

                if missing_servers:
                    failures = getattr(
                        mcp_manager,
                        "failures",
                        {},
                    )

                    details = "; ".join(
                        f"{name}: {failures.get(name, 'connection failed')}"
                        for name in missing_servers
                    )

                    raise AgentControllerError(
                        "Required MCP servers did not connect: "
                        + details
                    )

                for server_name in runtime.mcp_servers:
                    server_tools = [
                        tool
                        for tool in mcp_manager.get_tools(
                            server_name
                        )
                    ]

                    registry.register_mcp_tools(
                        server_name,
                        server_tools,
                    )

            self._validate_workflow_permissions(
                runtime.allowed_tools,
                runtime.reconnaissance_tools,
                registry,
            )

            registry.set_workflow_allowlist(
                None if runtime.allowed_tools is None
                else set(runtime.allowed_tools)
            )

            async def execute_mcp_tool(
                server_name: str,
                tool_name: str,
                arguments: dict[str, Any],
            ) -> Any:
                if mcp_manager is None:
                    raise AgentControllerError(
                        "An MCP tool was requested, "
                        "but this workflow has no MCP connection."
                    )

                connection = mcp_manager.connections.get(
                    server_name
                )

                if connection is None:
                    raise AgentControllerError(
                        f"MCP server is not connected: {server_name}"
                    )

                return await connection.client.call_tool(
                    tool_name,
                    arguments,
                )

            # Build the skill system once for this task.
            skill_loader = SkillLoader(
                self.brain_root,
                self.config_path,
            )
            skill_retriever = SkillRetriever(skill_loader)
            selector = SkillSelector(
                worker=worker,
                retriever=skill_retriever,
                prune_catalog_after_selection=skills_config.get(
                    "prune_catalog_after_selection", False
                ),
            )

            project_context = ""

            # Optional reconnaissance is deliberately separate
            # from normal stage execution. Its tool allowlist must
            # contain only tools suitable for read-only inspection.
            if runtime.reconnaissance_tools:
                registry.set_workflow_allowlist(
                    set(runtime.reconnaissance_tools)
                )

                reconnaissance = AgentHarness(
                    registry=registry,
                    executor=execute_mcp_tool,
                    worker=worker,
                    max_turns=harness_config.get(
                        "max_turns", 12
                    ),
                    max_tool_calls=harness_config.get(
                        "max_tool_calls", 8
                    ),
                )

                first_stage = workflow.first_stage
                first_instructions = (
                    workflow.directory
                    / first_stage.instructions
                ).read_text(encoding="utf-8")

                reconnaissance_result = await reconnaissance.run(
                    request=(
                        "Perform initial read-only reconnaissance "
                        "of the project. Inspect its structure and "
                        "relevant existing implementation. Do not "
                        "modify files. Report discovered systems, "
                        "relevant files, architecture, and unknowns."
                    ),
                    context=(
                        f"Workflow: {workflow.name}\n"
                        f"Objective: {task['user_request']}\n\n"
                        f"First-stage instructions:\n"
                        f"{first_instructions}"
                    ),
                )

                if reconnaissance_result.status != "COMPLETED":
                    raise AgentControllerError(
                        "Initial reconnaissance failed: "
                        f"{reconnaissance_result.status}"
                    )

                project_context = (
                    reconnaissance_result.content or ""
                )

            # Restore the workflow-wide allowlist after reconnaissance.
            registry.set_workflow_allowlist(
                None if runtime.allowed_tools is None
                else set(runtime.allowed_tools)
            )

            # Qwen chooses from the lightweight skill catalog.
            # Python retrieval supplements that selection.
            preparation = selector.prepare(
                request=task["user_request"],
                project_context=project_context,
            )
            if inspect.isawaitable(preparation):
                await preparation

            stage_worker = AgentStageWorker(
                worker=worker,
                registry=registry,
                executor=execute_mcp_tool,
                selector=selector,
                max_turns=harness_config.get(
                    "max_turns", 12
                ),
                max_tool_calls=harness_config.get(
                    "max_tool_calls", 8
                ),
                compact_tools=harness_config.get("compact_tools", True),
                full_schema_tools=harness_config.get(
                    "full_schema_tools", 8
                ),
                max_context_chars=harness_config.get("max_context_chars"),
                skill_max_skills=skills_config.get("max_skills"),
                skill_max_chars=skills_config.get("context_max_chars"),
            )

            return await self.engine.run_async(
                task_id,
                stage_worker,
                max_stages=max_stages,
            )

        finally:
            try:
                if mcp_manager is not None:
                    await mcp_manager.close()
            finally:
                await worker.close()

    @staticmethod
    def _validate_workflow_permissions(
        allowed_tools,
        reconnaissance_tools,
        registry: ToolRegistry,
    ) -> None:
        requested = set(allowed_tools or ())
        requested.update(reconnaissance_tools)

        for tool_id in sorted(requested):
            if tool_id not in registry.tools:
                raise AgentControllerError(
                    f"Workflow references unknown MCP tool: {tool_id}"
                )

            if not registry.policy.is_allowed(tool_id):
                raise ToolPermissionError(
                    f"Workflow requests a tool that is not "
                    f"globally permitted: {tool_id}"
                )

        for tool_id in reconnaissance_tools:
            if allowed_tools is not None and (
                tool_id not in set(allowed_tools)
            ):
                raise AgentControllerError(
                    f"Reconnaissance tool '{tool_id}' "
                    "is not in the workflow allowlist."
                )
