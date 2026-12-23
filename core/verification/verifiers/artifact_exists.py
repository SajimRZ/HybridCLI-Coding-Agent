from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

from core.verification.models import VerificationCheck, VerificationContext, VerificationResult, VerificationStatus
from core.verification.verifiers.common import PathSafetyError, resolve_stage_path


class ArtifactExistsVerifier:
    """Verify that a configured artifact exists within the stage directory."""

    name = "artifact_exists"

    def verify(self, context: VerificationContext) -> VerificationResult:
        config = context.verifier_config
        raw_path = config.get("path")
        kind = config.get("kind", "any")

        try:
            if kind not in ("any", "file", "directory"):
                raise ValueError("config.kind must be one of: 'any', 'file', 'directory'.")
            target = resolve_stage_path(context.stage_dir, raw_path, field_name="path")
        except (PathSafetyError, ValueError) as exc:
            details = {"path": raw_path, "kind": kind}
            return VerificationResult(
                verifier=self.name,
                status=VerificationStatus.ERROR,
                checks=(VerificationCheck(name="artifact_exists", status=VerificationStatus.ERROR, message=str(exc), details=details),),
                summary=f"Invalid artifact_exists configuration: {exc}",
                error=str(exc),
                metadata={"details": details},
            )

        stage_dir = Path(context.stage_dir).resolve()
        details: dict[str, Any] = {
            "path": raw_path,
            "resolved_path": str(target),
            "stage_dir": str(stage_dir),
            "kind": kind,
        }

        try:
            exists = target.exists()
            is_file = target.is_file()
            is_dir = target.is_dir()
            details.update({"exists": exists, "is_file": is_file, "is_dir": is_dir})
        except OSError as exc:
            message = f"Filesystem error while checking artifact: {exc}"
            details["os_error"] = str(exc)
            return VerificationResult(
                verifier=self.name,
                status=VerificationStatus.ERROR,
                checks=(VerificationCheck(name="artifact_exists", status=VerificationStatus.ERROR, message=message, details=details),),
                summary=message,
                error=message,
                metadata={"details": details},
            )

        if not exists:
            message = f"Expected artifact does not exist: {raw_path}"
            return VerificationResult(
                verifier=self.name,
                status=VerificationStatus.FAILED,
                checks=(VerificationCheck(name="artifact_exists", status=VerificationStatus.FAILED, message=message, details=details),),
                summary=message,
                metadata={"details": details},
            )

        if kind == "file" and not is_file:
            actual = "directory" if is_dir else "other"
            message = f"Expected file artifact but found {actual}: {raw_path}"
            return VerificationResult(
                verifier=self.name,
                status=VerificationStatus.FAILED,
                checks=(VerificationCheck(name="artifact_exists", status=VerificationStatus.FAILED, message=message, details=details),),
                summary=message,
                metadata={"details": details},
            )

        if kind == "directory" and not is_dir:
            actual = "file" if is_file else "other"
            message = f"Expected directory artifact but found {actual}: {raw_path}"
            return VerificationResult(
                verifier=self.name,
                status=VerificationStatus.FAILED,
                checks=(VerificationCheck(name="artifact_exists", status=VerificationStatus.FAILED, message=message, details=details),),
                summary=message,
                metadata={"details": details},
            )

        actual_kind = "file" if is_file else "directory" if is_dir else "other"
        message = f"Artifact exists ({actual_kind}): {raw_path}"
        return VerificationResult(
            verifier=self.name,
            status=VerificationStatus.PASSED,
            checks=(VerificationCheck(name="artifact_exists", status=VerificationStatus.PASSED, message=message, details=details),),
            summary=message,
            metadata={"details": details},
        )
