"""Layout observation must distinguish unknown, erased and concrete storage."""
import copy
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from compiler import verify_type_layout as v


class TypeLayout(unittest.TestCase):
    def test_fixed_observations(self):
        for case in v.fixtures():
            v.check(case, json.dumps(v.expected(case)))

    def test_layout_numbers_and_known_flag_are_checked(self):
        for index in (0, 3, 9, 13, 20, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33):
            case = v.fixtures()[index]
            output = v.expected(case)
            for field in ('known', 'size', 'alignment'):
                bad = copy.deepcopy(output)
                row = bad['value']['layout']
                row[field] = not row[field] if isinstance(row[field], bool) else row[field] + 1
                with self.assertRaises(ValueError):
                    v.check(case, json.dumps(bad))

    def test_offsets_erasure_and_unknown_are_checked(self):
        for index in (3, 5, 10, 11, 13, 20, 26, 29, 32, 33):
            case = v.fixtures()[index]
            output = v.expected(case)
            for i in range(4):
                bad = copy.deepcopy(output)
                row = bad['value'][f'o{i}']
                bad['value'][f'o{i}'] = {'Some': 0} if 'None' in row else {'Some': row['Some'] + 1}
                with self.assertRaises(ValueError):
                    v.check(case, json.dumps(bad))
            for field in ('fields', 'overflow', 'found'):
                bad = copy.deepcopy(output)
                row = bad['value']
                row[field] = not row[field] if isinstance(row[field], bool) else row[field] + 1
                with self.assertRaises(ValueError):
                    v.check(case, json.dumps(bad))

    def test_diagnostics_are_checked(self):
        for case in v.fixtures():
            if 'error' not in case['expected']:
                continue
            for field in ('phase', 'code', 'line', 'column', 'byte_offset'):
                bad = v.expected(case)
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
            self.assertIs(result['type_layout_verified'], False)
            self.assertIs(result['f0_compilation_verified'], False)
            self.assertEqual(result['c_abi_probes'], [])


if __name__ == '__main__':
    unittest.main()
