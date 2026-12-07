"""Keep execution exhaustion distinct from frozen A3 semantic outcomes."""

import unittest

from compiler import verify_control_reference as reference


class ControlReferenceFailures(unittest.TestCase):
    def test_execution_limit_cannot_count_as_static_rejection(self):
        case = {"id": "probe", "expected": {"status": "rejected", "code": "E2001"}}
        reference.check(case, "input:1:1: error[E2001]: type mismatch\n")
        for output in ("input:1:1: error[E4004]: exhausted\n",
                       "input:1:1: error[E2001]: mismatch\nerror[E4004]: exhausted\n"):
            with self.subTest(output=output), self.assertRaises(reference.reference.ReferenceFailure):
                reference.check(case, output)

    def test_resource_probe_requires_its_own_failure(self):
        case = {"id": "probe", "expected": {"status": "resource", "code": "E4004"}}
        reference.check(case, "input:1:1: error[E4004]: exhausted\n")
        for output in ("input:1:1: error[E4010]: outside integer domain\n",
                       '{"status":"returned","value":null}',
                       'error[E4004]: exhausted\n{"status":"returned"}'):
            with self.subTest(output=output), self.assertRaises(reference.reference.ReferenceFailure):
                reference.check(case, output)


if __name__ == "__main__":
    unittest.main()
