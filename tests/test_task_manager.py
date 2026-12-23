
import tempfile
import unittest
from pathlib import Path

from core.database import Database
from core.task_manager import TaskManager
from core.workflow_loader import WorkflowLoader


class TaskManagerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        workflows = self.root / "workflows" / "demo"
        workflows.mkdir(parents=True)
        (workflows / "workflow.json").write_text(
            """
            {
              "name": "demo",
              "version": "1.0",
              "description": "Test",
              "stages": [
                {"id": "start", "instructions": "start.md", "next": null}
              ]
            }
            """,
            encoding="utf-8",
        )
        (workflows / "start.md").write_text("# Start", encoding="utf-8")
        self.db = Database(self.root / "database" / "test.db")
        self.manager = TaskManager(
            self.db, WorkflowLoader(self.root / "workflows"), self.root / "tasks" / "active"
        )

    def tearDown(self):
        self.db.close()
        self.temp.cleanup()

    def test_create_and_retrieve_task(self):
        task = self.manager.create_task("demo", "Do the test task")
        saved = self.manager.get_task(task["id"])
        self.assertEqual(saved["status"], "QUEUED")
        self.assertEqual(saved["current_stage"], "start")
        self.assertEqual(len(saved["events"]), 1)
        self.assertTrue((Path(saved["task_dir"]) / "request.md").is_file())


if __name__ == "__main__":
    unittest.main()
