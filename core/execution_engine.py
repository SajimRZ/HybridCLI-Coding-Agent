from __future__ import annotations

import asyncio
import inspect
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Protocol

from core.database import Database
from core.task_manager import TaskManager
from core.verification.models import StageVerificationReport, VerificationContext
from core.verification.persistence import report_artifact_path, save_report
from core.verification.registry import VerifierRegistry
from core.verification.runner import run_verifiers
from core.verification.verifiers import create_builtin_registry
from core.workflow_loader import WorkflowLoader, WorkflowError

ACTIVE = {"QUEUED", "RUNNING"}
TERMINAL = {"COMPLETED", "FAILED"}


def now() -> str:
	return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass(frozen=True)
class StageContext:
	task_id: str
	workflow_name: str
	workflow_version: str
	user_request: str
	stage_id: str
	stage_number: int
	stage_count: int
	instruction_text: str
	task_dir: Path
	previous_outputs: tuple[dict, ...]
	attempt: int = 0
	previous_handoff: dict | None = None


@dataclass(frozen=True)
class StageResult:
	status: str
	summary: str
	data: dict
	error: str | None = None


class Worker(Protocol):
	def execute_stage(self, context: StageContext) -> StageResult | Any: ...


class SimulatedWorker:
	"""Test-only worker. It does NOT call a model or modify a Godot project."""

	def execute_stage(self, context: StageContext) -> StageResult:
		return StageResult(
			"COMPLETED",
			f"SIMULATED: {context.stage_id} stage passed through the engine.",
			{"simulated": True, "stage": context.stage_id},
		)


class ExecutionError(RuntimeError):
	pass


