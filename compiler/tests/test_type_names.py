"""Type-name observations must retain identities and cannot imply execution."""
import copy
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from compiler import verify_type_names as v


class TypeNames(unittest.TestCase):
    def test_bound_identities_and_modes_are_checked(self):
        case = v.fixtures()[4]
        output = v.expected(case)
        v.check(case, json.dumps(output))
        for field in ('kind', 'identity', 'mode', 'arity', 'declaration_kind'):
            bad = copy.deepcopy(output)
            bad['value']['rows']['h4'][field] += 1
            with self.assertRaises(ValueError):
                v.check(case, json.dumps(bad))

    def test_vector_and_local_type_heads_are_distinct(self):
        cases = {c['id']: c for c in v.fixtures()}
        for name, index, kind in (('TN-16', 1, 3), ('TN-19', 2, 3),
                                  ('TN-20', 2, 2), ('TN-21', 0, 1)):
            case = cases[name]
            output = copy.deepcopy(v.expected(case))
            head = output['value']['rows'][f'h{index}']
            self.assertEqual(head['kind'], kind)
            head['kind'] = 2 if kind == 3 else 3
            with self.assertRaises(ValueError):
                v.check(case, json.dumps(output))

    def test_missing_rows_are_not_a_success(self):
        case = v.fixtures()[0]
        output = v.expected(case)
        output['value']['count'] = 0
        with self.assertRaises(ValueError):
            v.check(case, json.dumps(output))

    def test_diagnostic_codes_and_positions_are_checked(self):
        case = v.fixtures()[7]
        for field in ('code', 'phase', 'byte_offset'):
            output = v.expected(case)
            error = output['value']['failed']['Some']
            (error['position'] if field == 'byte_offset' else error)[field] += 1
            with self.assertRaises(ValueError):
                v.check(case, json.dumps(output))

    def test_unexecuted_observer_stays_incomplete(self):
        def stop(*args, **kwargs):
            raise RuntimeError('stopped')
        with tempfile.TemporaryDirectory() as folder:
            result = {}
            with self.assertRaises(RuntimeError):
                v.accept(SimpleNamespace(directory=Path(folder),run=stop),Path('missing'),'missing',result)
            self.assertEqual(result['status'],'incomplete')
            self.assertIs(result['name_binding_verified'],False)
            self.assertIs(result['f0_compilation_verified'],False)


if __name__=='__main__':
    unittest.main()
