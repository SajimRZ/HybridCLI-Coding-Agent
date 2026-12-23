
import json
import tempfile
import unittest
from pathlib import Path

from core.workflow_loader import WorkflowError, WorkflowLoader


class WorkflowLoaderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.workflows = self.root / "workflows"
        self.folder = self.workflows / "demo"
        self.folder.mkdir(parents=True)
        (self.folder / "first.md").write_text("# First", encoding="utf-8")
        (self.folder / "last.md").write_text("# Last", encoding="utf-8")
        self.definition = {
            "name": "demo",
            "version": "1.0",
            "description": "Test workflow",
            "stages": [
                {"id": "first", "instructions": "first.md", "next": "last"},
                {"id": "last", "instructions": "last.md", "next": None},
            ],
        }
        (self.folder / "workflow.json").write_text(
            json.dumps(self.definition), encoding="utf-8"
        )

    def tearDown(self):
        self.temp.cleanup()

    def test_load_valid_workflow(self):
        workflow = WorkflowLoader(self.workflows).load("demo")
        self.assertEqual(workflow.first_stage.id, "first")
        self.assertEqual(len(workflow.stages), 2)

    def test_reject_unknown_next_stage(self):
        self.definition["stages"][0]["next"] = "missing"
        (self.folder / "workflow.json").write_text(
            json.dumps(self.definition), encoding="utf-8"
        )
        with self.assertRaises(WorkflowError):
            WorkflowLoader(self.workflows).load("demo")

    def test_reject_instruction_path_escape(self):
        self.definition["stages"][0]["instructions"] = "../outside.md"
        (self.folder / "workflow.json").write_text(
            json.dumps(self.definition), encoding="utf-8"
        )
        with self.assertRaises(WorkflowError):
            WorkflowLoader(self.workflows).load("demo")


if __name__ == "__main__":
    unittest.main()
