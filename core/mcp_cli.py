
from __future__ import annotations

import anyio
import json

from pathlib import Path

from core.mcp_manager import (
    MCPClientManager,
    MCPManagerError,
)


async def _run_mcp_command(
    root: Path,
    command: str,
    server_name: str | None,
) -> int:

    manager = MCPClientManager(root / "config.toml")

    try:
        selected = (
            {server_name}
            if server_name is not None
            else None
        )

        await manager.connect_enabled(selected)

        if command == "list":
            configured = manager.load_servers()

            if not configured:
                print("No MCP servers configured.")
                return 0

            for server in configured:
                if not server.enabled:
                    print(f"{server.name}: DISABLED")
                    continue

                if server.name in manager.connections:
                    connection = manager.connections[server.name]
                    print(
                        f"{server.name}: CONNECTED "
                        f"({len(connection.tools)} tools)"
                    )
                else:
                    error = manager.failures.get(
                        server.name,
                        "Not connected.",
                    )
                    print(f"{server.name}: FAILED")
                    print(f"  {error}")

            return 0 if not manager.failures else 1

        if command == "tools":
            tools = manager.get_tools(server_name)

            if not tools:
                print("No tools discovered.")
                return 0

            for tool in tools:
                print()
                print(f"[{tool['server']}] {tool['name']}")

                if tool.get("title"):
                    print(f"  Title: {tool['title']}")

                if tool.get("description"):
                    print(f"  Description: {tool['description']}")

                print("  Input schema:")
                print(
                    json.dumps(
                        tool["input_schema"],
                        indent=4,
                    )
                )

            if manager.failures:
                print("\nConnection failures:")
                for name, error in manager.failures.items():
                    print(f"  {name}: {error}")

            return 0 if tools else 1

        print(f"Unknown MCP command: {command}")
        return 2

    except MCPManagerError as exc:
        print(f"MCP error: {exc}")
        return 1

    finally:
        await manager.close()


def run_mcp_cli(
    root: Path,
    command: str,
    server_name: str | None = None,
) -> int:
    return anyio.run(
        _run_mcp_command,
        root,
        command,
        server_name,
    )
