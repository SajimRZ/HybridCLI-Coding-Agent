
from __future__ import annotations

import os
import shutil
import tomllib

from contextlib import AsyncExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import Any


class MCPManagerError(RuntimeError):
    """Raised when MCP configuration or connection handling fails."""


@dataclass(frozen=True)
class MCPServerConfig:
    name: str
    enabled: bool
    transport: str
    command: str
    args: tuple[str, ...]
    env: dict[str, str]


@dataclass
class MCPConnection:
    name: str
    client: Any
    tools: list[dict[str, Any]]


class MCPClientManager:
    """
    Owns MCP client sessions and their server subprocesses.

    The official MCP SDK handles protocol communication.
    Brain owns configuration, discovery and connection lifecycle.
    """

    def __init__(self, config_path: Path):
        self.config_path = config_path.resolve()
        self._stack = AsyncExitStack()

        self.connections: dict[str, MCPConnection] = {}
        self.failures: dict[str, str] = {}

    @staticmethod
    def _read_process_environment() -> dict[str, str]:
        """
        Pass only the environment needed to launch Node/npm on Windows.

        The MCP server does not automatically receive every environment
        variable or secret from Brain's parent process.
        """

        allowed = {
            "PATH",
            "SYSTEMROOT",
            "WINDIR",
            "TEMP",
            "TMP",
            "USERPROFILE",
            "APPDATA",
            "LOCALAPPDATA",
            "HOMEDRIVE",
            "HOMEPATH",
            "PATHEXT",
            "COMSPEC",
        }

        return {
            key: value
            for key, value in os.environ.items()
            if key.upper() in allowed
        }

    def load_servers(self) -> list[MCPServerConfig]:
        if not self.config_path.is_file():
            raise MCPManagerError(
                f"Configuration file not found: {self.config_path}"
            )

        try:
            with self.config_path.open("rb") as file:
                data = tomllib.load(file)
        except tomllib.TOMLDecodeError as exc:
            raise MCPManagerError(
                f"Invalid TOML configuration: {exc}"
            ) from exc

        mcp_config = data.get("mcp", {})
        raw_servers = mcp_config.get("servers", {})

        if not isinstance(raw_servers, dict):
            raise MCPManagerError(
                "mcp.servers must be a TOML table."
            )

        servers = []

        for name, raw in raw_servers.items():
            if not isinstance(raw, dict):
                raise MCPManagerError(
                    f"Invalid configuration for MCP server '{name}'."
                )

            enabled = raw.get("enabled", True)
            transport = raw.get("transport", "stdio")
            command = raw.get("command", "")
            args = raw.get("args", [])
            env = raw.get("env", {})

            if not isinstance(enabled, bool):
                raise MCPManagerError(
                    f"Server '{name}': enabled must be true or false."
                )

            if transport != "stdio":
                raise MCPManagerError(
                    f"Server '{name}': unsupported transport "
                    f"'{transport}'. This milestone supports stdio."
                )

            if not isinstance(command, str) or not command.strip():
                raise MCPManagerError(
                    f"Server '{name}': command is required."
                )

            if not isinstance(args, list) or not all(
                isinstance(item, str) for item in args
            ):
                raise MCPManagerError(
                    f"Server '{name}': args must be an array of strings."
                )

            if not isinstance(env, dict) or not all(
                isinstance(k, str) and isinstance(v, str)
                for k, v in env.items()
            ):
                raise MCPManagerError(
                    f"Server '{name}': env must contain string values."
                )

            servers.append(
                MCPServerConfig(
                    name=name,
                    enabled=enabled,
                    transport=transport,
                    command=command,
                    args=tuple(args),
                    env=env,
                )
            )

        return servers

    @staticmethod
    def _resolve_command(command: str) -> str:
        """
        Resolve executables using PATH.

        This is particularly important on Windows, where npx is
        commonly installed as npx.cmd rather than npx.exe.
        """

        resolved = shutil.which(command)

        if resolved is None:
            raise MCPManagerError(
                f"Cannot find executable '{command}' on PATH. "
                "Check your Node.js/npm installation."
            )

        return resolved

    @staticmethod
    def _tool_to_dict(tool: Any) -> dict[str, Any]:
        """
        Convert an SDK tool object into a plain Python dictionary.
        """

        if hasattr(tool, "model_dump"):
            raw = tool.model_dump(
                mode="json",
                by_alias=False,
            )
        else:
            raw = {
                "name": getattr(tool, "name", ""),
                "title": getattr(tool, "title", None),
                "description": getattr(tool, "description", ""),
                "input_schema": getattr(tool, "input_schema", {}),
            }

        schema = raw.get(
            "input_schema",
            raw.get("inputSchema", {}),
        )

        return {
            "name": raw.get("name", ""),
            "title": raw.get("title"),
            "description": raw.get("description", ""),
            "input_schema": schema or {},
        }

    async def connect_server(
        self,
        server: MCPServerConfig,
    ) -> MCPConnection:
        if server.transport != "stdio":
            raise MCPManagerError(
                f"Unsupported transport: {server.transport}"
            )

        # Import only when an MCP connection is requested.
        try:
            from mcp import Client, StdioServerParameters
        except ImportError as exc:
            raise MCPManagerError(
                "MCP SDK is not installed. Run: "
                'py -3.12 -m pip install "mcp>=2,<3"'
            ) from exc

        executable = self._resolve_command(server.command)

        process_env = self._read_process_environment()
        process_env.update(server.env)

        parameters = StdioServerParameters(
            command=executable,
            args=list(server.args),
            env=process_env,
        )

        client = Client(parameters)

        # Entering the context launches the server and establishes
        # the MCP session. AsyncExitStack owns its cleanup.
        client = await self._stack.enter_async_context(client)

        discovered_tools = []
        cursor = None

        # MCP list_tools supports pagination.
        while True:
            page = await client.list_tools(cursor=cursor)

            discovered_tools.extend(
                self._tool_to_dict(tool)
                for tool in page.tools
            )

            cursor = page.next_cursor

            if cursor is None:
                break

        connection = MCPConnection(
            name=server.name,
            client=client,
            tools=discovered_tools,
        )

        self.connections[server.name] = connection

        return connection

    async def connect_enabled(
        self,
        server_names: set[str] | None = None,
    ) -> None:
        servers = self.load_servers()

        if server_names is not None:
            configured_names = {server.name for server in servers}
            unknown = server_names - configured_names

            if unknown:
                raise MCPManagerError(
                    "Unknown MCP server(s): "
                    + ", ".join(sorted(unknown))
                )

        for server in servers:
            if not server.enabled:
                continue

            if server_names is not None and server.name not in server_names:
                continue

            try:
                await self.connect_server(server)

            except Exception as exc:
                self.failures[server.name] = (
                    f"{type(exc).__name__}: {exc}"
                )

    def get_tools(
        self,
        server_name: str | None = None,
    ) -> list[dict[str, Any]]:
        results = []

        for name, connection in self.connections.items():
            if server_name is not None and name != server_name:
                continue

            for tool in connection.tools:
                results.append({
                    "server": name,
                    **tool,
                })

        return results

    async def close(self) -> None:
        await self._stack.aclose()
        self.connections.clear()
