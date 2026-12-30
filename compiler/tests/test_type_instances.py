"""Instance observations must check identity, substituted fields and scope."""
import copy
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from compiler import verify_type_instances as v


class TypeInstances(unittest.TestCase):
    def test_fixed_observations(self):
        for case in v.fixtures():
            v.check(case, json.dumps(v.expected(case)))

    def test_identity_and_field_relations_are_checked(self):
        for index in (0, 3, 7, 13, 19, 20, 24, 26, 27, 33, 35, 38, 40, 41, 42, 48, 54):
            case = v.fixtures()[index]
            output = v.expected(case)
            for field in output['value']['view']:
                bad = copy.deepcopy(output)
                row = bad['value']['view']
                row[field] = not row[field] if isinstance(row[field], bool) else row[field] + 1
                with self.assertRaises(ValueError):
                    v.check(case, json.dumps(bad))

    def test_count_limit_is_checked(self):
        case = v.fixtures()[19]
        for count in (-1, 0, True, case['max_types'] + 1):
            with self.assertRaises(ValueError):
                v.check(case, json.dumps(v.expected(case, count)))

    def test_capability_chain_is_complete_and_shared(self):
        wide, consumed = v.fixtures()[28:30]
        self.assertEqual(wide['source'].count('linear concept '), 200)
        for case, count in ((wide, 208), (consumed, 10)):
            v.check(case, json.dumps(v.expected(case, count)))
            for wrong in (count - 1, count + 1):
                with self.assertRaises(ValueError):
                    v.check(case, json.dumps(v.expected(case, wrong)))
        bad = v.expected(consumed)
        bad['value']['view']['argument_equal_right'] = False
        with self.assertRaises(ValueError):
            v.check(consumed, json.dumps(bad))

    def test_diagnostics_are_checked(self):
        for case in v.fixtures():
            if 'error' not in case['expected']:
                continue
            for field in ('phase', 'code', 'line', 'column', 'byte_offset'):
                bad = copy.deepcopy(v.expected(case))
                e = bad['value']['failed']['Some']
                row = e if field in ('phase', 'code') else e['position']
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
            self.assertIs(result['type_instances_verified'], False)
            self.assertIs(result['f0_compilation_verified'], False)


if __name__ == '__main__':
    unittest.main()
