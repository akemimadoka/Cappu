"""Move observations must distinguish source errors, range limits and broken drivers."""

import unittest

from compiler import verify_moves as verifier
from compiler.verify_lexer import position


def observation(case):
    if case["expected"]["accepted"]:
        return dict(accepted=True, nodes=5, locals=2, functions=1, error={"None": True})
    e = case["expected"]["error"]
    return dict(accepted=False, nodes=0, locals=0, functions=0, error={"Some": {
        "phase": e["phase"], "code": e["code"], "position": position(case["source"].encode(), e["byte_offset"])}})


class MoveObservations(unittest.TestCase):
    def test_whole_move_and_use_after_move_observations(self):
        for case in verifier.fixtures()[:2]:
            verifier.validate(case, observation(case))

    def test_counts_phase_position_and_hidden_errors_cannot_pass(self):
        names = []
        for case in verifier.fixtures()[:2]:
            names += verifier.negative_controls(case, observation(case))
        self.assertEqual(len(names), 7)

    def test_partial_move_limit_is_not_a_source_move_error(self):
        case = next(c for c in verifier.fixtures() if c["id"] == "C542")
        value = observation(case)
        verifier.validate(case, value)
        value["error"]["Some"]["code"] = 1
        with self.assertRaisesRegex(ValueError, "wrong move diagnostic"):
            verifier.validate(case, value)


if __name__ == "__main__":
    unittest.main()
