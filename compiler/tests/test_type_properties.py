"""Property observations must preserve requirements, predicates and diagnostics."""
import copy
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from compiler import verify_type_properties as v


class TypeProperties(unittest.TestCase):
    def test_all_fixed_observations(self):
        for case in v.fixtures():
            v.check(case, json.dumps(v.expected(case)))

    def test_predicates_and_requirement_identity_are_checked(self):
        case = v.fixtures()[16]
        output = v.expected(case)
        for kind in ('copyable', 'discardable'):
            for field in ('possible', 'holds', 'count', 'overflow'):
                bad = copy.deepcopy(output)
                row = bad['value'][kind]
                row[field] = not row[field] if isinstance(row[field], bool) else row[field] + 1
                with self.assertRaises(ValueError):
                    v.check(case, json.dumps(bad))
            for field in ('parameter', 'copyable'):
                bad = copy.deepcopy(output)
                row = bad['value'][kind]['b']
                row[field] = not row[field] if isinstance(row[field], bool) else row[field] + 1
                with self.assertRaises(ValueError):
                    v.check(case, json.dumps(bad))
        bad = copy.deepcopy(output)
        bad['value']['found'] = False
        with self.assertRaises(ValueError):
            v.check(case, json.dumps(bad))

    def test_vector_ownership_preserves_the_element_drop_requirement(self):
        cases = {c['id']: c for c in v.fixtures()}
        for name in ('TP-21', 'TP-22', 'TP-23', 'TP-24', 'TP-25', 'TP-26', 'TP-34'):
            expected = cases[name]['expected']
            self.assertFalse(expected['copyable']['possible'])
        for name, param, holds in (('TP-22', 0, False), ('TP-23', 0, True),
                                   ('TP-24', 0, True), ('TP-34', 2, False)):
            drop = cases[name]['expected']['discardable']
            self.assertEqual(drop, dict(possible=True, holds=holds,
                                        requirements=[dict(parameter=param, copyable=False)]))
        self.assertFalse(cases['TP-25']['expected']['discardable']['possible'])
        for name in ('TP-32', 'TP-35', 'TP-36'):
            self.assertEqual(cases[name]['stage0'], dict(status='unsupported', code='E0002', exit=2))

    def test_diagnostics_are_checked(self):
        for case in v.fixtures():
            if 'error' not in case['expected']:
                continue
            for field in ('phase', 'code', 'byte_offset', 'line', 'column'):
                bad = copy.deepcopy(v.expected(case))
                error = bad['value']['failed']['Some']
                row = error if field in ('phase', 'code') else error['position']
                row[field] += 1
                with self.assertRaises(ValueError):
                    v.check(case, json.dumps(bad))

    def test_unexecuted_observer_stays_incomplete(self):
        def stop(*args, **kwargs):
            raise RuntimeError('stopped')
        with tempfile.TemporaryDirectory() as folder:
            result = {}
            with self.assertRaises(RuntimeError):
                v.accept(SimpleNamespace(directory=Path(folder), run=stop), Path('missing'), 'missing', result)
            self.assertEqual(result['status'], 'incomplete')
            self.assertIs(result['type_properties_verified'], False)
            self.assertIs(result['f0_compilation_verified'], False)


if __name__ == '__main__':
    unittest.main()
