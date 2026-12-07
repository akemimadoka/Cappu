"""Summary syntax evidence preserves every token and cannot imply semantic acceptance."""
import copy
import unittest
from compiler import verify_ownership_parser as v


def sample(index=2):
    case = v.fixtures()[index]; source = case['source'].encode()
    def token(word, start=0):
        at = source.index(word.encode(), start); return [1, at, at + len(word)]
    # These samples have one function with one parameter and an empty body.
    f = case['expected']['base']['functions'][0]; name = token(f['name'])
    param = f['params'][0]; param_name = token(param['name'], name[2])
    param_ty = token(param['type'], param_name[2])
    result = token(f['result'], source.index(b'->')) if f['result'] else None
    old = [[[name, [0, 1], result, 0]], [[param_name, param_ty]], [[0, 0]], [], [], []]
    raw = [4, old, [], [], [], [], [], [], [], *copy.deepcopy(case['expected']['ownership'])]
    return case, raw, source


class OwnershipParserTests(unittest.TestCase):
    def test_complete_summary_arenas_and_mutations(self):
        case, raw, source = sample()
        v.check_tree(raw, source, case['expected'])
        self.assertEqual(len(v.negative_controls(raw, source, case['expected'])), 12)

    def test_no_token_can_be_replaced_by_an_identical_spelling_elsewhere(self):
        case, raw, source = sample()
        raw[13][0][1] = copy.deepcopy(raw[13][1][1])
        with self.assertRaises(ValueError):
            v.check_tree(raw, source, case['expected'])

    def test_seventieth_capability_cannot_disappear(self):
        case, raw, source = sample(9)
        v.check_tree(raw, source, case['expected'])
        self.assertEqual(len(raw[13]), 70)
        raw[13].pop()
        with self.assertRaises(ValueError):
            v.check_tree(raw, source, case['expected'])

    def test_parser_success_cannot_be_reported_as_checked_contract(self):
        case = v.fixtures()[0]
        bad = v.protocol.returned(dict(accepted=True, error={'None': True}))
        import json
        with self.assertRaises(ValueError):
            v.check_guard(case, json.dumps(bad))


if __name__ == '__main__':
    unittest.main()
