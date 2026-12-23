from __future__ import annotations

from typing import Any

from core.mcp_manager import (
    MCPClientManager,
    MCPManagerError,
)


class MCPToolExecutor:
    """
    Executes registry-approved tool calls through live MCP sessions.

    It does not decide permissions or validate arguments.
    Those responsibilities remain with ToolRegistry.
    """

    def __init__(self, manager: MCPClientManager):
        self.manager = manager

    async def __call__(
        self,
        server_name: str,
        tool_name: str,
        arguments: dict[str, Any],
    ) -> Any:

        connection = self.manager.connections.get(
            server_name
        )

        if connection is None:
            raise MCPManagerError(
                f"MCP server '{server_name}' is not connected."
            )

        return await connection.client.call_tool(
            tool_name,
            arguments,
        )