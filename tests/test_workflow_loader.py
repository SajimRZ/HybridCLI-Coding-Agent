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

    def _write(self):
        (self.folder / "workflow.json").write_text(json.dumps(self.definition), encoding="utf-8")

    def test_load_valid_workflow(self):
        workflow = WorkflowLoader(self.workflows).load("demo")
        self.assertEqual(workflow.first_stage.id, "first")
        self.assertEqual(len(workflow.stages), 2)
        self.assertIsNone(workflow.verification)
        self.assertIsNone(workflow.stages[0].verification)

    def test_reject_unknown_next_stage(self):
        self.definition["stages"][0]["next"] = "missing"
        self._write()
        with self.assertRaises(WorkflowError):
            WorkflowLoader(self.workflows).load("demo")

    def test_reject_instruction_path_escape(self):
        self.definition["stages"][0]["instructions"] = "../outside.md"
        self._write()
        with self.assertRaises(WorkflowError):
            WorkflowLoader(self.workflows).load("demo")

    def test_workflow_level_enabled_verification(self):
        self.definition["verification"] = {
            "enabled": True,
            "verifiers": [
                {"name": "artifact_exists", "required": True, "config": {"path": "out.json", "kind": "file"}}
            ],
        }
        self._write()
        wf = WorkflowLoader(self.workflows).load("demo")
        self.assertIsNotNone(wf.verification)
        self.assertTrue(wf.verification.enabled)
        self.assertEqual(wf.verification.verifiers[0].name, "artifact_exists")
        self.assertEqual(wf.effective_verification("first"), wf.verification)

    def test_workflow_level_disabled_verification(self):
        self.definition["verification"] = {"enabled": False, "verifiers": []}
        self._write()
        wf = WorkflowLoader(self.workflows).load("demo")
        self.assertFalse(wf.verification.enabled)
        self.assertEqual(wf.verification.verifiers, ())

    def test_stage_inherits_workflow_defaults(self):
        self.definition["verification"] = {"enabled": True, "verifiers": [{"name": "artifact_exists"}]}
        self._write()
        wf = WorkflowLoader(self.workflows).load("demo")
        self.assertEqual(wf.effective_verification("last"), wf.verification)

    def test_stage_replaces_workflow_defaults(self):
        self.definition["verification"] = {"enabled": True, "verifiers": [{"name": "artifact_exists"}]}
        self.definition["stages"][1]["verification"] = {"enabled": True, "verifiers": [{"name": "json_schema", "config": {"path": "x.json", "schema": {"type": "object"}}}]}
        self._write()
        wf = WorkflowLoader(self.workflows).load("demo")
        self.assertEqual(wf.effective_verification("first").verifiers[0].name, "artifact_exists")
        self.assertEqual(wf.effective_verification("last").verifiers[0].name, "json_schema")

    def test_stage_explicitly_disables_verification(self):
        self.definition["verification"] = {"enabled": True, "verifiers": [{"name": "artifact_exists"}]}
        self.definition["stages"][0]["verification"] = {"enabled": False, "verifiers": []}
        self._write()
        wf = WorkflowLoader(self.workflows).load("demo")
        self.assertFalse(wf.effective_verification("first").enabled)
        self.assertTrue(wf.effective_verification("last").enabled)

    def test_stage_explicitly_enables_despite_disabled_workflow_default(self):
        self.definition["verification"] = {"enabled": False, "verifiers": []}
        self.definition["stages"][1]["verification"] = {"enabled": True, "verifiers": [{"name": "artifact_exists"}]}
        self._write()
        wf = WorkflowLoader(self.workflows).load("demo")
        self.assertFalse(wf.effective_verification("first").enabled)
        self.assertTrue(wf.effective_verification("last").enabled)

    def test_enabled_but_empty_configuration(self):
        self.definition["verification"] = {"enabled": True, "verifiers": []}
        self._write()
        wf = WorkflowLoader(self.workflows).load("demo")
        self.assertIsNotNone(wf.verification)
        self.assertTrue(wf.verification.enabled)
        self.assertEqual(len(wf.verification.verifiers), 0)

    def test_duplicate_verifier_rejected(self):
        self.definition["verification"] = {"enabled": True, "verifiers": [{"name": "artifact_exists"}, {"name": "artifact_exists"}]}
        self._write()
        with self.assertRaises(WorkflowError):
            WorkflowLoader(self.workflows).load("demo")

    def test_invalid_configuration_types_rejected(self):
        bads = [
            {"verification": []},
            {"verification": {"enabled": "yes", "verifiers": []}},
            {"verification": {"enabled": True, "verifiers": {}}},
            {"verification": {"enabled": True, "verifiers": [{"name": ""}]}},
            {"verification": {"enabled": True, "verifiers": [{"name": "x", "required": "yes"}]}},
            {"verification": {"enabled": True, "verifiers": [{"name": "x", "config": []}]}},
        ]
        for extra in bads:
            definition = json.loads(json.dumps(self.definition))
            if "verification" in extra:
                definition["verification"] = extra["verification"]
            (self.folder / "workflow.json").write_text(json.dumps(definition), encoding="utf-8")
            with self.assertRaises(WorkflowError):
                WorkflowLoader(self.workflows).load("demo")

    def test_unknown_verifier_name_accepted(self):
        self.definition["verification"] = {"enabled": True, "verifiers": [{"name": "my_custom_verifier", "required": False, "config": {"x": 1}}]}
        self._write()
        wf = WorkflowLoader(self.workflows).load("demo")
        self.assertEqual(wf.verification.verifiers[0].name, "my_custom_verifier")

    def test_existing_loader_behavior_still_rejects_bad_next(self):
        # Regression guard alongside new features.
        self.definition["stages"][0]["next"] = "nope"
        self._write()
        with self.assertRaises(WorkflowError):
            WorkflowLoader(self.workflows).load("demo")


if __name__ == "__main__":
    unittest.main()
