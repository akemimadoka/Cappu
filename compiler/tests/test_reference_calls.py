"""The call observer must distinguish overlap, unsupported and unexecuted."""
import copy
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from compiler import verify_reference_calls as v


class CallAccesses(unittest.TestCase):
    def test_counts_and_diagnostics(self):
        for case in v.fixtures():
            e = case['expected']
            if 'counts' in e:
                value = dict(data={'Some': e['counts']}, error={'None': True})
                fields = ['calls', 'shared', 'exclusive', 'peak']
                key = 'data'
            else:
                d = dict(phase=6, code=e['code'], position=v.position(case['source'].encode(), e['at']))
                value = dict(data={'None': True}, error={'Some': d})
                fields = ['phase', 'code', 'byte_offset']
                key = 'error'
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

    def test_unexecuted_check_stays_incomplete(self):
        def stop(*args, **kwargs):
            raise RuntimeError('stopped')
        with tempfile.TemporaryDirectory() as folder:
            result = {}
            with self.assertRaises(RuntimeError):
                v.accept(SimpleNamespace(directory=Path(folder), run=stop), Path('missing'), 'missing', result)
            self.assertEqual(result['status'], 'incomplete')
            self.assertIs(result['reference_call_accesses_verified'], False)
            self.assertIs(result['reference_borrowing_verified'], False)
