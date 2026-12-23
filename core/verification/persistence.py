from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from core.database import Database
from core.verification.models import (
    StageVerificationReport,
    VerificationCheck,
    VerificationResult,
    VerificationStatus,
    normalize_status,
)


class VerificationPersistenceError(RuntimeError):
    """Raised when verification report persistence or loading fails."""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def report_artifact_path(task_dir: str | Path, stage_id: str, attempt: int) -> Path:
    if not isinstance(stage_id, str) or not stage_id.strip():
        raise VerificationPersistenceError("stage_id must be a non-empty string.")
    if not isinstance(attempt, int) or attempt < 1:
        raise VerificationPersistenceError("attempt must be an integer >= 1.")
    return Path(task_dir) / "stages" / stage_id.strip() / f"attempt_{attempt}_verification.json"


def _json_safe(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def serialize_report(report: StageVerificationReport) -> dict[str, Any]:
    if not isinstance(report, StageVerificationReport):
        raise VerificationPersistenceError(
            f"Expected StageVerificationReport, got {type(report).__name__}."
        )
    return {
        "task_id": report.task_id,
        "stage_id": report.stage_id,
        "attempt": report.attempt,
        "status": report.status.value,
        "configured": report.configured,
        "blocking": report.blocking,
        "required_count": report.required_count,
        "optional_count": report.optional_count,
        "started_at": report.started_at,
        "finished_at": report.finished_at,
        "results": [
            {
                "verifier": result.verifier,
                "status": result.status.value,
                "summary": result.summary,
                "error": result.error,
                "metadata": _json_safe(result.metadata),
                "checks": [
                    {
                        "name": check.name,
                        "status": check.status.value,
                        "message": check.message,
                        "details": _json_safe(check.details),
                    }
                    for check in result.checks
                ],
            }
            for result in report.results
        ],
    }


def _require_mapping(value: Any, label: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise VerificationPersistenceError(f"{label} must be a JSON object.")
    return value


def _require_list(value: Any, label: str) -> list[Any]:
    if not isinstance(value, list):
        raise VerificationPersistenceError(f"{label} must be a JSON array.")
    return value


def _require_str(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise VerificationPersistenceError(f"{label} must be a string.")
    return value


def _require_bool(value: Any, label: str) -> bool:
    if not isinstance(value, bool):
        raise VerificationPersistenceError(f"{label} must be a boolean.")
    return value


def _require_int(value: Any, label: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise VerificationPersistenceError(f"{label} must be an integer.")
    return value


def deserialize_report(data: Mapping[str, Any]) -> StageVerificationReport:
    payload = _require_mapping(data, "Verification report")
    required_fields = [
        "task_id", "stage_id", "attempt", "status", "configured", "blocking",
        "required_count", "optional_count", "started_at", "finished_at", "results",
    ]
    missing = [field for field in required_fields if field not in payload]
    if missing:
        raise VerificationPersistenceError(
            f"Verification report is missing required field(s): {', '.join(missing)}"
        )

    results_raw = _require_list(payload["results"], "Verification report.results")
    results: list[VerificationResult] = []
    for i, item in enumerate(results_raw):
        item_map = _require_mapping(item, f"Verification report.results[{i}]")
        for key in ("verifier", "status", "summary", "error", "metadata", "checks"):
            if key not in item_map:
                raise VerificationPersistenceError(
                    f"Verification report.results[{i}] is missing required field: {key}"
                )
        checks_raw = _require_list(item_map["checks"], f"Verification report.results[{i}].checks")
        checks: list[VerificationCheck] = []
        for j, check in enumerate(checks_raw):
            check_map = _require_mapping(check, f"Verification report.results[{i}].checks[{j}]")
            for key in ("name", "status", "message", "details"):
                if key not in check_map:
                    raise VerificationPersistenceError(
                        f"Verification report.results[{i}].checks[{j}] is missing required field: {key}"
                    )
            checks.append(
                VerificationCheck(
                    name=_require_str(check_map["name"], f"results[{i}].checks[{j}].name"),
                    status=normalize_status(check_map["status"]),
                    message=_require_str(check_map["message"], f"results[{i}].checks[{j}].message"),
                    details=_require_mapping(check_map["details"], f"results[{i}].checks[{j}].details"),
                )
            )
        error = item_map["error"]
        if error is not None and not isinstance(error, str):
            raise VerificationPersistenceError(f"results[{i}].error must be a string or null.")
        results.append(
            VerificationResult(
                verifier=_require_str(item_map["verifier"], f"results[{i}].verifier"),
                status=normalize_status(item_map["status"]),
                checks=tuple(checks),
                summary=_require_str(item_map["summary"], f"results[{i}].summary"),
                error=error,
                metadata=_require_mapping(item_map["metadata"], f"results[{i}].metadata"),
            )
        )

    try:
        return StageVerificationReport(
            task_id=_require_str(payload["task_id"], "task_id"),
            stage_id=_require_str(payload["stage_id"], "stage_id"),
            attempt=_require_int(payload["attempt"], "attempt"),
            status=normalize_status(payload["status"]),
            results=tuple(results),
            started_at=_require_str(payload["started_at"], "started_at"),
            finished_at=_require_str(payload["finished_at"], "finished_at"),
            configured=_require_bool(payload["configured"], "configured"),
            required_count=_require_int(payload["required_count"], "required_count"),
            optional_count=_require_int(payload["optional_count"], "optional_count"),
            blocking=_require_bool(payload["blocking"], "blocking"),
        )
    except (TypeError, ValueError) as exc:
        raise VerificationPersistenceError(f"Invalid verification report: {exc}") from exc


def load_report(path: str | Path) -> StageVerificationReport:
    report_path = Path(path)
    try:
        raw = report_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise VerificationPersistenceError(f"Could not read verification report {report_path}: {exc}") from exc
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise VerificationPersistenceError(
            f"Malformed verification report JSON {report_path}: {exc.msg} (line {exc.lineno}, column {exc.colno})"
        ) from exc
    return deserialize_report(data)


def save_report(database: Database, report: StageVerificationReport, report_path: str | Path) -> dict[str, Any]:
    """Persist a verification report as JSON artifact + SQLite row.

    Contract (v1): one report per (task_id, stage_id, attempt). A duplicate attempt
    is rejected and existing persisted data is left intact.

    Consistency strategy (no single FS/DB atomic transaction):
    - validate/serialize report
    - refuse if DB row already exists for the attempt (no file overwrite)
    - write JSON atomically (temp then replace) to a new/non-conflicting path
    - insert DB row in a transaction
    - if DB insert fails, delete only the file written by this call (best-effort) and raise

    Limitation: a crash after JSON replace but before DB commit can leave an orphan JSON
    file without a DB row. The DB row is the authoritative index.
    """
    path = Path(report_path)
    payload = serialize_report(report)
    try:
        existing = get_report_row_for_attempt(database, report.task_id, report.stage_id, report.attempt)
    except Exception as exc:
        raise VerificationPersistenceError(
            f"Could not check existing verification reports in database: {exc}"
        ) from exc
    if existing is not None:
        raise VerificationPersistenceError(
            f"Verification report already exists for task={report.task_id} stage={report.stage_id} attempt={report.attempt}."
        )
    if path.exists():
        # Avoid overwriting an orphan/unindexed artifact silently; require explicit cleanup.
        raise VerificationPersistenceError(f"Verification report artifact already exists: {path}")

    tmp_path = path.with_suffix(path.suffix + ".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        tmp_path.replace(path)
    except OSError as exc:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        raise VerificationPersistenceError(f"Could not write verification report artifact {path}: {exc}") from exc

    created_at = utc_now()
    try:
        with database.connection:
            database.execute(
                """
                INSERT INTO verification_reports (
                    task_id, stage_id, attempt, status, configured, blocking,
                    required_count, optional_count, report_path, started_at, finished_at, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    report.task_id,
                    report.stage_id,
                    report.attempt,
                    report.status.value,
                    1 if report.configured else 0,
                    1 if report.blocking else 0,
                    report.required_count,
                    report.optional_count,
                    str(path),
                    report.started_at,
                    report.finished_at,
                    created_at,
                ),
            )
    except Exception as exc:
        try:
            if path.exists():
                path.unlink()
        except OSError:
            pass
        raise VerificationPersistenceError(
            f"Could not persist verification report row for {report.task_id}/{report.stage_id}/attempt {report.attempt}: {exc}"
        ) from exc

    return {
        "task_id": report.task_id,
        "stage_id": report.stage_id,
        "attempt": report.attempt,
        "status": report.status.value,
        "report_path": str(path),
        "created_at": created_at,
    }


def _row_to_dict(row: Any) -> dict[str, Any]:
    data = dict(row)
    data["configured"] = bool(data.get("configured"))
    data["blocking"] = bool(data.get("blocking"))
    return data


def get_report_row_for_attempt(database: Database, task_id: str, stage_id: str, attempt: int) -> dict[str, Any] | None:
    row = database.execute(
        """
        SELECT * FROM verification_reports
        WHERE task_id = ? AND stage_id = ? AND attempt = ?
        """,
        (task_id, stage_id, attempt),
    ).fetchone()
    return _row_to_dict(row) if row is not None else None


def get_report_for_attempt(database: Database, task_id: str, stage_id: str, attempt: int) -> StageVerificationReport | None:
    row = get_report_row_for_attempt(database, task_id, stage_id, attempt)
    if row is None:
        return None
    return load_report(row["report_path"])


def list_report_rows_for_task(database: Database, task_id: str) -> list[dict[str, Any]]:
    rows = database.execute(
        """
        SELECT * FROM verification_reports
        WHERE task_id = ?
        ORDER BY id
        """,
        (task_id,),
    ).fetchall()
    return [_row_to_dict(row) for row in rows]


def list_report_rows_for_stage(database: Database, task_id: str, stage_id: str) -> list[dict[str, Any]]:
    rows = database.execute(
        """
        SELECT * FROM verification_reports
        WHERE task_id = ? AND stage_id = ?
        ORDER BY attempt, id
        """,
        (task_id, stage_id),
    ).fetchall()
    return [_row_to_dict(row) for row in rows]


def list_reports_for_task(database: Database, task_id: str) -> list[StageVerificationReport]:
    return [load_report(row["report_path"]) for row in list_report_rows_for_task(database, task_id)]


def list_reports_for_stage(database: Database, task_id: str, stage_id: str) -> list[StageVerificationReport]:
    return [load_report(row["report_path"]) for row in list_report_rows_for_stage(database, task_id, stage_id)]
