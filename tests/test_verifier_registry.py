import unittest

from core.verification.models import VerificationContext, VerificationResult, VerificationStatus
from core.verification.registry import (
    UnknownVerifierError,
    VerifierRegistrationError,
    VerifierRegistry,
)


class _GoodVerifier:
    name = "good"

    def verify(self, context: VerificationContext) -> VerificationResult:
        return VerificationResult(verifier=self.name, status=VerificationStatus.PASSED, summary="ok")


class _BadNameVerifier:
    name = ""

    def verify(self, context: VerificationContext) -> VerificationResult:
        raise NotImplementedError


class _NoVerify:
    name = "no_verify"


class VerifierRegistryTests(unittest.TestCase):
    def test_register_get_and_list(self):
        reg = VerifierRegistry()
        reg.register(_GoodVerifier())
        got = reg.get("good")
        self.assertEqual(got.name, "good")
        self.assertEqual(reg.list_names(), ["good"])
        self.assertTrue(reg.has("good"))
        self.assertFalse(reg.has("missing"))

    def test_duplicate_registration_rejected(self):
        reg = VerifierRegistry()
        reg.register(_GoodVerifier())
        with self.assertRaises(VerifierRegistrationError):
            reg.register(_GoodVerifier())

    def test_unknown_verifier_rejected(self):
        reg = VerifierRegistry()
        reg.register(_GoodVerifier())
        with self.assertRaises(UnknownVerifierError) as ctx:
            reg.get("nope")
        self.assertIn("Unknown verifier: nope", str(ctx.exception))
        self.assertIn("good", str(ctx.exception))

    def test_invalid_name_rejected(self):
        reg = VerifierRegistry()
        with self.assertRaises(VerifierRegistrationError):
            reg.register(_BadNameVerifier())

    def test_missing_callable_verify_rejected(self):
        reg = VerifierRegistry()
        with self.assertRaises(VerifierRegistrationError):
            reg.register(_NoVerify())


if __name__ == "__main__":
    unittest.main()
