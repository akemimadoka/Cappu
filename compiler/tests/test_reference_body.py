"""Reject reference body type/path corruption and incorrect scope claims."""
import copy
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from compiler import verify_reference_body as v


def observation(case):
    e = case['expected']
    rows = {name: [] for name, *_ in v.typing.TABLES}
    for kind, ty in e['nodes']:
        n = copy.deepcopy(v.typing.NODE)
        n.update(kind=kind, type_id=ty)
        rows['nodes'].append(n)
    rows['origins'] = [0] * len(rows['nodes'])
    for path in e['paths']:
        p = copy.deepcopy(v.typing.PROJECTION)
        p['path'] = dict(start=len(rows['paths']), count=len(path))
        rows['paths'].extend(path)
        rows['projections'].append(p)
    data = dict(types=12, bits=64)
    for name, prefix, _, _, _, cap, zero in v.typing.TABLES:
        data[name] = len(rows[name])
        for i in range(cap):
            data[prefix + str(i)] = copy.deepcopy(rows[name][i] if i < len(rows[name]) else zero)
    return v.protocol.returned(dict(data={'Some': data}, error={'None': True}))


class ReferenceBodyTypes(unittest.TestCase):
    def test_node_modes_and_real_projection_paths(self):
        for case in v.fixtures():
            if 'diagnostic' in case['expected']:
                continue
            output = observation(case)
            v.check(case, json.dumps(output))
            for field in ('kind', 'type_id'):
                bad = copy.deepcopy(output)
                bad['value']['data']['Some']['n0'][field] += 1
                with self.assertRaises(ValueError):
                    v.check(case, json.dumps(bad))
            if case['expected']['paths']:
                bad = copy.deepcopy(output)
                bad['value']['data']['Some']['s0'] += 1
                with self.assertRaises(ValueError):
                    v.check(case, json.dumps(bad))

    def test_diagnostic_position_is_exact(self):
        for case in v.fixtures():
            if 'diagnostic' not in case['expected']:
                continue
            d = case['expected']['diagnostic']
            error = dict(phase=d['phase'], code=d['code'], position=v.position(case['source'].encode(), d['byte_offset']))
            output = v.protocol.returned(dict(data={'None': True}, error={'Some': error}))
            v.check(case, json.dumps(output))
            error['position']['byte_offset'] += 1
            with self.assertRaises(ValueError):
                v.check(case, json.dumps(output))

    def test_unexecuted_body_suite_cannot_claim_borrowing(self):
        with tempfile.TemporaryDirectory() as tmp:
            def stop(*args, **kwargs):
                raise RuntimeError('not executed')
            result = {}
            with self.assertRaises(RuntimeError):
                v.accept(SimpleNamespace(directory=Path(tmp), run=stop), Path('not-run'), 'not-run', result)
            self.assertEqual(result['status'], 'incomplete')
            self.assertIs(result['reference_body_types_verified'], False)
            self.assertIs(result['reference_borrowing_verified'], False)
