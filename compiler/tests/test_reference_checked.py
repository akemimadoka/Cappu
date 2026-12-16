"""The reference Checked observer must distinguish decisions, locations and unexecuted runs."""
import copy
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from compiler import verify_reference_checked as v


def expected(case):
    e = case['expected']
    if e == {'checked': True}:
        return dict(checked=True, references=True, error={'None': True}, flow_error={'None': True})
    d = dict(phase=e['phase'], code=e['code'], position=v.position(case['source'].encode(), e['at']))
    if e['phase'] <= 7:
        return dict(checked=False, references=False, error={'Some': d}, flow_error={'None': True})
    return dict(checked=False, references=True, error={'None': True}, flow_error={'Some': d})


class CheckedReferences(unittest.TestCase):
    def test_decisions_and_locations(self):
        for case in v.fixtures():
            raw = v.protocol.returned(expected(case))
            v.check(case, json.dumps(raw))
            corrupt = copy.deepcopy(raw)
            corrupt['value']['checked'] = not corrupt['value']['checked']
            with self.assertRaises(ValueError):
                v.check(case, json.dumps(corrupt))
            if case['expected'] != {'checked': True}:
                key = 'error' if case['expected']['phase'] <= 7 else 'flow_error'
                for field in ('phase', 'code', 'byte_offset'):
                    corrupt = copy.deepcopy(raw)
                    row = corrupt['value'][key]['Some']
                    if field == 'byte_offset':
                        row = row['position']
                    row[field] += 1
                    with self.assertRaises(ValueError):
                        v.check(case, json.dumps(corrupt))

    def test_stage0_position(self):
        case = next(c for c in v.fixtures() if c['id'] == 'C5112')
        self.assertTrue(v.stage0_matches(case, 'x.cappu:1:164: error[E3002]: leaked'))
        self.assertFalse(v.stage0_matches(case, 'x.cappu:1:165: error[E3002]: leaked'))
        self.assertFalse(v.stage0_matches(case, 'x.cappu:1:164: error[E3001]: moved'))

    def test_grant_encoding(self):
        case = next(c for c in v.fixtures() if c['id'] == 'C5105')
        self.assertEqual(v.encode(case)[:5], bytes([2, 0, 1, 1, 2]))

    def test_unexecuted_check_stays_incomplete(self):
        def stop(*args, **kwargs):
            raise RuntimeError('stopped')
        with tempfile.TemporaryDirectory() as folder:
            result = {}
            with self.assertRaises(RuntimeError):
                v.accept(SimpleNamespace(directory=Path(folder), run=stop), Path('missing'), 'missing', result)
            self.assertEqual(result['status'], 'incomplete')
            self.assertIs(result['reference_checked_verified'], False)
            self.assertIs(result['reference_execution_verified'], False)


if __name__ == '__main__':
    unittest.main()