class ExecutionEngine:
	def __init__(
		self,
		database: Database,
		manager: TaskManager,
		loader: WorkflowLoader,
		*,
		verifier_registry: VerifierRegistry | None = None,
		verification_runner: Callable[..., StageVerificationReport] | None = None,
		verification_saver: Callable[..., dict] | None = None,
		workspace_root: str | Path | None = None,
	):
		self.db = database
		self.manager = manager
		self.loader = loader
		self.verifier_registry = (
			verifier_registry if verifier_registry is not None
			else create_builtin_registry()
		)
		self._run_verifiers = (
			verification_runner if verification_runner is not None
			else run_verifiers
		)
		self._save_verification_report = (
			verification_saver if verification_saver is not None
			else save_report
		)
		self.workspace_root = workspace_root

	def run(
		self,
		task_id: str,
		worker: Worker,
		max_stages: int | None = None,
	) -> dict:
		"""Synchronous entry point for CLI and existing tests."""
		try:
			asyncio.get_running_loop()
		except RuntimeError:
			return asyncio.run(
				self.run_async(task_id, worker, max_stages)
			)

		raise ExecutionError(
			"ExecutionEngine.run() cannot be called from an active "
			"event loop. Use await run_async() instead."
		)

	async def run_async(
		self,
		task_id: str,
		worker: Worker,
		max_stages: int | None = None,
	) -> dict:
		task = self.manager.get_task(task_id)
		if task is None:
			raise ExecutionError(f"Task not found: {task_id}")
		if task["status"] in TERMINAL:
			raise ExecutionError(f"Task is already {task['status']}.")
		if task["status"] not in ACTIVE:
			raise ExecutionError(f"Task cannot run from state {task['status']}.")

		workflow = self.loader.load(task["workflow_name"])
		if workflow.version != task["workflow_version"]:
			raise ExecutionError(
				"Workflow version changed since task creation; "
				"refusing to run with a different definition."
			)

		stage_map = {s.id: s for s in workflow.stages}
		stage_index = {s.id: i + 1 for i, s in enumerate(workflow.stages)}
		completed = 0
		previous_handoff: dict | None = None

		while True:
			task = self.manager.get_task(task_id)
			stage_id = task["current_stage"]
			if not stage_id:
				self._set_task(
					task_id, "COMPLETED", None,
					"TASK_COMPLETED", "All workflow stages completed.",
				)
				break

			stage = stage_map.get(stage_id)
			if stage is None:
				raise ExecutionError(f"Current stage '{stage_id}' is not in the workflow.")

			self._set_task(
				task_id, "RUNNING", stage_id,
				"STAGE_STARTED", f"Started stage '{stage_id}'.",
			)
			attempt = self._next_attempt(task_id, stage_id)
			stage_dir = Path(task["task_dir"]) / "stages" / stage_id
			stage_dir.mkdir(parents=True, exist_ok=True)
			input_path = stage_dir / f"attempt_{attempt}_input.md"
			output_path = stage_dir / f"attempt_{attempt}_output.json"
			instruction = (workflow.directory / stage.instructions).read_text(encoding="utf-8")
			prior = self._previous_outputs(task_id)
			context = StageContext(
				task_id,
				workflow.name,
				workflow.version,
				task["user_request"],
				stage_id,
				stage_index[stage_id],
				len(workflow.stages),
				instruction,
				Path(task["task_dir"]),
				tuple(prior),
				attempt=attempt,
				previous_handoff=previous_handoff,
			)
			packet = self._render_input(context)
			input_path.write_text(packet, encoding="utf-8")
			started = now()

			with self.db.connection:
				self.db.execute(
					"INSERT INTO stage_runs(task_id,stage_id,attempt,status,input_path,started_at) VALUES(?,?,?,?,?,?)",
					(task_id, stage_id, attempt, "RUNNING", str(input_path), started),
				)

			try:
				result = worker.execute_stage(context)
				if inspect.isawaitable(result):
					result = await result
				if not isinstance(result, StageResult):
					raise TypeError("Worker must return a StageResult.")
				if result.status not in {"COMPLETED", "FAILED"}:
					raise ValueError("StageResult.status must be COMPLETED or FAILED.")
			except Exception as exc:
				result = StageResult(
					"FAILED",
					"Worker raised an exception.",
					{},
					f"{type(exc).__name__}: {exc}",
				)

			payload = {
				"task_id": task_id,
				"stage_id": stage_id,
				"attempt": attempt,
				"status": result.status,
				"summary": result.summary,
				"data": result.data,
				"error": result.error,
				"finished_at": now(),
			}
			output_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

			with self.db.connection:
				self.db.execute(
					"UPDATE stage_runs SET status=?,output_path=?,error=?,finished_at=? WHERE task_id=? AND stage_id=? AND attempt=?",
					(result.status, str(output_path), result.error, payload["finished_at"], task_id, stage_id, attempt),
				)

			if result.status == "FAILED":
				self._set_task(
					task_id, "FAILED", stage_id,
					"STAGE_FAILED", result.error or result.summary,
				)
				break

			# Extract stage handoff from worker result for the next stage.
			if isinstance(result.data, dict) and "handoff" in result.data:
				previous_handoff = result.data["handoff"]

			# Independent verification runs only after the original worker
			# output is persisted and before the stage may advance.
			try:
				effective = workflow.effective_verification(stage_id)
			except Exception as exc:
				self._block_on_verification(
					task_id, stage_id, attempt,
					f"Verification configuration could not be resolved: "
					f"{type(exc).__name__}: {exc}",
				)
				break

			if effective is not None and effective.enabled:
				try:
					context = self._build_verification_context(
						task=task,
						workflow=workflow,
						stage_id=stage_id,
						attempt=attempt,
						stage_dir=stage_dir,
						result=result,
						output_payload=payload,
					)
					report = self._run_verifiers(
						specs=effective.verifiers,
						context=context,
						registry=self.verifier_registry,
					)
					report_path = report_artifact_path(
						task["task_dir"], stage_id, attempt,
					)
					self._save_verification_report(
						self.db, report, report_path,
					)
				except Exception as exc:
					self._block_on_verification(
						task_id, stage_id, attempt,
						f"Verification integration failed: "
						f"{type(exc).__name__}: {exc}",
					)
					break

				if not (
					report.configured
					and report.passed
					and not report.blocking
				):
					self._block_on_verification(
						task_id, stage_id, attempt,
						f"Verification blocked stage advancement: "
						f"status={report.status.value}, "
						f"blocking={report.blocking}, "
						f"configured={report.configured}, "
						f"attempt={attempt}.",
					)
					break

			next_stage = stage.next_stage
			self._set_task(
				task_id, "QUEUED" if next_stage else "COMPLETED", next_stage,
				"STAGE_COMPLETED", f"Stage '{stage_id}' completed. {result.summary}",
			)
			completed += 1
			if next_stage is None:
				break
			if max_stages is not None and completed >= max_stages:
				break

		return self.manager.get_task(task_id)

	def _build_verification_context(
		self, *, task, workflow, stage_id, attempt, stage_dir, result, output_payload
	) -> VerificationContext:
		workspace_root = (
			str(self.workspace_root) if self.workspace_root is not None else None
		)
		return VerificationContext(
			task_id=task["id"],
			workflow_name=workflow.name,
			workflow_version=workflow.version,
			stage_id=stage_id,
			attempt=attempt,
			task_dir=str(task["task_dir"]),
			stage_dir=str(stage_dir),
			workspace_root=workspace_root,
			user_request=task["user_request"],
			stage_result=result,
			stage_output=output_payload,
		)

	def _block_on_verification(self, task_id, stage_id, attempt, reason):
		"""Record a blocked verification attempt without changing worker output."""
		with self.db.connection:
			self.db.execute(
				"UPDATE stage_runs SET status=?,error=?,finished_at=? WHERE task_id=? AND stage_id=? AND attempt=?",
				("FAILED", reason, now(), task_id, stage_id, attempt),
			)
		self._set_task(
			task_id, "FAILED", stage_id,
			"STAGE_VERIFICATION_FAILED", reason,
		)

	def _set_task(self, task_id, status, current_stage, event_type, details):
		stamp = now()
		task = self.manager.get_task(task_id)
		if task is None:
			raise ExecutionError(f"Task not found: {task_id}")

		allowed = {"QUEUED": {"RUNNING"}, "RUNNING": {"QUEUED", "COMPLETED", "FAILED"}}
		if status != task["status"] and status not in allowed.get(task["status"], set()):
			raise ExecutionError(f"Illegal state transition: {task['status']} -> {status}")

		with self.db.connection:
			self.db.execute(
				"UPDATE tasks SET status=?,current_stage=?,updated_at=? WHERE id=?",
				(status, current_stage or "", stamp, task_id),
			)
			self.db.execute(
				"INSERT INTO task_events(task_id,event_type,details,created_at) VALUES(?,?,?,?)",
				(task_id, event_type, details, stamp),
			)
		self.manager.sync_task_file(task_id)

	def _next_attempt(self, task_id, stage_id):
		row = self.db.execute(
			"SELECT COALESCE(MAX(attempt),0)+1 AS n FROM stage_runs WHERE task_id=? AND stage_id=?",
			(task_id, stage_id),
		).fetchone()
		return int(row["n"])

	def _previous_outputs(self, task_id):
		rows = self.db.execute(
			"SELECT stage_id,attempt,output_path FROM stage_runs WHERE task_id=? AND status='COMPLETED' ORDER BY id",
			(task_id,),
		).fetchall()
		results = []
		for row in rows:
			path = Path(row["output_path"])
			if path.is_file():
				try:
					results.append(json.loads(path.read_text(encoding="utf-8")))
				except (OSError, json.JSONDecodeError):
					pass
		return results

	@staticmethod
	def _render_input(ctx):
		previous = json.dumps(ctx.previous_outputs, indent=2)
		return (
			f"# Brain stage execution packet\n\nTask: {ctx.task_id}\nWorkflow: {ctx.workflow_name} v{ctx.workflow_version}\n"
			f"Stage: {ctx.stage_id} ({ctx.stage_number}/{ctx.stage_count})\n\n## User objective\n{ctx.user_request}\n\n"
			f"## Stage instructions\n{ctx.instruction_text}\n\n## Previous stage outputs\n```json\n{previous}\n```\n"
		)

	def recover_interrupted(self) -> int:
		rows = self.db.execute("SELECT id,current_stage FROM tasks WHERE status='RUNNING'").fetchall()
		recovered = 0
		for row in rows:
			stamp = now()
			with self.db.connection:
				self.db.execute(
					"UPDATE tasks SET status='QUEUED',updated_at=? WHERE id=?",
					(stamp, row["id"]),
				)
				self.db.execute(
					"UPDATE stage_runs SET status='INTERRUPTED',finished_at=? WHERE task_id=? AND status='RUNNING'",
					(stamp, row["id"]),
				)
				self.db.execute(
					"INSERT INTO task_events(task_id,event_type,details,created_at) VALUES(?,?,?,?)",
					(
						row["id"],
						"TASK_RECOVERED",
						f"Recovered interrupted task at stage '{row['current_stage']}'. It will retry that stage.",
						stamp,
					),
				)
			self.manager.sync_task_file(row["id"])
			recovered += 1
		return recovered

	def stage_runs(self, task_id):
		return [
			dict(r)
			for r in self.db.execute(
				"SELECT * FROM stage_runs WHERE task_id=? ORDER BY id",
				(task_id,),
			).fetchall()
		]