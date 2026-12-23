import os
import tempfile
import unittest
from pathlib import Path

from core.execution_engine import StageResult
from core.verification.models import VerificationContext, VerificationStatus, VerifierSpec
from core.verification.registry import VerifierRegistry
from core.verification.runner import run_verifiers
from core.verification.verifiers.artifact_exists import ArtifactExistsVerifier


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


class ArtifactExistsVerifierTests(unittest.TestCase):
    def test_existing_file_passes(self):
        with tempfile.TemporaryDirectory() as td:
            stage = Path(td)
            (stage / "attempt_1_output.json").write_text("{}", encoding="utf-8")
            result = ArtifactExistsVerifier().verify(_ctx(stage, config={"path": "attempt_1_output.json", "kind": "file"}))
            self.assertEqual(result.status, VerificationStatus.PASSED)
            self.assertEqual(result.checks[0].details["is_file"], True)

    def test_missing_file_fails(self):
        with tempfile.TemporaryDirectory() as td:
            stage = Path(td)
            result = ArtifactExistsVerifier().verify(_ctx(stage, config={"path": "missing.txt"}))
            self.assertEqual(result.status, VerificationStatus.FAILED)
            self.assertIn("does not exist", result.summary)

    def test_existing_directory_passes(self):
        with tempfile.TemporaryDirectory() as td:
            stage = Path(td)
            (stage / "artifacts").mkdir()
            result = ArtifactExistsVerifier().verify(_ctx(stage, config={"path": "artifacts", "kind": "directory"}))
            self.assertEqual(result.status, VerificationStatus.PASSED)
            self.assertTrue(result.checks[0].details["is_dir"])

    def test_wrong_kind_fails(self):
        with tempfile.TemporaryDirectory() as td:
            stage = Path(td)
            (stage / "artifacts").mkdir()
            result = ArtifactExistsVerifier().verify(_ctx(stage, config={"path": "artifacts", "kind": "file"}))
            self.assertEqual(result.status, VerificationStatus.FAILED)
            self.assertIn("Expected file artifact", result.summary)

    def test_invalid_config_errors(self):
        with tempfile.TemporaryDirectory() as td:
            stage = Path(td)
            result = ArtifactExistsVerifier().verify(_ctx(stage, config={"path": ""}))
            self.assertEqual(result.status, VerificationStatus.ERROR)
            self.assertIn("non-empty string", result.error or "")

    def test_absolute_path_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            stage = Path(td)
            abs_path = str((stage / "x.txt").resolve())
            result = ArtifactExistsVerifier().verify(_ctx(stage, config={"path": abs_path}))
            self.assertEqual(result.status, VerificationStatus.ERROR)
            self.assertIn("relative path", result.summary)

    def test_traversal_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            stage = Path(td)
            result = ArtifactExistsVerifier().verify(_ctx(stage, config={"path": "../escape.txt"}))
            self.assertEqual(result.status, VerificationStatus.ERROR)
            self.assertIn("..", result.summary)

    @unittest.skipUnless(hasattr(os, "symlink"), "symlink not supported")
    def test_symlink_escape_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            stage = root / "stage"
            outside = root / "outside"
            stage.mkdir()
            outside.mkdir()
            (outside / "secret.txt").write_text("secret", encoding="utf-8")
            link = stage / "leak.txt"
            try:
                link.symlink_to(outside / "secret.txt")
            except (OSError, NotImplementedError) as exc:
                self.skipTest(f"symlink creation not permitted: {exc}")
            result = ArtifactExistsVerifier().verify(_ctx(stage, config={"path": "leak.txt"}))
            self.assertEqual(result.status, VerificationStatus.ERROR)
            self.assertIn("symlink", result.summary.lower())

    def test_registry_and_runner_integration(self):
        with tempfile.TemporaryDirectory() as td:
            stage = Path(td)
            (stage / "ok.json").write_text("{}", encoding="utf-8")
            reg = VerifierRegistry()
            reg.register(ArtifactExistsVerifier())
            report = run_verifiers(
                specs=[VerifierSpec(name="artifact_exists", config={"path": "ok.json", "kind": "file"})],
                context=_ctx(stage, config={}),
                registry=reg,
            )
            self.assertEqual(report.status, VerificationStatus.PASSED)
            self.assertEqual(report.results[0].verifier, "artifact_exists")


if __name__ == "__main__":
    unittest.main()
