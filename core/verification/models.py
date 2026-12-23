from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Mapping, TYPE_CHECKING

if TYPE_CHECKING:
    from core.execution_engine import StageResult


class VerificationStatus(str, Enum):
    """Outcome of a verification check, verifier, or stage verification report."""

    PASSED = "PASSED"
    FAILED = "FAILED"
    ERROR = "ERROR"
    SKIPPED = "SKIPPED"


TERMINAL_VERIFICATION_STATUSES = {
    VerificationStatus.PASSED,
    VerificationStatus.FAILED,
    VerificationStatus.ERROR,
    VerificationStatus.SKIPPED,
}


def normalize_status(value: VerificationStatus | str) -> VerificationStatus:
    """Convert a string/status to VerificationStatus or raise ValueError."""
    if isinstance(value, VerificationStatus):
        return value
    if isinstance(value, str):
        try:
            return VerificationStatus(value)
        except ValueError as exc:
            allowed = ", ".join(s.value for s in VerificationStatus)
            raise ValueError(
                f"Invalid verification status {value!r}. Allowed: {allowed}"
            ) from exc
    raise TypeError(
        f"Verification status must be VerificationStatus or str, got {type(value).__name__}."
    )


def _freeze_mapping(data: Mapping[str, Any] | None) -> dict[str, Any]:
    if data is None:
        return {}
    if not isinstance(data, Mapping):
        raise TypeError(f"Expected mapping, got {type(data).__name__}.")
    return dict(data)


@dataclass(frozen=True)
class VerificationCheck:
    """One named check performed by a verifier."""

    name: str
    status: VerificationStatus | str
    message: str
    details: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("VerificationCheck.name must be a non-empty string.")
        if not isinstance(self.message, str):
            raise TypeError("VerificationCheck.message must be a string.")
        object.__setattr__(self, "name", self.name.strip())
        object.__setattr__(self, "status", normalize_status(self.status))
        object.__setattr__(self, "details", _freeze_mapping(self.details))

    @property
    def passed(self) -> bool:
        return self.status == VerificationStatus.PASSED


@dataclass(frozen=True)
class VerificationResult:
    """Structured outcome for one verifier."""

    verifier: str
    status: VerificationStatus | str
    checks: tuple[VerificationCheck, ...] = ()
    summary: str = ""
    error: str | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.verifier, str) or not self.verifier.strip():
            raise ValueError("VerificationResult.verifier must be a non-empty string.")
        if not isinstance(self.summary, str):
            raise TypeError("VerificationResult.summary must be a string.")
        if self.error is not None and not isinstance(self.error, str):
            raise TypeError("VerificationResult.error must be a string or None.")
        checks = tuple(self.checks)
        for check in checks:
            if not isinstance(check, VerificationCheck):
                raise TypeError(
                    f"VerificationResult.checks must contain VerificationCheck items, got {type(check).__name__}."
                )
        object.__setattr__(self, "verifier", self.verifier.strip())
        object.__setattr__(self, "status", normalize_status(self.status))
        object.__setattr__(self, "checks", checks)
        object.__setattr__(self, "metadata", _freeze_mapping(self.metadata))

    @property
    def passed(self) -> bool:
        return self.status == VerificationStatus.PASSED


@dataclass(frozen=True)
class VerifierSpec:
    """Configuration for one verifier invocation within a stage."""

    name: str
    required: bool = True
    config: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("VerifierSpec.name must be a non-empty string.")
        if not isinstance(self.required, bool):
            raise TypeError("VerifierSpec.required must be a bool.")
        object.__setattr__(self, "name", self.name.strip())
        object.__setattr__(self, "config", _freeze_mapping(self.config))


@dataclass(frozen=True)
class StageVerificationReport:
    """Aggregated verification outcome for one stage attempt."""

    task_id: str
    stage_id: str
    attempt: int
    status: VerificationStatus | str
    results: tuple[VerificationResult, ...] = ()
    started_at: str = ""
    finished_at: str = ""
    configured: bool = False
    required_count: int = 0
    optional_count: int = 0
    blocking: bool = False

    def __post_init__(self) -> None:
        for field_name in ("task_id", "stage_id", "started_at", "finished_at"):
            value = getattr(self, field_name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"StageVerificationReport.{field_name} must be a non-empty string.")
        if not isinstance(self.attempt, int) or self.attempt < 1:
            raise ValueError("StageVerificationReport.attempt must be an integer >= 1.")
        if not isinstance(self.configured, bool):
            raise TypeError("StageVerificationReport.configured must be a bool.")
        if not isinstance(self.blocking, bool):
            raise TypeError("StageVerificationReport.blocking must be a bool.")
        for count_name in ("required_count", "optional_count"):
            value = getattr(self, count_name)
            if not isinstance(value, int) or value < 0:
                raise ValueError(f"StageVerificationReport.{count_name} must be an integer >= 0.")
        results = tuple(self.results)
        for result in results:
            if not isinstance(result, VerificationResult):
                raise TypeError(
                    f"StageVerificationReport.results must contain VerificationResult items, got {type(result).__name__}."
                )
        object.__setattr__(self, "task_id", self.task_id.strip())
        object.__setattr__(self, "stage_id", self.stage_id.strip())
        object.__setattr__(self, "status", normalize_status(self.status))
        object.__setattr__(self, "results", results)

    @property
    def passed(self) -> bool:
        return self.status == VerificationStatus.PASSED

    @property
    def is_unconfigured(self) -> bool:
        return (not self.configured) and self.status == VerificationStatus.SKIPPED


@dataclass(frozen=True)
class VerificationContext:
    """Read-only context passed to verifiers."""

    task_id: str
    workflow_name: str
    workflow_version: str
    stage_id: str
    attempt: int
    task_dir: str
    stage_dir: str
    workspace_root: str | None
    user_request: str
    stage_result: "StageResult | Any"
    stage_output: Mapping[str, Any]
    verifier_config: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for field_name in (
            "task_id",
            "workflow_name",
            "workflow_version",
            "stage_id",
            "task_dir",
            "stage_dir",
            "user_request",
        ):
            value = getattr(self, field_name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"VerificationContext.{field_name} must be a non-empty string.")
        if self.workspace_root is not None and (
            not isinstance(self.workspace_root, str) or not self.workspace_root.strip()
        ):
            raise ValueError("VerificationContext.workspace_root must be a non-empty string or None.")
        if not isinstance(self.attempt, int) or self.attempt < 1:
            raise ValueError("VerificationContext.attempt must be an integer >= 1.")
        object.__setattr__(self, "task_id", self.task_id.strip())
        object.__setattr__(self, "workflow_name", self.workflow_name.strip())
        object.__setattr__(self, "workflow_version", self.workflow_version.strip())
        object.__setattr__(self, "stage_id", self.stage_id.strip())
        object.__setattr__(self, "task_dir", self.task_dir.strip())
        object.__setattr__(self, "stage_dir", self.stage_dir.strip())
        object.__setattr__(self, "user_request", self.user_request)
        if self.workspace_root is not None:
            object.__setattr__(self, "workspace_root", self.workspace_root.strip())
        object.__setattr__(self, "stage_output", _freeze_mapping(self.stage_output))
        object.__setattr__(self, "verifier_config", _freeze_mapping(self.verifier_config))
