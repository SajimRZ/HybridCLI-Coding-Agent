from __future__ import annotations

from core.verification.models import VerificationContext, VerificationResult, VerificationStatus


class VerificationError(RuntimeError):
    """Base error for verification framework issues."""


class VerifierRegistrationError(VerificationError):
    """Raised when verifier registration is invalid."""


class UnknownVerifierError(VerificationError):
    """Raised when a requested verifier is not registered."""


class VerifierRegistry:
    """Simple in-memory registry of verifier instances by name."""

    def __init__(self) -> None:
        self._verifiers: dict[str, object] = {}

    @staticmethod
    def _validate_name(name: str) -> str:
        if not isinstance(name, str) or not name.strip():
            raise VerifierRegistrationError("Verifier name must be a non-empty string.")
        return name.strip()

    def register(self, verifier: object) -> None:
        name = getattr(verifier, "name", None)
        name = self._validate_name(name)  # type: ignore[arg-type]
        if name in self._verifiers:
            raise VerifierRegistrationError(f"Verifier already registered: {name}")
        verify = getattr(verifier, "verify", None)
        if not callable(verify):
            raise VerifierRegistrationError(
                f"Verifier {name!r} must define a callable verify(context) method."
            )
        self._verifiers[name] = verifier

    def get(self, name: str) -> object:
        normalized = self._validate_name(name)
        try:
            return self._verifiers[normalized]
        except KeyError as exc:
            known = ", ".join(self.list_names()) or "<none>"
            raise UnknownVerifierError(
                f"Unknown verifier: {normalized}. Registered verifiers: {known}"
            ) from exc

    def list_names(self) -> list[str]:
        return sorted(self._verifiers)

    def has(self, name: str) -> bool:
        if not isinstance(name, str) or not name.strip():
            return False
        return name.strip() in self._verifiers


def error_result(verifier_name: str, message: str, *, details: dict | None = None) -> VerificationResult:
    """Helper for structured ERROR results."""
    return VerificationResult(
        verifier=verifier_name,
        status=VerificationStatus.ERROR,
        checks=(),
        summary=message,
        error=message,
        metadata={"details": details or {}},
    )
