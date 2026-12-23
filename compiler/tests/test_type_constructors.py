"""Constructor binding evidence must retain field and expression identities."""
import copy
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from compiler import verify_type_constructors as v


class TypeConstructors(unittest.TestCase):
    def test_fixed_observations(self):
        for case in v.fixtures():
            v.check(case, json.dumps(v.expected(case)))

    def test_instance_and_function_application_metadata_are_checked(self):
        for index in (0, 1, 2, 3, 4, 6, 18, 19):
            case = v.fixtures()[index]
            output = v.expected(case)
            for field, value in output['value']['view'].items():
                if isinstance(value, dict):
                    continue
                bad = copy.deepcopy(output)
                bad['value']['view'][field] = not value if isinstance(value, bool) else value + 1
                with self.assertRaises(ValueError):
                    v.check(case, json.dumps(bad))

    def test_initializer_order_target_types_and_origins_are_checked(self):
        for index in (0, 1, 2, 6):
            case = v.fixtures()[index]
            output = v.expected(case)
            for i in range(output['value']['view']['count']):
                for field in output['value']['view'][f'e{i}']:
                    bad = copy.deepcopy(output)
                    bad['value']['view'][f'e{i}'][field] += 1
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

    def test_value_type_error_is_not_a_binding_proof(self):
        case = v.fixtures()[17]
        self.assertEqual(case['stage0']['code'], 'E2001')
        self.assertNotIn('error', case['expected'])
        self.assertEqual(case['expected']['entries'][0]['kind'], 0)
        self.assertEqual(case['expected']['entries'][0]['identity'], 1)

    def test_unexecuted_observer_stays_incomplete(self):
        def stop(*args, **kwargs):
            raise RuntimeError('stopped')
        with tempfile.TemporaryDirectory() as folder:
            result = {}
            with self.assertRaises(RuntimeError):
                v.accept(SimpleNamespace(directory=Path(folder), run=stop), Path('missing'), 'missing', result)
            self.assertEqual(result['status'], 'incomplete')
            self.assertIs(result['constructor_bindings_verified'], False)
            self.assertIs(result['f0_compilation_verified'], False)


if __name__ == '__main__':
    unittest.main()
