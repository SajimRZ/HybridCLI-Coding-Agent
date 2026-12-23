from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

from core.verification.models import VerificationCheck, VerificationContext, VerificationResult, VerificationStatus


class PathSafetyError(ValueError):
    """Raised when a configured path is unsafe or invalid."""


def _error_result(verifier: str, summary: str, *, details: Mapping[str, Any] | None = None, check_name: str = "configuration") -> VerificationResult:
    detail_map = dict(details or {})
    return VerificationResult(
        verifier=verifier,
        status=VerificationStatus.ERROR,
        checks=(VerificationCheck(name=check_name, status=VerificationStatus.ERROR, message=summary, details=detail_map),),
        summary=summary,
        error=summary,
        metadata={"details": detail_map},
    )


def _is_within(base: Path, candidate: Path) -> bool:
    try:
        candidate.relative_to(base)
    except ValueError:
        return False
    return True


def resolve_stage_path(stage_dir: str | Path, raw_path: object, *, field_name: str = "path") -> Path:
    """Resolve a user-configured relative path safely within stage_dir.

    Rules:
    - must be a non-empty string
    - must not be absolute
    - must not contain '..' traversal segments
    - resolved path must remain within resolved stage_dir
    - symlinked final path or any existing symlinked parent segment must not resolve outside stage_dir
    """
    if not isinstance(raw_path, str) or not raw_path.strip():
        raise PathSafetyError(f"{field_name} must be a non-empty string.")

    path = Path(raw_path)
    if path.is_absolute():
        raise PathSafetyError(f"{field_name} must be a relative path.")

    if any(part == ".." for part in path.parts):
        raise PathSafetyError(f"{field_name} must not contain '..' path traversal.")

    base = Path(stage_dir).resolve()
    candidate = (base / path)

    # Reject symlink escapes for existing path segments (including the target itself).
    probe = base
    for part in path.parts:
        if part in ("", "."):
            continue
        probe = probe / part
        if probe.exists() and probe.is_symlink():
            resolved = probe.resolve()
            if not _is_within(base, resolved):
                raise PathSafetyError(f"{field_name} resolves outside the allowed stage directory via symlink.")

    resolved = candidate.resolve()
    if not _is_within(base, resolved):
        raise PathSafetyError(f"{field_name} resolves outside the allowed stage directory.")
    return resolved
