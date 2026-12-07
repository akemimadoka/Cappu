"""Domain observations preserve full-width IDs and distinguish booleans from zero."""

import copy
import unittest

from compiler import verify_type_domains as verifier


class TypeDomainObservations(unittest.TestCase):
    def test_fixed_candidate_and_identity_observations(self):
        cases = verifier.fixtures()["cases"]
        observed = {c["id"]: copy.deepcopy(c["expected"]) for c in cases}
        verifier.check_observations(observed, cases)

    def test_negative_controls_catch_width_protocol_and_extra_rows(self):
        cases = verifier.fixtures()["cases"]
        observed = {c["id"]: copy.deepcopy(c["expected"]) for c in cases}
        self.assertEqual(len(verifier.negative_controls(observed, cases)), 3)


if __name__ == "__main__":
    unittest.main()
