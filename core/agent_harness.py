from __future__ import annotations

import json

from dataclasses import dataclass
from typing import Any, Protocol

from core.tool_registry import (
    ToolRegistry,
    ToolRegistryError,
    ToolExecutor,
)


class WorkerProtocol(Protocol):
    async def respond(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> dict[str, Any]:
        ...


@dataclass
class HarnessResult:
    status: str
    content: str
    tool_calls: int
    turns: int


class AgentHarness:
    def __init__(
        self,
        registry: ToolRegistry,
        executor: ToolExecutor,
        worker: WorkerProtocol,
        max_turns: int = 12,
        max_tool_calls: int = 8,
        *,
        compact_tools: bool = True,
        full_schema_tools: int = 8,
        max_context_chars: int | None = None,
    ):
        self.registry = registry
        self.executor = executor
        self.worker = worker
        self.max_turns = max_turns
        self.max_tool_calls = max_tool_calls
        self.compact_tools = compact_tools
        self.full_schema_tools = max(0, full_schema_tools)
        self.max_context_chars = max_context_chars
        self._used_tools: set[str] = set()
        self._recent_tools: list[str] = []

    @staticmethod
    def _serialize_result(result: Any) -> str:
        """
        Convert MCP results and ordinary Python values
        into safe, readable JSON text.
        """

        if hasattr(result, "model_dump"):
            result = result.model_dump(
                mode="json",
                exclude_none=True,
            )

        elif hasattr(result, "dict") and callable(result.dict):
            result = result.dict(exclude_none=True)

        elif hasattr(result, "__dict__"):
            result = vars(result)

        try:
            return json.dumps(
                result,
                ensure_ascii=False,
                default=str,
            )
        except (TypeError, ValueError):
            return json.dumps(str(result))

    @staticmethod
    def _parse_worker_response(
        response: dict[str, Any],
    ) -> dict[str, Any]:
        if not isinstance(response, dict):
            raise ValueError(
                "Worker response must be a JSON object."
            )

        response_type = response.get("type")

        if response_type == "final":
            content = response.get("content")

            if not isinstance(content, str):
                raise ValueError(
                    "Final response content must be a string."
                )

            return {
                "type": "final",
                "content": content,
            }

        if response_type == "tool_call":
            tool = response.get("tool")
            arguments = response.get("arguments")

            if not isinstance(tool, str) or not tool:
                raise ValueError(
                    "Tool request must contain a tool ID."
                )

            if not isinstance(arguments, dict):
                raise ValueError(
                    "Tool request arguments must be an object."
                )

            return {
                "type": "tool_call",
                "tool": tool,
                "arguments": arguments,
            }

        raise ValueError(
            "Worker response type must be "
            "'tool_call' or 'final'."
        )

    def _record_tool_call(self, tool_id: str) -> None:
        """Track a tool the model asked for, so it can get full schema next turn."""
        self._used_tools.add(tool_id)
        self._recent_tools.append(tool_id)

    def _tools_for_turn(self) -> list[dict[str, Any]]:
        """Build the dynamic tool list for the next model turn.

        All allowed tools are described compactly. Tools the model has
        recently called are promoted to full schema so it has precise
        argument details for the tools it is actually using.
        """
        by_id: dict[str, dict[str, Any]] = {
            tool["id"]: tool
            for tool in self.registry.describe_tools(compact=self.compact_tools)
        }
        for tool_id in self._recent_tools[-self.full_schema_tools:]:
            full = self.registry.describe_tools(
                compact=False, tool_ids=[tool_id]
            )
            if full:
                by_id[tool_id] = full[0]
        return list(by_id.values())

    def _prune_messages(
        self, messages: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """Drop oldest tool/assistant messages to stay under a char budget.

        The system prompt (index 0) and the latest user message are
        always kept. Returns the input unchanged when no budget is set.
        """
        if self.max_context_chars is None or self.max_context_chars <= 0:
            return messages

        total = sum(
            len(str(message.get("content", ""))) for message in messages
        )
        if total <= self.max_context_chars:
            return messages

        protected: set[int] = set()
        if messages and messages[0].get("role") == "system":
            protected.add(0)
        for index in range(len(messages) - 1, -1, -1):
            if messages[index].get("role") == "user":
                protected.add(index)
                break

        result = list(messages)
        while total > self.max_context_chars and len(result) > 1:
            dropped = False
            for index in range(len(result)):
                if index in protected:
                    continue
                total -= len(str(result[index].get("content", "")))
                del result[index]
                dropped = True
                break
            if not dropped:
                break
        return result

    async def run(
        self,
        request: str,
        context: str = "",
    ) -> HarnessResult:

        messages: list[dict[str, Any]] = [
            {
                "role": "user",
                "content": request,
            }
        ]

        if context:
            messages.insert(
                0,
                {
                    "role": "system",
                    "content": context,
                },
            )

        tool_calls = 0

        for turn in range(1, self.max_turns + 1):

            messages = self._prune_messages(messages)

            response = await self.worker.respond(
                messages,
                self._tools_for_turn(),
            )

            try:
                response = self._parse_worker_response(
                    response
                )
            except ValueError as exc:
                return HarnessResult(
                    status="INVALID_WORKER_RESPONSE",
                    content=str(exc),
                    tool_calls=tool_calls,
                    turns=turn,
                )

            if response["type"] == "final":
                return HarnessResult(
                    status="COMPLETED",
                    content=response["content"],
                    tool_calls=tool_calls,
                    turns=turn,
                )

            if tool_calls >= self.max_tool_calls:
                return HarnessResult(
                    status="TOOL_CALL_LIMIT",
                    content=(
                        "Maximum tool-call limit reached. "
                        "No additional tools were executed."
                    ),
                    tool_calls=tool_calls,
                    turns=turn,
                )

            tool_id = response["tool"]
            arguments = response["arguments"]
            self._record_tool_call(tool_id)

            messages.append(
                {
                    "role": "assistant",
                    "content": json.dumps(
                        response,
                        ensure_ascii=False,
                    ),
                }
            )

            try:
                result = await self.registry.execute(
                    tool_id,
                    arguments,
                    self.executor,
                )

                result_text = self._serialize_result(
                    result
                )

                tool_status = "success"

            except ToolRegistryError as exc:
                # The worker sees the failure and may
                # choose another action.
                result_text = json.dumps({
                    "error": str(exc),
                })

                tool_status = "error"

            tool_calls += 1

            messages.append(
                {
                    "role": "tool",
                    "name": tool_id,
                    "content": result_text,
                    "tool_status": tool_status,
                }
            )

        return HarnessResult(
            status="TURN_LIMIT",
            content=(
                "Maximum worker-turn limit reached "
                "without a final response."
            ),
            tool_calls=tool_calls,
            turns=self.max_turns,
        )

