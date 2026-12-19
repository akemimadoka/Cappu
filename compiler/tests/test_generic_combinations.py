"""G4 priors check actual outputs and stay separate from F0 acceptance."""
import copy
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from compiler import verify_generic_combinations as v
from compiler.verify_reference_execution import check


class GenericCombinations(unittest.TestCase):
    def test_complete_example_is_the_checked_in_source(self):
        case = v.fixtures()[-1]
        example = v.FIXTURES.parents[3] / 'bootstrap/examples/generic_functions.cappu'
        self.assertEqual(case['source'], example.read_text(encoding='utf-8'))
        self.assertEqual(case['expected']['value'], 16)
        self.assertEqual(case['expected']['consumed'], [1, 0, 2])

    def test_wrong_values_and_resource_order_fail(self):
        for case in v.fixtures():
            if case['expected']['status'] != 'returned':
                continue
            check(case, json.dumps(case['expected']), '')
            bad = copy.deepcopy(case['expected'])
            bad['value'] += 1
            with self.assertRaises(ValueError):
                check(case, json.dumps(bad), '')
            if bad['consumed']:
                bad = copy.deepcopy(case['expected'])
                bad['consumed'].reverse()
                with self.assertRaises(ValueError):
                    check(case, json.dumps(bad), '')

    def test_rejection_diagnostics_are_checked(self):
        case = next(c for c in v.fixtures() if c['expected']['status'] == 'rejected')
        with self.assertRaises(ValueError):
            check(case, '', 'input.cappu:1:1: error[E2001]: wrong diagnostic')

    def test_stopped_run_never_claims_f0_or_native_completion(self):
        def stop(*args, **kwargs):
            raise RuntimeError('stopped')
        with tempfile.TemporaryDirectory() as folder:
            result = {}
            with self.assertRaises(RuntimeError):
                v.accept(SimpleNamespace(directory=Path(folder), run=stop), Path('missing'), 'missing', result)
            self.assertEqual(result['status'], 'incomplete')
            self.assertIs(result['f0_generics_verified'], False)
            self.assertIs(result['native_combination_priors_verified'], False)


if __name__ == '__main__':
    unittest.main()
