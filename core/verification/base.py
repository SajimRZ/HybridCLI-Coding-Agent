from __future__ import annotations

from typing import Protocol, runtime_checkable

from core.verification.models import VerificationContext, VerificationResult


@runtime_checkable
class Verifier(Protocol):
    """Interface for deterministic, Python-owned stage verifiers.

    Verifiers:
    - receive a read-only VerificationContext
    - return a structured VerificationResult
    - never depend on Qwen/AgentHarness/AgentController
    - never mutate task state or decide stage advancement
    """

    name: str

    def verify(self, context: VerificationContext) -> VerificationResult:
        """Run verification and return a structured result."""
        ...
