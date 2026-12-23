import unittest

from core.execution_engine import StageResult
from core.verification.models import (
    VerificationCheck,
    VerificationContext,
    VerificationResult,
    VerificationStatus,
    VerifierSpec,
)
from core.verification.registry import VerifierRegistry
from core.verification.runner import run_verifiers


def _ctx():
    return VerificationContext(
        task_id="task-1",
        workflow_name="demo",
        workflow_version="1.0",
        stage_id="verify",
        attempt=1,
        task_dir="C:/tmp/task",
        stage_dir="C:/tmp/task/stages/verify",
        workspace_root="C:/tmp/workspace",
        user_request="Do the thing",
        stage_result=StageResult(status="COMPLETED", summary="ok", data={"k": "v"}),
        stage_output={"status": "COMPLETED", "summary": "ok", "data": {"k": "v"}},
    )


class _StaticVerifier:
    def __init__(self, name: str, status: VerificationStatus, *, error: str | None = None):
        self.name = name
        self._status = status
        self._error = error

    def verify(self, context: VerificationContext) -> VerificationResult:
        checks = (
            VerificationCheck(
                name="check-1",
                status=self._status if self._status != VerificationStatus.ERROR else VerificationStatus.FAILED,
                message=f"result={self._status.value}",
                details={"stage_id": context.stage_id},
            ),
        )
        return VerificationResult(
            verifier=self.name,
            status=self._status,
            checks=() if self._status == VerificationStatus.SKIPPED else checks,
            summary=f"{self.name}:{self._status.value}",
            error=self._error,
        )


class _ExplodingVerifier:
    name = "boom"

    def verify(self, context: VerificationContext) -> VerificationResult:
        raise RuntimeError("kaboom")


class _BadReturnVerifier:
    name = "bad_return"

    def verify(self, context: VerificationContext):
        return {"status": "PASSED"}  # wrong type


class _ConfigCaptureVerifier:
    name = "capture"

    def __init__(self):
        self.seen = None

    def verify(self, context: VerificationContext) -> VerificationResult:
        self.seen = dict(context.verifier_config)
        return VerificationResult(verifier=self.name, status=VerificationStatus.PASSED, summary="ok")


