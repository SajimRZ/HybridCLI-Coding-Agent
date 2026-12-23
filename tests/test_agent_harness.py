import tempfile
import unittest

from pathlib import Path
from types import SimpleNamespace

from core.agent_harness import AgentHarness
from core.tool_registry import ToolRegistry


class FakeWorker:
    def __init__(self, responses):
        self.responses = list(responses)
        self.received_messages = []

    async def respond(self, messages, tools):
        self.received_messages.append(
            (messages.copy(), tools.copy())
        )

        if not self.responses:
            raise RuntimeError(
                "FakeWorker has no more responses."
            )

        return self.responses.pop(0)


class AgentHarnessTests(unittest.IsolatedAsyncioTestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.config_path = Path(self.temp_dir.name) / "config.toml"

        self.config_path.write_text(
            """
[permissions]
allow_all_tools = false
allowed_tools = ["godot.echo"]
denied_tools = []

[harness]
tool_timeout_seconds = 5
""",
            encoding="utf-8",
        )

        self.registry = ToolRegistry(
            self.config_path,
            timeout_seconds=5,
        )

        fake_tool = SimpleNamespace(
            name="echo",
            description="Returns the supplied message.",
            inputSchema={
                "type": "object",
                "properties": {
                    "message": {
                        "type": "string"
                    }
                },
                "required": ["message"],
                "additionalProperties": False,
            },
        )

        self.registry.register_mcp_tools(
            "godot",
            [fake_tool],
        )

    def tearDown(self):
        self.temp_dir.cleanup()

    async def test_tool_executes_and_worker_finishes(self):
        calls = []

        async def fake_executor(server, name, arguments):
            calls.append((server, name, arguments))
            return {"echoed": arguments["message"]}

        worker = FakeWorker([
            {
                "type": "tool_call",
                "tool": "godot.echo",
                "arguments": {
                    "message": "hello"
                },
            },
            {
                "type": "final",
                "content": "The tool returned hello.",
            },
        ])

        harness = AgentHarness(
            registry=self.registry,
            executor=fake_executor,
            worker=worker,
        )

        result = await harness.run("Test the echo tool.")

        self.assertEqual(result.status, "COMPLETED")
        self.assertEqual(result.tool_calls, 1)
        self.assertEqual(len(calls), 1)

        self.assertEqual(
            calls[0],
            (
                "godot",
                "echo",
                {"message": "hello"},
            ),
        )

        # The worker receives the actual tool result.
        second_messages = worker.received_messages[1][0]

        self.assertIn(
            '"echoed": "hello"',
            second_messages[-1]["content"],
        )

    async def test_denied_tool_is_not_executed(self):
        calls = []

        async def fake_executor(server, name, arguments):
            calls.append(name)
            return {}

        worker = FakeWorker([
            {
                "type": "tool_call",
                "tool": "godot.echo",
                "arguments": {
                    "message": "hello"
                },
            },
            {
                "type": "final",
                "content": "Permission was denied.",
            },
        ])

        # Remove the tool from the allowlist.
        self.registry.policy.allowed_tools.clear()

        harness = AgentHarness(
            registry=self.registry,
            executor=fake_executor,
            worker=worker,
        )

        result = await harness.run("Try the tool.")

        self.assertEqual(result.status, "COMPLETED")
        self.assertEqual(calls, [])

        second_messages = worker.received_messages[1][0]

        self.assertIn(
            "not allowlisted",
            second_messages[-1]["content"],
        )

    async def test_invalid_arguments_are_not_executed(self):
        calls = []

        async def fake_executor(server, name, arguments):
            calls.append(name)
            return {}

        worker = FakeWorker([
            {
                "type": "tool_call",
                "tool": "godot.echo",
                "arguments": {
                    "wrong_field": 123
                },
            },
            {
                "type": "final",
                "content": "The arguments were invalid.",
            },
        ])

        harness = AgentHarness(
            registry=self.registry,
            executor=fake_executor,
            worker=worker,
        )

        result = await harness.run("Try invalid arguments.")

        self.assertEqual(result.status, "COMPLETED")
        self.assertEqual(calls, [])

        second_messages = worker.received_messages[1][0]

        self.assertIn(
            "Invalid arguments",
            second_messages[-1]["content"],
        )

    async def test_unknown_tool_is_not_executed(self):
        calls = []

        async def fake_executor(server, name, arguments):
            calls.append(name)
            return {}

        worker = FakeWorker([
            {
                "type": "tool_call",
                "tool": "godot.does_not_exist",
                "arguments": {},
            },
            {
                "type": "final",
                "content": "The tool was unavailable.",
            },
        ])

        harness = AgentHarness(
            registry=self.registry,
            executor=fake_executor,
            worker=worker,
        )

        result = await harness.run("Try an unknown tool.")

        self.assertEqual(result.status, "COMPLETED")
        self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()