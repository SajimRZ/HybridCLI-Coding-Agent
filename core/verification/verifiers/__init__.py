from __future__ import annotations

from core.verification.registry import VerifierRegistry
from core.verification.verifiers.artifact_exists import ArtifactExistsVerifier
from core.verification.verifiers.json_schema import JsonSchemaVerifier

BUILTIN_VERIFIER_FACTORIES = {
    "artifact_exists": ArtifactExistsVerifier,
    "json_schema": JsonSchemaVerifier,
}


def create_builtin_registry() -> VerifierRegistry:
    """Create a VerifierRegistry preloaded with built-in verifiers."""
    registry = VerifierRegistry()
    for factory in BUILTIN_VERIFIER_FACTORIES.values():
        registry.register(factory())
    return registry


__all__ = [
    "ArtifactExistsVerifier",
    "JsonSchemaVerifier",
    "BUILTIN_VERIFIER_FACTORIES",
    "create_builtin_registry",
]
