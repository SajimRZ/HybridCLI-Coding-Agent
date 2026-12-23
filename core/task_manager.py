
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path

from core.database import Database
from core.workflow_loader import WorkflowLoader


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class TaskManager:
    def __init__(
        self,
        database: Database,
        workflow_loader: WorkflowLoader,
        active_tasks_dir: Path,
    ):
        self.database = database
        self.workflow_loader = workflow_loader
        self.active_tasks_dir = active_tasks_dir

    def create_task(self, workflow_name: str, user_request: str) -> dict:
        if not user_request or not user_request.strip():
            raise ValueError("Task request cannot be empty.")

        workflow = self.workflow_loader.load(workflow_name)
        task_id = str(uuid.uuid4())
        now = utc_now()
        task_dir = self.active_tasks_dir / task_id
        task_dir.mkdir(parents=True, exist_ok=False)

        task_record = {
            "id": task_id,
            "workflow_name": workflow.name,
            "workflow_version": workflow.version,
            "user_request": user_request.strip(),
            "status": "QUEUED",
            "current_stage": workflow.first_stage.id,
            "task_dir": str(task_dir.resolve()),
            "created_at": now,
            "updated_at": now,
        }

        try:
            (task_dir / "task.json").write_text(
                json.dumps(task_record, indent=2),
                encoding="utf-8",
            )
            (task_dir / "request.md").write_text(
                f"# User request\n\n{user_request.strip()}\n",
                encoding="utf-8",
            )

            with self.database.connection:
                self.database.execute(
                    """
                    INSERT INTO tasks (
                        id, workflow_name, workflow_version, user_request,
                        status, current_stage, task_dir, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        task_id,
                        workflow.name,
                        workflow.version,
                        user_request.strip(),
                        "QUEUED",
                        workflow.first_stage.id,
                        str(task_dir.resolve()),
                        now,
                        now,
                    ),
                )
                self.database.execute(
                    """
                    INSERT INTO task_events (task_id, event_type, details, created_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (task_id, "TASK_CREATED", "Task created and queued.", now),
                )
        except Exception:
            # Avoid leaving an orphan task folder if persistence fails.
            for child in task_dir.iterdir():
                child.unlink()
            task_dir.rmdir()
            raise

        return task_record

    def list_tasks(self) -> list[dict]:
        rows = self.database.execute(
            "SELECT * FROM tasks ORDER BY created_at DESC"
        ).fetchall()
        return [dict(row) for row in rows]

    def get_task(self, task_id: str) -> dict | None:
        row = self.database.execute(
            "SELECT * FROM tasks WHERE id = ?", (task_id,)
        ).fetchone()
        if row is None:
            return None

        task = dict(row)
        events = self.database.execute(
            """
            SELECT event_type, details, created_at
            FROM task_events
            WHERE task_id = ?
            ORDER BY id
            """,
            (task_id,),
        ).fetchall()
        task["events"] = [dict(event) for event in events]
        return task

    def sync_task_file(self, task_id: str) -> None:
        task = self.get_task(task_id)
        if task is None:
            raise ValueError(f"Task not found: {task_id}")
        task.pop("events", None)
        task_path = Path(task["task_dir"]) / "task.json"
        task_path.write_text(json.dumps(task, indent=2), encoding="utf-8")
