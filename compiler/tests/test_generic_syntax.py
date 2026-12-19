"""The generic syntax observer must reject wrong phases, codes and positions."""
import copy
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from compiler import verify_generic_syntax as v


class GenericSyntax(unittest.TestCase):
    def raw(self, case):
        source = case['source'].encode()

        def row(phase, e):
            if e is None:
                return {'None': True}
            return {'Some': dict(phase=0 if e['code'] == 3 else phase, code=e['code'], position=v.position_of(source, e))}
        return v.protocol.returned(dict(applications=v.application_output(case), plain=row(1, case['f0']), resource=row(2, case.get('resource', case['f0'])), templates=v.template_output(case)))

    def test_diagnostics(self):
        for case in v.fixtures():
            raw = self.raw(case)
            v.check(case, json.dumps(raw))
            for entry in ('plain', 'resource'):
                if 'None' in raw['value'][entry]:
                    corrupt = copy.deepcopy(raw)
                    corrupt['value'][entry] = raw['value']['plain']
                    with self.assertRaises(ValueError):
                        v.check(case, json.dumps(corrupt))
                    continue
                for field in ('phase', 'code', 'byte_offset'):
                    corrupt = copy.deepcopy(raw)
                    row = corrupt['value'][entry]['Some']
                    (row['position'] if field == 'byte_offset' else row)[field] += 1
                    with self.assertRaises(ValueError):
                        v.check(case, json.dumps(corrupt))
                corrupt = copy.deepcopy(raw)
                corrupt['value'][entry] = {'None': True}
                with self.assertRaises(ValueError):
                    v.check(case, json.dumps(corrupt))

    def test_template_scope_is_checked(self):
        case = next(c for c in v.fixtures() if len(c.get('templates', [])) == 2)
        raw = self.raw(case)
        for field in ('count', 'overflow'):
            bad = copy.deepcopy(raw)
            bad['value']['templates'][field] = 99
            with self.assertRaises(ValueError):
                v.check(case, json.dumps(bad))
        bad = copy.deepcopy(raw)
        bad['value']['templates']['first']['first'] = {'Some': 0}
        with self.assertRaises(ValueError):
            v.check(case, json.dumps(bad))

    def test_application_edges_and_ranges_are_checked(self):
        case = next(c for c in v.fixtures() if c.get('applications'))
        for field in ('name', 'start', 'end', 'mode', 'count', 'first', 'first_mode'):
            raw = copy.deepcopy(self.raw(case))
            raw['value']['applications']['first'][field] += 1
            with self.assertRaises(ValueError):
                v.check(case, json.dumps(raw))

    def test_fixture_shape(self):
        cases = v.fixtures()
        self.assertTrue(any(c['stage0']['status'] == 'ok' for c in cases))
        self.assertTrue({'E1001', 'E0002', 'E2012', 'E0001'} <= {c['stage0'].get('code') for c in cases})

    def test_unexecuted_check_stays_incomplete(self):
        def stop(*args, **kwargs):
            raise RuntimeError('stopped')
        with tempfile.TemporaryDirectory() as folder:
            result = {}
            with self.assertRaises(RuntimeError):
                v.accept(SimpleNamespace(directory=Path(folder), run=stop), Path('missing'), 'missing', result)
            self.assertEqual(result['status'], 'incomplete')
            self.assertIs(result['generic_syntax_verified'], False)


if __name__ == '__main__':
    unittest.main()
