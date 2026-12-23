
from __future__ import annotations

import argparse
import json
import sys

from pathlib import Path

from core.agent_controller import (
    AgentController,
    AgentControllerError,
)
from core.database import Database
from core.execution_engine import (
    ExecutionEngine,
    ExecutionError,
    SimulatedWorker,
)
from core.mcp_cli import run_mcp_cli
from core.skill_cli import run_skill_cli
from core.task_manager import TaskManager
from core.tool_registry import ToolRegistryError
from core.verification.verifiers import create_builtin_registry
from core.workflow_loader import WorkflowLoader, WorkflowError


def build_paths(root: Path) -> dict[str, Path]:
    return {
        "root": root,
        "config": root / "config.toml",
        "workflows": root / "workflows",
        "tasks_active": root / "tasks" / "active",
        "tasks_completed": root / "tasks" / "completed",
        "database": root / "database" / "brain.db",
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Brain - a filesystem-defined, "
            "Python-controlled agent runtime."
        )
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=Path(__file__).resolve().parent,
    )

    sub = parser.add_subparsers(
        dest="command",
        required=True,
    )

    sub.add_parser("workflows")

    inspect_parser = sub.add_parser("inspect")
    inspect_parser.add_argument("workflow_name")

    mcp = sub.add_parser(
        "mcp",
        help="Manage MCP connections and discover tools.",
    )
    mcp_sub = mcp.add_subparsers(
        dest="mcp_command",
        required=True,
    )
    mcp_sub.add_parser("list")

    mcp_tools = mcp_sub.add_parser("tools")
    mcp_tools.add_argument("server", nargs="?")

    skills = sub.add_parser(
        "skills",
        help="Discover and load filesystem-based skills.",
    )
    skills_sub = skills.add_subparsers(
        dest="skills_command",
        required=True,
    )
    skills_sub.add_parser("list")

    skill_show = skills_sub.add_parser("show")
    skill_show.add_argument("name")

    skill_load = skills_sub.add_parser("load")
    skill_load.add_argument("name")
    skill_load.add_argument(
        "--reference",
        action="append",
        default=[],
    )

    skill_recommend = skills_sub.add_parser("recommend")
    skill_recommend.add_argument("request")

    task = sub.add_parser("task")
    task_sub = task.add_subparsers(
        dest="task_command",
        required=True,
    )

    create = task_sub.add_parser("create")
    create.add_argument("--workflow", required=True)
    create.add_argument("--request", required=True)

    task_sub.add_parser("list")

    show = task_sub.add_parser("show")
    show.add_argument("task_id")

    run = task_sub.add_parser("run")
    run.add_argument("task_id")
    run.add_argument(
        "--simulate",
        action="store_true",
        help="Use a fake worker; no model or project changes.",
    )
    run.add_argument("--max-stages", type=int)

    resume = task_sub.add_parser("resume")
    resume.add_argument("task_id")
    resume.add_argument("--simulate", action="store_true")
    resume.add_argument("--max-stages", type=int)

    task_sub.add_parser(
        "recover",
        help="Recover tasks left RUNNING by an interrupted process.",
    )

    stage_runs = task_sub.add_parser("stage-runs")
    stage_runs.add_argument("task_id")

    args = parser.parse_args()
    paths = build_paths(args.root.resolve())

    try:
        if args.command == "mcp":
            return run_mcp_cli(
                paths["root"],
                args.mcp_command,
                getattr(args, "server", None),
            )

        if args.command == "skills":
            return run_skill_cli(
                paths["root"],
                args.skills_command,
                getattr(args, "name", None),
                getattr(args, "reference", None),
                getattr(args, "request", None),
            )

        loader = WorkflowLoader(paths["workflows"])

        if args.command == "workflows":
            items = loader.discover()

            if not items:
                print("No workflows found.")

            for workflow in items:
                print(
                    f"{workflow.name} (v{workflow.version})\n"
                    f"  {workflow.description}\n"
                    f"  Stages: {len(workflow.stages)}\n"
                    f"  MCP servers: "
                    f"{', '.join(workflow.runtime.mcp_servers) or '[none]'}"
                )
            return 0

        if args.command == "inspect":
            workflow = loader.load(args.workflow_name)

            print(
                f"{workflow.name} (v{workflow.version})\n"
                f"{workflow.description}\n"
            )

            print("Runtime:")
            print(
                "  Required capabilities: "
                + (
                    ", ".join(
                        workflow.runtime.required_capabilities
                    )
                    or "[none]"
                )
            )
            print(
                "  MCP servers: "
                + (
                    ", ".join(workflow.runtime.mcp_servers)
                    or "[none]"
                )
            )
            print(
                "  Tool allowlist: "
                + (
                    ", ".join(workflow.runtime.allowed_tools)
                    if workflow.runtime.allowed_tools is not None
                    else "[global permissions]"
                )
            )

            print("\nStages:")
            for index, stage in enumerate(
                workflow.stages, 1
            ):
                print(
                    f"{index}. {stage.id}\n"
                    f"   Instructions: {stage.instructions}\n"
                    f"   Next: {stage.next_stage or '[terminal]'}"
                )
            return 0

        db = Database(paths["database"])

        try:
            manager = TaskManager(
                db,
                loader,
                paths["tasks_active"],
            )
            engine = ExecutionEngine(
                db,
                manager,
                loader,
                verifier_registry=create_builtin_registry(),
                workspace_root=paths["root"],
            )

            if args.task_command == "create":
                task_data = manager.create_task(
                    args.workflow,
                    args.request,
                )
                print(
                    f"Task created.\n"
                    f"ID: {task_data['id']}\n"
                    f"Workflow: {task_data['workflow_name']} "
                    f"(v{task_data['workflow_version']})\n"
                    f"Status: {task_data['status']}\n"
                    f"Current stage: {task_data['current_stage']}\n"
                    f"Task folder: {task_data['task_dir']}"
                )
                return 0

            if args.task_command == "list":
                items = manager.list_tasks()

                if not items:
                    print("No tasks found.")

                for task_data in items:
                    print(
                        f"{task_data['id']} | "
                        f"{task_data['status']} | "
                        f"{task_data['workflow_name']} | "
                        f"{task_data['current_stage']}"
                    )
                return 0

            if args.task_command == "show":
                task_data = manager.get_task(args.task_id)

                if task_data is None:
                    print(
                        f"Task not found: {args.task_id}",
                        file=sys.stderr,
                    )
                    return 1

                print(json.dumps(task_data, indent=2))
                return 0

            if args.task_command in {"run", "resume"}:
                task_data = manager.get_task(args.task_id)

                if task_data is None:
                    print(
                        f"Task not found: {args.task_id}",
                        file=sys.stderr,
                    )
                    return 1

                if args.task_command == "resume":
                    if task_data["status"] == "RUNNING":
                        count = engine.recover_interrupted()
                        print(
                            f"Recovered {count} interrupted task(s)."
                        )

                if args.simulate:
                    result = engine.run(
                        args.task_id,
                        SimulatedWorker(),
                        max_stages=args.max_stages,
                    )
                    print(
                        f"Task {result['status']}. "
                        f"Current stage: "
                        f"{result['current_stage'] or '[none]'}"
                    )
                    print(
                        "SIMULATION ONLY: no model was called "
                        "and no project files were changed."
                    )
                else:
                    controller = AgentController(
                        brain_root=paths["root"],
                        config_path=paths["config"],
                        engine=engine,
                        workflow_loader=loader,
                    )

                    print(
                        f"Starting Brain task {args.task_id}..."
                    )

                    result = controller.run(
                        args.task_id,
                        max_stages=args.max_stages,
                    )

                    print(
                        f"Task {result['status']}. "
                        f"Current stage: "
                        f"{result['current_stage'] or '[none]'}"
                    )

                return (
                    0 if result["status"] == "COMPLETED"
                    else 1
                )

            if args.task_command == "recover":
                count = engine.recover_interrupted()
                print(
                    f"Recovered {count} interrupted task(s)."
                )
                return 0

            if args.task_command == "stage-runs":
                print(
                    json.dumps(
                        engine.stage_runs(args.task_id),
                        indent=2,
                    )
                )
                return 0

        finally:
            db.close()

    except (
        WorkflowError,
        ExecutionError,
        AgentControllerError,
        ToolRegistryError,
        ValueError,
        OSError,
    ) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
