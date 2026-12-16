"""The generic definition observer must reject wrong phases, codes, positions and rule pairings."""
import copy
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

from compiler import verify_generic_definitions as v


class GenericDefinitions(unittest.TestCase):
    def raw(self, case):
        f = case['f0']
        return v.protocol.returned(dict(planned={'Some': dict(
            phase=f['phase'], code=f['code'], position=v.position_of(case['source'].encode(), f))}))

    def test_diagnostics(self):
        for case in v.fixtures():
            raw = self.raw(case)
            v.check(case, json.dumps(raw))
            for field in ('phase', 'code', 'byte_offset'):
                corrupt = copy.deepcopy(raw)
                row = corrupt['value']['planned']['Some']
                (row['position'] if field == 'byte_offset' else row)[field] += 1
                with self.assertRaises(ValueError):
                    v.check(case, json.dumps(corrupt))
            corrupt = copy.deepcopy(raw)
            corrupt['value']['planned'] = {'None': True}
            with self.assertRaises(ValueError):
                v.check(case, json.dumps(corrupt))

    def test_rule_pairing(self):
        data = json.loads(v.FIXTURES.read_text(encoding='utf-8'))
        rejected = next(c for c in data['cases'] if c['stage0']['status'] == 'rejected')
        rejected['stage0']['code'] = 'E9999'
        accepted = copy.deepcopy(data)
        next(c for c in accepted['cases'] if c['stage0']['status'] == 'ok')['f0']['code'] = 4
        for broken in (data, accepted):
            with mock.patch.object(v.Path, 'read_text', return_value=json.dumps(broken)):
                with self.assertRaises(ValueError):
                    v.fixtures()

    def test_unexecuted_check_stays_incomplete(self):
        def stop(*args, **kwargs):
            raise RuntimeError('stopped')
        with tempfile.TemporaryDirectory() as folder:
            result = {}
            with self.assertRaises(RuntimeError):
                v.accept(SimpleNamespace(directory=Path(folder), run=stop), Path('missing'), 'missing', result)
            self.assertEqual(result['status'], 'incomplete')
            self.assertIs(result['generic_definitions_verified'], False)


if __name__ == '__main__':
    unittest.main()
