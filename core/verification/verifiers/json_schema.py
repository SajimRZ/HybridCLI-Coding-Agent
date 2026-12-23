from __future__ import annotations

import json
from typing import Any, Mapping

from jsonschema import Draft202012Validator, SchemaError

from core.verification.models import VerificationCheck, VerificationContext, VerificationResult, VerificationStatus
from core.verification.verifiers.common import PathSafetyError, resolve_stage_path


class JsonSchemaVerifier:
    """Validate a JSON artifact in stage_dir against a JSON Schema."""

    name = "json_schema"

    def verify(self, context: VerificationContext) -> VerificationResult:
        config = context.verifier_config
        raw_path = config.get("path")
        schema = config.get("schema")

        try:
            if not isinstance(schema, Mapping):
                raise ValueError("config.schema must be an object (JSON Schema mapping).")
            # Validate schema itself first so schema errors are reported as config/schema errors.
            Draft202012Validator.check_schema(dict(schema))
            target = resolve_stage_path(context.stage_dir, raw_path, field_name="path")
        except (PathSafetyError, ValueError, SchemaError) as exc:
            details = {"path": raw_path}
            return VerificationResult(
                verifier=self.name,
                status=VerificationStatus.ERROR,
                checks=(VerificationCheck(name="json_schema", status=VerificationStatus.ERROR, message=str(exc), details=details),),
                summary=f"Invalid json_schema configuration: {exc}",
                error=str(exc),
                metadata={"details": details},
            )

        details: dict[str, Any] = {"path": raw_path, "resolved_path": str(target)}

        try:
            text = target.read_text(encoding="utf-8")
        except FileNotFoundError:
            message = f"JSON artifact not found: {raw_path}"
            return VerificationResult(
                verifier=self.name,
                status=VerificationStatus.FAILED,
                checks=(VerificationCheck(name="json_schema", status=VerificationStatus.FAILED, message=message, details=details),),
                summary=message,
                metadata={"details": details},
            )
        except OSError as exc:
            message = f"Could not read JSON artifact: {exc}"
            details["os_error"] = str(exc)
            return VerificationResult(
                verifier=self.name,
                status=VerificationStatus.ERROR,
                checks=(VerificationCheck(name="json_schema", status=VerificationStatus.ERROR, message=message, details=details),),
                summary=message,
                error=message,
                metadata={"details": details},
            )

        try:
            instance = json.loads(text)
        except json.JSONDecodeError as exc:
            message = f"Malformed JSON artifact: {exc.msg} (line {exc.lineno}, column {exc.colno})"
            details.update({"json_error": exc.msg, "line": exc.lineno, "column": exc.colno})
            return VerificationResult(
                verifier=self.name,
                status=VerificationStatus.ERROR,
                checks=(VerificationCheck(name="json_schema", status=VerificationStatus.ERROR, message=message, details=details),),
                summary=message,
                error=message,
                metadata={"details": details},
            )

        validator = Draft202012Validator(dict(schema))
        errors = sorted(validator.iter_errors(instance), key=lambda e: list(e.absolute_path))
        if errors:
            error_details = []
            for err in errors[:20]:
                path = ".".join(str(p) for p in err.absolute_path) or "<root>"
                schema_path = ".".join(str(p) for p in err.schema_path)
                error_details.append({
                    "path": path,
                    "message": err.message,
                    "schema_path": schema_path,
                    "validator": err.validator,
                })
            message = f"JSON schema validation failed with {len(errors)} error(s)."
            details["error_count"] = len(errors)
            details["errors"] = error_details
            return VerificationResult(
                verifier=self.name,
                status=VerificationStatus.FAILED,
                checks=(VerificationCheck(name="json_schema", status=VerificationStatus.FAILED, message=message, details=details),),
                summary=message,
                metadata={"details": details},
            )

        message = f"JSON artifact is valid against schema: {raw_path}"
        return VerificationResult(
            verifier=self.name,
            status=VerificationStatus.PASSED,
            checks=(VerificationCheck(name="json_schema", status=VerificationStatus.PASSED, message=message, details=details),),
            summary=message,
            metadata={"details": details},
        )
