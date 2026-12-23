import json
import os
import tempfile
import unittest
from pathlib import Path

from core.execution_engine import StageResult
from core.verification.models import VerificationContext, VerificationStatus, VerifierSpec
from core.verification.registry import VerifierRegistry
from core.verification.runner import run_verifiers
from core.verification.verifiers.json_schema import JsonSchemaVerifier


def _ctx(stage_dir: Path, *, config: dict) -> VerificationContext:
    return VerificationContext(
        task_id="task-1",
        workflow_name="demo",
        workflow_version="1.0",
        stage_id="analyze",
        attempt=1,
        task_dir=str(stage_dir.parent.parent),
        stage_dir=str(stage_dir),
        workspace_root=None,
        user_request="test",
        stage_result=StageResult(status="COMPLETED", summary="ok", data={}),
        stage_output={"status": "COMPLETED"},
        verifier_config=config,
    )


SCHEMA = {
    "type": "object",
    "properties": {
        "status": {"type": "string"},
        "count": {"type": "integer"},
    },
    "required": ["status", "count"],
    "additionalProperties": False,
}


class JsonSchemaVerifierTests(unittest.TestCase):
    def test_valid_json_passes(self):
        with tempfile.TemporaryDirectory() as td:
            stage = Path(td)
            (stage / "out.json").write_text(json.dumps({"status": "ok", "count": 2}), encoding="utf-8")
            result = JsonSchemaVerifier().verify(_ctx(stage, config={"path": "out.json", "schema": SCHEMA}))
            self.assertEqual(result.status, VerificationStatus.PASSED)

    def test_schema_violation_fails(self):
        with tempfile.TemporaryDirectory() as td:
            stage = Path(td)
            (stage / "out.json").write_text(json.dumps({"status": "ok", "count": "two"}), encoding="utf-8")
            result = JsonSchemaVerifier().verify(_ctx(stage, config={"path": "out.json", "schema": SCHEMA}))
            self.assertEqual(result.status, VerificationStatus.FAILED)
            self.assertGreater(result.checks[0].details["error_count"], 0)
            self.assertTrue(any(e["path"] == "count" for e in result.checks[0].details["errors"]))

    def test_malformed_json_is_error(self):
        with tempfile.TemporaryDirectory() as td:
            stage = Path(td)
            (stage / "out.json").write_text("{not json", encoding="utf-8")
            result = JsonSchemaVerifier().verify(_ctx(stage, config={"path": "out.json", "schema": SCHEMA}))
            self.assertEqual(result.status, VerificationStatus.ERROR)
            self.assertIn("Malformed JSON", result.summary)

    def test_missing_artifact_fails(self):
        with tempfile.TemporaryDirectory() as td:
            stage = Path(td)
            result = JsonSchemaVerifier().verify(_ctx(stage, config={"path": "missing.json", "schema": SCHEMA}))
            self.assertEqual(result.status, VerificationStatus.FAILED)
            self.assertIn("not found", result.summary)

    def test_invalid_schema_errors(self):
        with tempfile.TemporaryDirectory() as td:
            stage = Path(td)
            (stage / "out.json").write_text("{}", encoding="utf-8")
            bad_schema = {"type": "definitely-not-a-json-schema-type"}
            result = JsonSchemaVerifier().verify(_ctx(stage, config={"path": "out.json", "schema": bad_schema}))
            self.assertEqual(result.status, VerificationStatus.ERROR)
            self.assertIn("Invalid json_schema configuration", result.summary)

    def test_invalid_config_errors(self):
        with tempfile.TemporaryDirectory() as td:
            stage = Path(td)
            result = JsonSchemaVerifier().verify(_ctx(stage, config={"path": "out.json"}))
            self.assertEqual(result.status, VerificationStatus.ERROR)
            self.assertIn("schema", result.summary)

    def test_absolute_path_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            stage = Path(td)
            abs_path = str((stage / "out.json").resolve())
            result = JsonSchemaVerifier().verify(_ctx(stage, config={"path": abs_path, "schema": SCHEMA}))
            self.assertEqual(result.status, VerificationStatus.ERROR)
            self.assertIn("relative path", result.summary)

    def test_traversal_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            stage = Path(td)
            result = JsonSchemaVerifier().verify(_ctx(stage, config={"path": "../out.json", "schema": SCHEMA}))
            self.assertEqual(result.status, VerificationStatus.ERROR)

    @unittest.skipUnless(hasattr(os, "symlink"), "symlink not supported")
    def test_symlink_escape_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            stage = root / "stage"
            outside = root / "outside"
            stage.mkdir(); outside.mkdir()
            (outside / "out.json").write_text('{"status":"ok","count":1}', encoding="utf-8")
            link = stage / "out.json"
            try:
                link.symlink_to(outside / "out.json")
            except (OSError, NotImplementedError) as exc:
                self.skipTest(f"symlink creation not permitted: {exc}")
            result = JsonSchemaVerifier().verify(_ctx(stage, config={"path": "out.json", "schema": SCHEMA}))
            self.assertEqual(result.status, VerificationStatus.ERROR)
            self.assertIn("symlink", result.summary.lower())

    def test_registry_and_runner_integration(self):
        with tempfile.TemporaryDirectory() as td:
            stage = Path(td)
            (stage / "out.json").write_text(json.dumps({"status": "ok", "count": 1}), encoding="utf-8")
            reg = VerifierRegistry()
            reg.register(JsonSchemaVerifier())
            report = run_verifiers(
                specs=[VerifierSpec(name="json_schema", config={"path": "out.json", "schema": SCHEMA})],
                context=_ctx(stage, config={}),
                registry=reg,
            )
            self.assertEqual(report.status, VerificationStatus.PASSED)
            self.assertEqual(report.results[0].verifier, "json_schema")


if __name__ == "__main__":
    unittest.main()
