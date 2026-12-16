"""The sealed storage observer must distinguish counts, diagnostics and unexecuted runs."""
import copy
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from compiler import verify_reference_prepared as v


class PreparedReferences(unittest.TestCase):
    def test_counts_and_diagnostics(self):
        for case in v.fixtures():
            e = case['expected']
            if 'code' in e:
                d = dict(phase=6, code=e['code'], position=v.position(case['source'].encode(), e['at']))
                value = dict(data={'None': True}, error={'Some': d})
                fields = ['phase', 'code', 'byte_offset']
                key = 'error'
            else:
                value = dict(data={'Some': dict(**{k: e[k] for k in v.FIELDS}, references=True,
                                                ordinary_rejected=True)}, error={'None': True})
                fields = list(v.FIELDS)
                key = 'data'
            raw = v.protocol.returned(value)
            v.check(case, json.dumps(raw))
            for field in fields:
                corrupt = copy.deepcopy(raw)
                row = corrupt['value'][key]['Some']
                if field == 'byte_offset':
                    row = row['position']
                row[field] += 1
                with self.assertRaises(ValueError):
                    v.check(case, json.dumps(corrupt))
            if key == 'data':
                for flag in ('references', 'ordinary_rejected'):
                    corrupt = copy.deepcopy(raw)
                    corrupt['value']['data']['Some'][flag] = False
                    with self.assertRaises(ValueError):
                        v.check(case, json.dumps(corrupt))

    def test_unexecuted_check_stays_incomplete(self):
        def stop(*args, **kwargs):
            raise RuntimeError('stopped')
        with tempfile.TemporaryDirectory() as folder:
            result = {}
            with self.assertRaises(RuntimeError):
                v.accept(SimpleNamespace(directory=Path(folder), run=stop), Path('missing'), 'missing', result)
            self.assertEqual(result['status'], 'incomplete')
            self.assertIs(result['reference_prepared_storage_verified'], False)


if __name__ == '__main__':
    unittest.main()
