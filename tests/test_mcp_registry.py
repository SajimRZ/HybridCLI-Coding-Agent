import anyio

from pathlib import Path

from core.mcp_manager import MCPClientManager
from core.tool_registry import ToolRegistry


async def main():
    root = Path(__file__).resolve().parent.parent

    manager = MCPClientManager(
        root / "config.toml"
    )

    try:
        await manager.connect_enabled({"godot"})

        if "godot" not in manager.connections:
            print("Godot MCP failed to connect.")
            print(manager.failures.get("godot", "Unknown error."))
            return

        registry = ToolRegistry(
            root / "config.toml"
        )

        godot_tools = manager.get_tools("godot")

        registry.register_mcp_tools(
            "godot",
            godot_tools,
        )

        print(f"Discovered: {len(godot_tools)}")
        print(f"Registered: {len(registry.list_tools())}")

        print("\nFirst 10 registered tools:")

        for tool in registry.list_tools()[:10]:
            print(f"  {tool.tool_id}")

    finally:
        await manager.close()


if __name__ == "__main__":
    anyio.run(main)