class VerificationRunnerTests(unittest.TestCase):
    def test_all_required_verifiers_pass(self):
        reg = VerifierRegistry()
        reg.register(_StaticVerifier("a", VerificationStatus.PASSED))
        reg.register(_StaticVerifier("b", VerificationStatus.PASSED))
        report = run_verifiers(
            specs=[VerifierSpec(name="a", required=True), VerifierSpec(name="b", required=True)],
            context=_ctx(),
            registry=reg,
        )
        self.assertEqual(report.status, VerificationStatus.PASSED)
        self.assertTrue(report.configured)
        self.assertFalse(report.blocking)
        self.assertEqual(report.required_count, 2)
        self.assertEqual(report.optional_count, 0)
        self.assertEqual([r.status for r in report.results], [VerificationStatus.PASSED, VerificationStatus.PASSED])

    def test_required_verifier_fails_blocks(self):
        reg = VerifierRegistry()
        reg.register(_StaticVerifier("a", VerificationStatus.PASSED))
        reg.register(_StaticVerifier("b", VerificationStatus.FAILED))
        report = run_verifiers(
            specs=[VerifierSpec(name="a", required=True), VerifierSpec(name="b", required=True)],
            context=_ctx(),
            registry=reg,
        )
        self.assertEqual(report.status, VerificationStatus.FAILED)
        self.assertTrue(report.blocking)

    def test_required_verifier_error_blocks(self):
        reg = VerifierRegistry()
        reg.register(_StaticVerifier("a", VerificationStatus.ERROR, error="broken"))
        report = run_verifiers(
            specs=[VerifierSpec(name="a", required=True)],
            context=_ctx(),
            registry=reg,
        )
        self.assertEqual(report.status, VerificationStatus.FAILED)
        self.assertTrue(report.blocking)
        self.assertEqual(report.results[0].status, VerificationStatus.ERROR)
        self.assertEqual(report.results[0].error, "broken")

    def test_optional_failure_does_not_block(self):
        reg = VerifierRegistry()
        reg.register(_StaticVerifier("req", VerificationStatus.PASSED))
        reg.register(_StaticVerifier("opt", VerificationStatus.FAILED))
        report = run_verifiers(
            specs=[VerifierSpec(name="req", required=True), VerifierSpec(name="opt", required=False)],
            context=_ctx(),
            registry=reg,
        )
        self.assertEqual(report.status, VerificationStatus.PASSED)
        self.assertFalse(report.blocking)
        self.assertEqual(report.required_count, 1)
        self.assertEqual(report.optional_count, 1)
        self.assertEqual(report.results[1].status, VerificationStatus.FAILED)

    def test_optional_error_does_not_block(self):
        reg = VerifierRegistry()
        reg.register(_StaticVerifier("req", VerificationStatus.PASSED))
        reg.register(_StaticVerifier("opt", VerificationStatus.ERROR, error="oops"))
        report = run_verifiers(
            specs=[VerifierSpec(name="req", required=True), VerifierSpec(name="opt", required=False)],
            context=_ctx(),
            registry=reg,
        )
        self.assertEqual(report.status, VerificationStatus.PASSED)
        self.assertFalse(report.blocking)
        self.assertEqual(report.results[1].status, VerificationStatus.ERROR)

    def test_verifier_exception_becomes_error_result(self):
        reg = VerifierRegistry()
        reg.register(_ExplodingVerifier())
        report = run_verifiers(specs=[VerifierSpec(name="boom", required=True)], context=_ctx(), registry=reg)
        self.assertEqual(report.status, VerificationStatus.FAILED)
        self.assertTrue(report.blocking)
        self.assertEqual(report.results[0].status, VerificationStatus.ERROR)
        self.assertIn("RuntimeError", report.results[0].summary)
        self.assertIn("kaboom", report.results[0].summary)

    def test_bad_return_type_becomes_error_result(self):
        reg = VerifierRegistry()
        reg.register(_BadReturnVerifier())
        report = run_verifiers(specs=[VerifierSpec(name="bad_return", required=True)], context=_ctx(), registry=reg)
        self.assertEqual(report.results[0].status, VerificationStatus.ERROR)
        self.assertIn("expected VerificationResult", report.results[0].summary)

    def test_unknown_verifier_is_structured_error(self):
        reg = VerifierRegistry()
        report = run_verifiers(specs=[VerifierSpec(name="missing", required=True)], context=_ctx(), registry=reg)
        self.assertEqual(report.status, VerificationStatus.FAILED)
        self.assertTrue(report.blocking)
        self.assertEqual(report.results[0].verifier, "missing")
        self.assertEqual(report.results[0].status, VerificationStatus.ERROR)
        self.assertIn("Unknown verifier: missing", report.results[0].summary)

    def test_empty_verifier_list_is_unconfigured_skipped_not_passed(self):
        reg = VerifierRegistry()
        report = run_verifiers(specs=[], context=_ctx(), registry=reg)
        self.assertEqual(report.status, VerificationStatus.SKIPPED)
        self.assertFalse(report.configured)
        self.assertFalse(report.blocking)
        self.assertTrue(report.is_unconfigured)
        self.assertEqual(report.results, ())

    def test_required_skipped_does_not_pass(self):
        reg = VerifierRegistry()
        reg.register(_StaticVerifier("s", VerificationStatus.SKIPPED))
        report = run_verifiers(specs=[VerifierSpec(name="s", required=True)], context=_ctx(), registry=reg)
        self.assertEqual(report.status, VerificationStatus.FAILED)
        self.assertTrue(report.blocking)

    def test_verifier_specific_config_passed_to_context(self):
        reg = VerifierRegistry()
        capture = _ConfigCaptureVerifier()
        reg.register(capture)
        run_verifiers(
            specs=[VerifierSpec(name="capture", required=True, config={"path": "x.txt"})],
            context=_ctx(),
            registry=reg,
        )
        self.assertEqual(capture.seen, {"path": "x.txt"})


if __name__ == "__main__":
    unittest.main()
