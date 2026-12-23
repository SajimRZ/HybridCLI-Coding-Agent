"""ExecutionEngine integration tests for the independent Verification Engine."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from core.database import Database
from core.execution_engine import ExecutionEngine, StageContext, StageResult
from core.task_manager import TaskManager
from core.verification.models import (
    VerificationCheck,
    VerificationContext,
    VerificationResult,
    VerificationStatus,
)
from core.verification.persistence import (
    get_report_for_attempt,
    get_report_row_for_attempt,
    list_report_rows_for_task,
    report_artifact_path,
)
from core.verification.registry import VerifierRegistry
from core.verification.runner import run_verifiers
from core.workflow_loader import WorkflowLoader


class FakeWorker:
    def __init__(self, *, statuses=None, data=None, error=None, raise_exc=None, call_log=None):
        self.statuses = statuses or {}
        self.data = data or {}
        self.error = error
        self.raise_exc = raise_exc
        self.call_log = call_log
        self.contexts: list[StageContext] = []

    def execute_stage(self, context: StageContext) -> StageResult:
        self.contexts.append(context)
        if self.call_log is not None:
            self.call_log.append(("worker", context.stage_id))
        if self.raise_exc is not None:
            raise self.raise_exc
        status = self.statuses.get(context.stage_id, "COMPLETED")
        return StageResult(
            status,
            f"worker:{context.stage_id}",
            dict(self.data.get(context.stage_id, {"stage": context.stage_id, "ok": True})),
            self.error if status == "FAILED" else None,
        )


class FakeVerifier:
    def __init__(
        self,
        name: str,
        status: VerificationStatus | str = VerificationStatus.PASSED,
        *,
        raise_exc: Exception | None = None,
        invalid_return: object | None = None,
        call_log: list | None = None,
        on_verify=None,
    ):
        self.name = name
        self.status = status
        self.raise_exc = raise_exc
        self.invalid_return = invalid_return
        self.call_log = call_log
        self.on_verify = on_verify
        self.contexts: list[VerificationContext] = []

    def verify(self, context: VerificationContext) -> VerificationResult:
        self.contexts.append(context)
        if self.call_log is not None:
            self.call_log.append(("verifier", self.name, context.stage_id, context.attempt))
        if self.on_verify is not None:
            self.on_verify(context)
        if self.raise_exc is not None:
            raise self.raise_exc
        if self.invalid_return is not None:
            return self.invalid_return
        return VerificationResult(
            verifier=self.name,
            status=self.status,
            checks=(
                VerificationCheck(
                    name=f"{self.name}_check",
                    status=self.status,
                    message=f"{self.name} -> {self.status.value}",
                ),
            ),
            summary=f"{self.name}: {self.status.value}",
            error=f"{self.name} error" if self.status != VerificationStatus.PASSED else None,
        )


def verifier_spec(name: str, *, required: bool = True, config: dict | None = None) -> dict:
    spec = {"name": name, "required": required}
    if config is not None:
        spec["config"] = config
    return spec


def verification_config(specs: list[dict] | None = None, *, enabled: bool = True) -> dict:
    return {"enabled": enabled, "verifiers": specs if specs is not None else []}


class ExecutionEngineVerificationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.workflows = self.root / "workflows"
        self.db = Database(self.root / "database" / "test.db")
        self.loader = WorkflowLoader(self.workflows)
        self.manager = TaskManager(self.db, self.loader, self.root / "tasks" / "active")
        self.registry = VerifierRegistry()
        self.engine = ExecutionEngine(
            self.db,
            self.manager,
            self.loader,
            verifier_registry=self.registry,
            workspace_root=self.root,
        )

    def tearDown(self):
        self.db.close()
        self.temp.cleanup()

    def _write_workflow(self, definition: dict | None = None, *, name: str = "demo"):
        wf = self.workflows / name
        wf.mkdir(parents=True, exist_ok=True)
        if definition is None:
            definition = {
                "name": name,
                "version": "1.0",
                "description": "Verification integration test",
                "stages": [
                    {"id": "one", "instructions": "one.md", "next": "two"},
                    {"id": "two", "instructions": "two.md", "next": None},
                ],
            }
        (wf / "workflow.json").write_text(json.dumps(definition), encoding="utf-8")
        for instruction in ("one.md", "two.md"):
            (wf / instruction).write_text(f"# {instruction}", encoding="utf-8")
        return definition

    def _create_task(self, *, workflow_name: str = "demo", request: str = "Integration request"):
        return self.manager.create_task(workflow_name, request)

    def _run(self, task_id: str, worker: FakeWorker | None = None, *, max_stages: int | None = None):
        return self.engine.run(task_id, worker or FakeWorker(), max_stages)

    def _output_payload(self, task: dict, stage_id: str, attempt: int) -> dict:
        path = Path(task["task_dir"]) / "stages" / stage_id / f"attempt_{attempt}_output.json"
        self.assertTrue(path.is_file(), f"Missing worker output artifact: {path}")
        return json.loads(path.read_text(encoding="utf-8"))

    def _report_payload(self, task: dict, stage_id: str, attempt: int) -> dict | None:
        path = report_artifact_path(task["task_dir"], stage_id, attempt)
        if not path.is_file():
            return None
        return json.loads(path.read_text(encoding="utf-8"))

    def _events(self, task_id: str) -> list[dict]:
        return self.manager.get_task(task_id)["events"]

    def _event_types(self, task_id: str) -> list[str]:
        return [event["event_type"] for event in self._events(task_id)]

    def _stage_run(self, task_id: str, stage_id: str, attempt: int) -> dict:
        for row in self.engine.stage_runs(task_id):
            if row["stage_id"] == stage_id and row["attempt"] == attempt:
                return row
        raise AssertionError(f"Missing stage_run {stage_id}/{attempt}")

    # 1 & 2: unconfigured / disabled behavior
    def test_unconfigured_workflow_retains_existing_behavior(self):
        self._write_workflow()
        task = self._create_task()
        worker = FakeWorker()

        final = self._run(task["id"], worker)

        self.assertEqual(final["status"], "COMPLETED")
        self.assertEqual(final["current_stage"], "")
        self.assertEqual(len(worker.contexts), 2)
        self.assertIsNone(self._report_payload(task, "one", 1))
        self.assertIsNone(self._report_payload(task, "two", 1))
        self.assertEqual(list_report_rows_for_task(self.db, task["id"]), [])
        self.assertEqual(self._event_types(task["id"]).count("STAGE_COMPLETED"), 2)

    def test_disabled_verification_retains_existing_behavior(self):
        self._write_workflow({"name": "demo", "version": "1.0", "description": "disabled",
                              "verification": verification_config([verifier_spec("v")], enabled=False),
                              "stages": [
                                  {"id": "one", "instructions": "one.md", "next": "two"},
                                  {"id": "two", "instructions": "two.md", "next": None,
                                   "verification": verification_config([verifier_spec("v")], enabled=False)},
                              ]})
        task = self._create_task()
        verifier = FakeVerifier("v", VerificationStatus.FAILED)
        self.registry.register(verifier)

        final = self._run(task["id"])

        self.assertEqual(final["status"], "COMPLETED")
        self.assertEqual(verifier.contexts, [])
        self.assertIsNone(self._report_payload(task, "one", 1))

    # 3 & 4: lifecycle ordering and VerificationContext fidelity
    def test_verifier_runs_after_worker_and_output_persistence_with_real_context(self):
        self._write_workflow({
            "name": "demo", "version": "1.0", "description": "context",
            "verification": verification_config([
                verifier_spec("v", config={"expected": "yes"}),
            ]),
            "stages": [
                {"id": "one", "instructions": "one.md", "next": None},
            ],
        })
        task = self._create_task(request="User objective text")
        call_log: list = []
        observed: dict = {}

        def on_verify(context: VerificationContext):
            payload = self._output_payload(task, "one", context.attempt)
            run = self._stage_run(task["id"], "one", context.attempt)
            observed["artifact_matches_context"] = (payload == context.stage_output)
            observed["stage_run_status"] = run["status"]
            observed["stage_run_output_path"] = run["output_path"]
            observed["artifact_path"] = str(
                Path(task["task_dir"]) / "stages" / "one" / "attempt_1_output.json"
            )

        verifier = FakeVerifier("v", call_log=call_log, on_verify=on_verify)
        self.registry.register(verifier)
        worker = FakeWorker(data={"one": {"custom": 42}}, call_log=call_log)

        final = self._run(task["id"], worker)

        self.assertEqual(final["status"], "COMPLETED")
        self.assertEqual(call_log, [("worker", "one"), ("verifier", "v", "one", 1)])
        self.assertTrue(observed["artifact_matches_context"])
        self.assertEqual(observed["stage_run_status"], "COMPLETED")
        self.assertEqual(observed["stage_run_output_path"], observed["artifact_path"])

        ctx = verifier.contexts[0]
        self.assertEqual(ctx.task_id, task["id"])
        self.assertEqual(ctx.workflow_name, "demo")
        self.assertEqual(ctx.workflow_version, "1.0")
        self.assertEqual(ctx.stage_id, "one")
        self.assertEqual(ctx.attempt, 1)
        self.assertEqual(ctx.task_dir, task["task_dir"])
        self.assertEqual(ctx.stage_dir, str(Path(task["task_dir"]) / "stages" / "one"))
        self.assertEqual(Path(ctx.workspace_root), self.root)
        self.assertEqual(ctx.user_request, "User objective text")
        self.assertIsInstance(ctx.stage_result, StageResult)
        self.assertEqual(ctx.stage_result.status, "COMPLETED")
        self.assertEqual(ctx.stage_result.data, {"custom": 42})
        self.assertEqual(ctx.stage_output["status"], "COMPLETED")
        self.assertEqual(ctx.verifier_config, {"expected": "yes"})

    # 5: successful required verification allows advancement
    def test_successful_required_verification_allows_advancement(self):
        self._write_workflow({
            "name": "demo", "version": "1.0", "description": "pass",
            "verification": verification_config([verifier_spec("v")]),
            "stages": [
                {"id": "one", "instructions": "one.md", "next": "two"},
                {"id": "two", "instructions": "two.md", "next": None},
            ],
        })
        task = self._create_task()
        verifier = FakeVerifier("v", VerificationStatus.PASSED)
        self.registry.register(verifier)

        final = self._run(task["id"])

        self.assertEqual(final["status"], "COMPLETED")
        self.assertEqual(final["current_stage"], "")
        self.assertEqual(len(verifier.contexts), 2)
        self.assertEqual([c.stage_id for c in verifier.contexts], ["one", "two"])
        for stage in ("one", "two"):
            report = get_report_for_attempt(self.db, task["id"], stage, 1)
            self.assertIsNotNone(report)
            self.assertEqual(report.status, VerificationStatus.PASSED)
            self.assertTrue(report.configured)
            self.assertFalse(report.blocking)
            self.assertIsNotNone(self._report_payload(task, stage, 1))

    def _assert_blocked(self, task: dict, *, expected_event: str = "STAGE_VERIFICATION_FAILED"):
        final = self.manager.get_task(task["id"])
        self.assertEqual(final["status"], "FAILED")
        self.assertEqual(final["current_stage"], "one")
        self.assertIn(expected_event, self._event_types(task["id"]))
        run = self._stage_run(task["id"], "one", 1)
        self.assertEqual(run["status"], "FAILED")
        self.assertIn("Verification", run["error"] or "")
        # Original worker output is untouched.
        output = self._output_payload(task, "one", 1)
        self.assertEqual(output["status"], "COMPLETED")
        self.assertEqual(output["data"], {"stage": "one", "ok": True})
        self.assertIsNone(output["error"])

    def test_required_failed_blocks_advancement_and_persists_report(self):
        self._write_workflow({"name": "demo", "version": "1.0", "description": "fail",
                              "verification": verification_config([verifier_spec("v")]),
                              "stages": [
                                  {"id": "one", "instructions": "one.md", "next": "two"},
                                  {"id": "two", "instructions": "two.md", "next": None},
                              ]})
        task = self._create_task()
        verifier = FakeVerifier("v", VerificationStatus.FAILED)
        self.registry.register(verifier)
        worker = FakeWorker()

        final = self._run(task["id"], worker)

        self._assert_blocked(task)
        self.assertEqual([c.stage_id for c in worker.contexts], ["one"])
        report = get_report_for_attempt(self.db, task["id"], "one", 1)
        self.assertIsNotNone(report)
        self.assertEqual(report.status, VerificationStatus.FAILED)
        self.assertTrue(report.blocking)
        self.assertEqual(report.results[0].status, VerificationStatus.FAILED)
        payload = self._report_payload(task, "one", 1)
        self.assertEqual(payload["status"], "FAILED")
        self.assertTrue(payload["blocking"])
        reason = self._events(task["id"])[-1]["details"]
        self.assertIn("status=FAILED", reason)
        self.assertIn("attempt=1", reason)

    def test_required_error_blocks_advancement(self):
        self._write_workflow({"name": "demo", "version": "1.0", "description": "error",
                              "verification": verification_config([verifier_spec("v")]),
                              "stages": [
                                  {"id": "one", "instructions": "one.md", "next": "two"},
                                  {"id": "two", "instructions": "two.md", "next": None},
                              ]})
        task = self._create_task()
        self.registry.register(FakeVerifier("v", raise_exc=RuntimeError("boom")))

        self._run(task["id"])

        self._assert_blocked(task)
        report = get_report_for_attempt(self.db, task["id"], "one", 1)
        self.assertEqual(report.status, VerificationStatus.FAILED)
        self.assertTrue(report.blocking)
        self.assertEqual(report.results[0].status, VerificationStatus.ERROR)
        self.assertIn("boom", report.results[0].error)

    def test_required_skipped_blocks_advancement(self):
        self._write_workflow({"name": "demo", "version": "1.0", "description": "skip",
                              "verification": verification_config([verifier_spec("v")]),
                              "stages": [
                                  {"id": "one", "instructions": "one.md", "next": "two"},
                                  {"id": "two", "instructions": "two.md", "next": None},
                              ]})
        task = self._create_task()
        self.registry.register(FakeVerifier("v", VerificationStatus.SKIPPED))

        self._run(task["id"])

        self._assert_blocked(task)
        report = get_report_for_attempt(self.db, task["id"], "one", 1)
        self.assertEqual(report.results[0].status, VerificationStatus.SKIPPED)
        self.assertTrue(report.blocking)
        self.assertEqual(report.status, VerificationStatus.FAILED)

    def _assert_optional_non_blocking(self, status: VerificationStatus, *, raise_exc=None):
        self._write_workflow({"name": "demo", "version": "1.0", "description": "optional",
                              "verification": verification_config([verifier_spec("v", required=False)]),
                              "stages": [
                                  {"id": "one", "instructions": "one.md", "next": "two"},
                                  {"id": "two", "instructions": "two.md", "next": None},
                              ]})
        task = self._create_task()
        self.registry.register(FakeVerifier("v", status, raise_exc=raise_exc))
        worker = FakeWorker()

        final = self._run(task["id"], worker)

        self.assertEqual(final["status"], "COMPLETED")
        self.assertEqual([c.stage_id for c in worker.contexts], ["one", "two"])
        for stage in ("one", "two"):
            report = get_report_for_attempt(self.db, task["id"], stage, 1)
            self.assertEqual(report.status, VerificationStatus.PASSED)
            self.assertFalse(report.blocking)
            self.assertEqual(report.optional_count, 1)
            expected = VerificationStatus.ERROR if raise_exc else status
            self.assertEqual(report.results[0].status, expected)
            self.assertIsNotNone(self._report_payload(task, stage, 1))

    def test_optional_failed_does_not_block(self):
        self._assert_optional_non_blocking(VerificationStatus.FAILED)

    def test_optional_error_does_not_block(self):
        self._assert_optional_non_blocking(VerificationStatus.PASSED, raise_exc=ValueError("optional boom"))

    def test_optional_skipped_does_not_block(self):
        self._assert_optional_non_blocking(VerificationStatus.SKIPPED)

    def test_mixed_required_and_optional_results(self):
        self._write_workflow({"name": "demo", "version": "1.0", "description": "mixed",
                              "verification": verification_config([
                                  verifier_spec("req", required=True),
                                  verifier_spec("opt_fail", required=False),
                                  verifier_spec("opt_err", required=False),
                                  verifier_spec("opt_skip", required=False),
                              ]),
                              "stages": [
                                  {"id": "one", "instructions": "one.md", "next": "two"},
                                  {"id": "two", "instructions": "two.md", "next": None},
                              ]})
        task = self._create_task()
        self.registry.register(FakeVerifier("req", VerificationStatus.PASSED))
        self.registry.register(FakeVerifier("opt_fail", VerificationStatus.FAILED))
        self.registry.register(FakeVerifier("opt_err", raise_exc=RuntimeError("opt err")))
        self.registry.register(FakeVerifier("opt_skip", VerificationStatus.SKIPPED))

        final = self._run(task["id"])

        self.assertEqual(final["status"], "COMPLETED")
        report = get_report_for_attempt(self.db, task["id"], "one", 1)
        self.assertEqual(report.status, VerificationStatus.PASSED)
        self.assertEqual(report.required_count, 1)
        self.assertEqual(report.optional_count, 3)
        self.assertFalse(report.blocking)
        self.assertEqual(
            [r.status.value for r in report.results],
            ["PASSED", "FAILED", "ERROR", "SKIPPED"],
        )

    def test_empty_enabled_verifier_list_does_not_count_as_verified(self):
        self._write_workflow({"name": "demo", "version": "1.0", "description": "empty",
                              "verification": verification_config([]),
                              "stages": [
                                  {"id": "one", "instructions": "one.md", "next": "two"},
                                  {"id": "two", "instructions": "two.md", "next": None},
                              ]})
        task = self._create_task()
        worker = FakeWorker()

        self._run(task["id"], worker)

        self._assert_blocked(task)
        self.assertEqual([c.stage_id for c in worker.contexts], ["one"])
        report = get_report_for_attempt(self.db, task["id"], "one", 1)
        self.assertIsNotNone(report)
        self.assertEqual(report.status, VerificationStatus.SKIPPED)
        self.assertFalse(report.configured)
        self.assertTrue(report.is_unconfigured)
        self.assertEqual(report.results, ())
        self.assertIsNotNone(self._report_payload(task, "one", 1))

    def test_unknown_verifier_required_is_persisted_error_and_blocks(self):
        self._write_workflow({"name": "demo", "version": "1.0", "description": "unknown",
                              "verification": verification_config([verifier_spec("missing")]),
                              "stages": [
                                  {"id": "one", "instructions": "one.md", "next": "two"},
                                  {"id": "two", "instructions": "two.md", "next": None},
                              ]})
        task = self._create_task()

        self._run(task["id"])

        self._assert_blocked(task)
        report = get_report_for_attempt(self.db, task["id"], "one", 1)
        self.assertEqual(report.results[0].verifier, "missing")
        self.assertEqual(report.results[0].status, VerificationStatus.ERROR)
        self.assertIn("Unknown verifier", report.results[0].error)
        self.assertTrue(report.blocking)
        self.assertIsNotNone(self._report_payload(task, "one", 1))

    def test_unknown_optional_verifier_is_recorded_and_non_blocking(self):
        self._write_workflow({"name": "demo", "version": "1.0", "description": "unknown optional",
                              "verification": verification_config([verifier_spec("missing", required=False)]),
                              "stages": [
                                  {"id": "one", "instructions": "one.md", "next": "two"},
                                  {"id": "two", "instructions": "two.md", "next": None},
                              ]})
        task = self._create_task()

        final = self._run(task["id"])

        self.assertEqual(final["status"], "COMPLETED")
        report = get_report_for_attempt(self.db, task["id"], "one", 1)
        self.assertEqual(report.results[0].status, VerificationStatus.ERROR)
        self.assertFalse(report.blocking)
        self.assertEqual(report.status, VerificationStatus.PASSED)

    def test_invalid_verifier_return_is_structured_error_and_blocks_if_required(self):
        self._write_workflow({"name": "demo", "version": "1.0", "description": "invalid return",
                              "verification": verification_config([verifier_spec("bad")]),
                              "stages": [
                                  {"id": "one", "instructions": "one.md", "next": "two"},
                                  {"id": "two", "instructions": "two.md", "next": None},
                              ]})
        task = self._create_task()
        self.registry.register(FakeVerifier("bad", invalid_return={"not": "a result"}))

        self._run(task["id"])

        self._assert_blocked(task)
        report = get_report_for_attempt(self.db, task["id"], "one", 1)
        self.assertEqual(report.results[0].status, VerificationStatus.ERROR)
        self.assertIn("expected VerificationResult", report.results[0].error)
        self.assertIsNotNone(self._report_payload(task, "one", 1))

    def test_persistence_failure_blocks_advancement(self):
        self._write_workflow({"name": "demo", "version": "1.0", "description": "persist fail",
                              "verification": verification_config([verifier_spec("v")]),
                              "stages": [
                                  {"id": "one", "instructions": "one.md", "next": "two"},
                                  {"id": "two", "instructions": "two.md", "next": None},
                              ]})
        task = self._create_task()
        self.registry.register(FakeVerifier("v", VerificationStatus.PASSED))

        def failing_saver(*args, **kwargs):
            raise RuntimeError("disk unavailable")

        self.engine._save_verification_report = failing_saver
        worker = FakeWorker()

        self._run(task["id"], worker)

        self._assert_blocked(task, expected_event="STAGE_VERIFICATION_FAILED")
        self.assertEqual([c.stage_id for c in worker.contexts], ["one"])
        self.assertIsNone(self._report_payload(task, "one", 1))
        self.assertEqual(list_report_rows_for_task(self.db, task["id"]), [])
        reason = self._events(task["id"])[-1]["details"]
        self.assertIn("Verification integration failed", reason)
        self.assertIn("disk unavailable", reason)
        self.assertNotIn("Worker raised", reason)

    def test_context_construction_failure_fails_closed(self):
        self._write_workflow({"name": "demo", "version": "1.0", "description": "context fail",
                              "verification": verification_config([verifier_spec("v")]),
                              "stages": [
                                  {"id": "one", "instructions": "one.md", "next": "two"},
                                  {"id": "two", "instructions": "two.md", "next": None},
                              ]})
        task = self._create_task()
        self.registry.register(FakeVerifier("v", VerificationStatus.PASSED))
        self.engine.workspace_root = ""  # Invalid VerificationContext.workspace_root

        self._run(task["id"])

        self._assert_blocked(task)
        self.assertIsNone(self._report_payload(task, "one", 1))
        self.assertIn("VerificationContext.workspace_root", self._events(task["id"])[-1]["details"])

    def test_verification_configuration_resolution_failure_fails_closed(self):
        self._write_workflow()
        task = self._create_task()

        class BrokenWorkflow:
            def __init__(self, inner):
                self._inner = inner

            def __getattr__(self, name):
                return getattr(self._inner, name)

            def effective_verification(self, stage_id):
                raise RuntimeError("config resolution broken")

        class BrokenLoader(WorkflowLoader):
            def load(self, workflow_name):
                return BrokenWorkflow(super().load(workflow_name))

        self.engine.loader = BrokenLoader(self.workflows)
        self._run(task["id"])

        self._assert_blocked(task)
        self.assertIn("Verification configuration could not be resolved", self._events(task["id"])[-1]["details"])
        self.assertIsNone(self._report_payload(task, "one", 1))

    def test_worker_failure_preserves_existing_failure_behavior(self):
        self._write_workflow({"name": "demo", "version": "1.0", "description": "worker fail",
                              "verification": verification_config([verifier_spec("v")]),
                              "stages": [
                                  {"id": "one", "instructions": "one.md", "next": "two"},
                                  {"id": "two", "instructions": "two.md", "next": None},
                              ]})
        task = self._create_task()
        verifier = FakeVerifier("v", VerificationStatus.PASSED)
        self.registry.register(verifier)
        worker = FakeWorker(statuses={"one": "FAILED"}, error="worker exploded")

        final = self._run(task["id"], worker)

        self.assertEqual(final["status"], "FAILED")
        self.assertEqual(final["current_stage"], "one")
        self.assertIn("STAGE_FAILED", self._event_types(task["id"]))
        self.assertNotIn("STAGE_VERIFICATION_FAILED", self._event_types(task["id"]))
        self.assertEqual(verifier.contexts, [])
        self.assertEqual(self._output_payload(task, "one", 1)["status"], "FAILED")
        self.assertEqual(self._output_payload(task, "one", 1)["error"], "worker exploded")
        run = self._stage_run(task["id"], "one", 1)
        self.assertEqual(run["status"], "FAILED")
        self.assertEqual(run["error"], "worker exploded")
        self.assertIsNone(self._report_payload(task, "one", 1))
        self.assertEqual(list_report_rows_for_task(self.db, task["id"]), [])

    def test_multiple_stages_use_correct_effective_verification_configuration(self):
        self._write_workflow({
            "name": "demo", "version": "1.0", "description": "stage overrides",
            "verification": verification_config([verifier_spec("default_v", config={"from": "workflow"})]),
            "stages": [
                {"id": "one", "instructions": "one.md", "next": "two"},
                {"id": "two", "instructions": "two.md", "next": "three",
                 "verification": verification_config([verifier_spec("stage_v", config={"from": "stage"})])},
                {"id": "three", "instructions": "two.md", "next": None,
                 "verification": verification_config([verifier_spec("default_v")], enabled=False)},
            ],
        })
        task = self._create_task()
        default_v = FakeVerifier("default_v", VerificationStatus.PASSED)
        stage_v = FakeVerifier("stage_v", VerificationStatus.PASSED)
        self.registry.register(default_v)
        self.registry.register(stage_v)
        worker = FakeWorker()

        final = self._run(task["id"], worker)

        self.assertEqual(final["status"], "COMPLETED")
        self.assertEqual([c.stage_id for c in worker.contexts], ["one", "two", "three"])
        self.assertEqual([(c.stage_id, c.verifier_config) for c in default_v.contexts],
                         [("one", {"from": "workflow"})])
        self.assertEqual([(c.stage_id, c.verifier_config) for c in stage_v.contexts],
                         [("two", {"from": "stage"})])
        self.assertEqual(
            [r["status"] for r in list_report_rows_for_task(self.db, task["id"])],
            ["PASSED", "PASSED"],
        )
        self.assertIsNotNone(self._report_payload(task, "one", 1))
        self.assertIsNotNone(self._report_payload(task, "two", 1))
        self.assertIsNone(self._report_payload(task, "three", 1))

    def test_recovery_retry_gets_own_attempt_and_does_not_overwrite_earlier_report(self):
        self._write_workflow({"name": "demo", "version": "1.0", "description": "retry",
                              "verification": verification_config([verifier_spec("v")]),
                              "stages": [
                                  {"id": "one", "instructions": "one.md", "next": "two"},
                                  {"id": "two", "instructions": "two.md", "next": None},
                              ]})
        task = self._create_task()
        first = FakeVerifier("v", VerificationStatus.FAILED)
        self.registry.register(first)
        self._run(task["id"])

        first_report = self._report_payload(task, "one", 1)
        self.assertIsNotNone(first_report)
        self.assertEqual(first_report["status"], "FAILED")

        # Simulate an interrupted task and resume through existing recovery semantics.
        with self.db.connection:
            self.db.execute("UPDATE tasks SET status='RUNNING' WHERE id=?", (task["id"],))
        self.assertEqual(self.engine.recover_interrupted(), 1)
        # Register a replacement verifier that passes on the retry.
        passed = FakeVerifier("v", VerificationStatus.PASSED)
        self.registry._verifiers["v"] = passed

        final = self._run(task["id"])

        self.assertEqual(final["status"], "COMPLETED")
        self.assertEqual(final["current_stage"], "")
        self.assertEqual(passed.contexts[0].attempt, 2)
        self.assertEqual(self._report_payload(task, "one", 1), first_report)
        second_report = get_report_for_attempt(self.db, task["id"], "one", 2)
        self.assertIsNotNone(second_report)
        self.assertEqual(second_report.attempt, 2)
        self.assertEqual(second_report.status, VerificationStatus.PASSED)
        self.assertEqual(
            [row["attempt"] for row in list_report_rows_for_task(self.db, task["id"])
             if row["stage_id"] == "one"],
            [1, 2],
        )
        self.assertIsNotNone(self._report_payload(task, "two", 1))
        self.assertEqual(self._stage_run(task["id"], "one", 1)["status"], "FAILED")
        self.assertEqual(self._stage_run(task["id"], "one", 2)["status"], "COMPLETED")

    def test_default_injection_uses_fresh_builtin_registry_and_real_runner(self):
        self._write_workflow({
            "name": "demo", "version": "1.0", "description": "builtins",
            "verification": verification_config([
                verifier_spec("artifact_exists", config={"path": "attempt_1_output.json"}),
                verifier_spec("json_schema", config={
                    "path": "attempt_1_output.json",
                    "schema": {"type": "object", "required": ["status"]},
                }),
            ]),
            "stages": [{"id": "one", "instructions": "one.md", "next": None}],
        })
        engine = ExecutionEngine(self.db, self.manager, self.loader)
        task = self._create_task()

        final = engine.run(task["id"], FakeWorker())

        self.assertEqual(final["status"], "COMPLETED")
        report = get_report_for_attempt(self.db, task["id"], "one", 1)
        self.assertEqual(report.status, VerificationStatus.PASSED)
        self.assertEqual(len(report.results), 2)
        self.assertIsNotNone(self._report_payload(task, "one", 1))


if __name__ == "__main__":
    unittest.main()
