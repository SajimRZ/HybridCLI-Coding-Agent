import unittest
from pathlib import Path

from core.execution_engine import StageResult
from core.verification.models import (
    StageVerificationReport,
    VerificationCheck,
    VerificationContext,
    VerificationResult,
    VerificationStatus,
    VerifierSpec,
    normalize_status,
)


class VerificationModelTests(unittest.TestCase):
    def test_normalize_status_accepts_enum_and_string(self):
        self.assertEqual(normalize_status(VerificationStatus.PASSED), VerificationStatus.PASSED)
        self.assertEqual(normalize_status("FAILED"), VerificationStatus.FAILED)

    def test_normalize_status_rejects_invalid(self):
        with self.assertRaises(ValueError):
            normalize_status("MAYBE")
        with self.assertRaises(TypeError):
            normalize_status(1)  # type: ignore[arg-type]

    def test_verification_check_valid_and_details_preserved(self):
        check = VerificationCheck(
            name="file_exists",
            status="PASSED",
            message="Found expected file",
            details={"path": "foo.txt", "size": 3},
        )
        self.assertEqual(check.status, VerificationStatus.PASSED)
        self.assertTrue(check.passed)
        self.assertEqual(check.details["path"], "foo.txt")
        self.assertEqual(check.details["size"], 3)

    def test_verification_check_invalid_status_rejected(self):
        with self.assertRaises(ValueError):
            VerificationCheck(name="x", status="NOPE", message="bad")

    def test_verification_result_valid_statuses_and_metadata(self):
        for status in ("PASSED", "FAILED", "ERROR", "SKIPPED"):
            result = VerificationResult(
                verifier="demo",
                status=status,
                checks=(VerificationCheck(name="c1", status="PASSED", message="ok"),),
                summary=f"status={status}",
                error="boom" if status == "ERROR" else None,
                metadata={"duration_ms": 5, "source": "test"},
            )
            self.assertEqual(result.status.value, status)
            self.assertEqual(result.metadata["duration_ms"], 5)
            self.assertEqual(result.checks[0].name, "c1")

    def test_stage_verification_report_unconfigured_vs_passed(self):
        unconfigured = StageVerificationReport(
            task_id="t1",
            stage_id="s1",
            attempt=1,
            status="SKIPPED",
            results=(),
            started_at="2026-01-01T00:00:00+00:00",
            finished_at="2026-01-01T00:00:01+00:00",
            configured=False,
            required_count=0,
            optional_count=0,
            blocking=False,
        )
        self.assertTrue(unconfigured.is_unconfigured)
        self.assertFalse(unconfigured.passed)

        passed = StageVerificationReport(
            task_id="t1",
            stage_id="s1",
            attempt=1,
            status="PASSED",
            results=(VerificationResult(verifier="v", status="PASSED", summary="ok"),),
            started_at="2026-01-01T00:00:00+00:00",
            finished_at="2026-01-01T00:00:01+00:00",
            configured=True,
            required_count=1,
            optional_count=0,
            blocking=False,
        )
        self.assertFalse(passed.is_unconfigured)
        self.assertTrue(passed.passed)

    def test_verifier_spec_defaults_and_validation(self):
        spec = VerifierSpec(name="artifact_exists")
        self.assertTrue(spec.required)
        self.assertEqual(spec.config, {})
        with self.assertRaises(ValueError):
            VerifierSpec(name="")

    def test_verification_context_holds_stage_result_and_config(self):
        sr = StageResult(status="COMPLETED", summary="ok", data={"x": 1})
        ctx = VerificationContext(
            task_id="task-1",
            workflow_name="demo",
            workflow_version="1.0",
            stage_id="verify",
            attempt=2,
            task_dir="/tmp/task",
            stage_dir="/tmp/task/stages/verify",
            workspace_root=None,
            user_request="do thing",
            stage_result=sr,
            stage_output={"status": "COMPLETED", "summary": "ok"},
            verifier_config={"path": "out.txt"},
        )
        self.assertIs(ctx.stage_result, sr)
        self.assertEqual(ctx.verifier_config["path"], "out.txt")
        self.assertEqual(ctx.attempt, 2)

    def test_context_rejects_bad_attempt(self):
        sr = StageResult(status="COMPLETED", summary="ok", data={})
        with self.assertRaises(ValueError):
            VerificationContext(
                task_id="t",
                workflow_name="w",
                workflow_version="1",
                stage_id="s",
                attempt=0,
                task_dir="t",
                stage_dir="s",
                workspace_root=None,
                user_request="r",
                stage_result=sr,
                stage_output={},
            )


if __name__ == "__main__":
    unittest.main()
