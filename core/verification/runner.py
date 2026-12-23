from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
from typing import Iterable, Mapping, Any

from core.verification.models import (
    StageVerificationReport,
    VerificationContext,
    VerificationResult,
    VerificationStatus,
    VerifierSpec,
    normalize_status,
)
from core.verification.registry import UnknownVerifierError, VerifierRegistry


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _coerce_result(verifier_name: str, raw: object) -> VerificationResult:
    if isinstance(raw, VerificationResult):
        if raw.verifier != verifier_name:
            # Normalize verifier identity to requested name to avoid ambiguous reports.
            return replace(raw, verifier=verifier_name)
        return raw
    raise TypeError(
        f"Verifier {verifier_name!r} returned {type(raw).__name__}, expected VerificationResult."
    )


def _error_result(verifier_name: str, message: str, *, details: Mapping[str, Any] | None = None) -> VerificationResult:
    return VerificationResult(
        verifier=verifier_name,
        status=VerificationStatus.ERROR,
        checks=(),
        summary=message,
        error=message,
        metadata={"details": dict(details or {})},
    )


def aggregate_report(
    *,
    task_id: str,
    stage_id: str,
    attempt: int,
    specs: list[VerifierSpec],
    results: list[VerificationResult],
    started_at: str,
    finished_at: str,
) -> StageVerificationReport:
    """Aggregate verifier results into a StageVerificationReport.

    Rules:
    - No configured verifiers => SKIPPED report (configured=False, not PASSED).
    - Required verifier FAILED/ERROR => report FAILED, blocking=True.
    - Optional verifier FAILED/ERROR => recorded, does not block.
    - SKIPPED does not count as PASSED.
    - Report PASSES only when all required verifiers PASSED and no required FAILED/ERROR.
    """
    configured = len(specs) > 0
    required_specs = [s for s in specs if s.required]
    optional_specs = [s for s in specs if not s.required]
    required_names = {s.name for s in required_specs}

    required_failed_or_errored = False
    required_non_pass = False
    for spec, result in zip(specs, results):
        status = normalize_status(result.status)
        if spec.required:
            if status in (VerificationStatus.FAILED, VerificationStatus.ERROR):
                required_failed_or_errored = True
            if status != VerificationStatus.PASSED:
                required_non_pass = True
        else:
            # Optional failures/errors are visible but non-blocking by rule.
            pass

    if not configured:
        overall = VerificationStatus.SKIPPED
        blocking = False
    elif required_failed_or_errored or required_non_pass:
        # Any required non-PASSED (including SKIPPED) blocks advancement.
        overall = VerificationStatus.FAILED
        blocking = True
    else:
        overall = VerificationStatus.PASSED
        blocking = False

    return StageVerificationReport(
        task_id=task_id,
        stage_id=stage_id,
        attempt=attempt,
        status=overall,
        results=tuple(results),
        started_at=started_at,
        finished_at=finished_at,
        configured=configured,
        required_count=len(required_specs),
        optional_count=len(optional_specs),
        blocking=blocking,
    )


def run_verifiers(
    *,
    specs: Iterable[VerifierSpec | Mapping[str, Any]],
    context: VerificationContext,
    registry: VerifierRegistry,
) -> StageVerificationReport:
    """Execute configured verifiers sequentially and return an aggregate report.

    - Never mutates task/stage state.
    - Converts unexpected verifier exceptions/invalid returns into ERROR results.
    - Handles unknown verifiers as ERROR results (clear, structured) and continues.
    """
    normalized_specs: list[VerifierSpec] = []
    for spec in specs:
        if isinstance(spec, VerifierSpec):
            normalized_specs.append(spec)
        elif isinstance(spec, Mapping):
            name = spec.get("name")
            required = spec.get("required", True)
            config = spec.get("config", {})
            if not isinstance(name, str):
                raise TypeError("Verifier spec name must be a string.")
            if not isinstance(required, bool):
                raise TypeError(f"Verifier spec 'required' for {name!r} must be a bool.")
            if not isinstance(config, Mapping):
                raise TypeError(f"Verifier spec 'config' for {name!r} must be a mapping.")
            normalized_specs.append(VerifierSpec(name=name, required=required, config=config))
        else:
            raise TypeError(f"Unsupported verifier spec type: {type(spec).__name__}")

    started_at = _utc_now()
    results: list[VerificationResult] = []

    for spec in normalized_specs:
        verifier_name = spec.name
        try:
            verifier = registry.get(verifier_name)
        except UnknownVerifierError as exc:
            results.append(_error_result(verifier_name, str(exc), details={"type": type(exc).__name__}))
            continue
        except Exception as exc:  # defensive
            results.append(_error_result(verifier_name, f"Verifier lookup failed: {exc}", details={"type": type(exc).__name__}))
            continue

        call_context = context
        # Pass verifier-specific config without mutating original context.
        if spec.config != context.verifier_config:
            call_context = replace(context, verifier_config=dict(spec.config))

        try:
            raw = verifier.verify(call_context)  # type: ignore[attr-defined]
            result = _coerce_result(verifier_name, raw)
        except Exception as exc:
            result = _error_result(
                verifier_name,
                f"Verifier raised an exception: {type(exc).__name__}: {exc}",
                details={"type": type(exc).__name__},
            )
        results.append(result)

    finished_at = _utc_now()
    return aggregate_report(
        task_id=context.task_id,
        stage_id=context.stage_id,
        attempt=context.attempt,
        specs=normalized_specs,
        results=results,
        started_at=started_at,
        finished_at=finished_at,
    )
