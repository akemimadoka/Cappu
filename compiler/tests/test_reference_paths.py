"""Source paths must not confuse a copied value, a descriptor and its referent."""
import copy
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from compiler import verify_reference_paths as v


def observation(case):
    places, paths = [], []
    for p in case['expected']['places']:
        places.append({**p, 'path': dict(start=len(paths), count=len(p['path']))})
        paths.extend(p['path'])
    values = [{k: {'None': True} if index is None else {'Some': index}
               for k, index in zip(('view', 'place'), row)} for row in case['expected']['values']]
    rows = dict(places=places, paths=paths, values=values); data = {}
    for name, prefix, _, _, _, cap, zero in v.TABLES:
        data[name] = len(rows[name])
        for i in range(cap):
            data[prefix + str(i)] = copy.deepcopy(rows[name][i] if i < len(rows[name]) else zero)
    return v.protocol.returned(dict(data={'Some': data}, error={'None': True}))


class ReferenceSources(unittest.TestCase):
    def test_origins_paths_and_value_roles_are_exact(self):
        for case in v.fixtures():
            if 'error' in case['expected']:
                expected = dict(data={'None': True}, error={'Some': case['expected']['error']})
                raw = v.protocol.returned(copy.deepcopy(expected))
                v.check(case, json.dumps(raw))
                raw['value']['error']['Some']['code'] = 9
                with self.assertRaises(ValueError):
                    v.check(case, json.dumps(raw))
                continue
            raw = observation(case)
            v.check(case, json.dumps(raw))
            changes = [lambda d: d.update(values=True),
                       lambda d: d['v0'].update(place={'Some': 99}),
                       lambda d: d['v15'].update(view={'Some': 0})]
            if case['expected']['places']:
                changes.extend([lambda d: d['p0'].update(root=99),
                                lambda d: d['p0'].update(local=not d['p0']['local']),
                                lambda d: d['p0'].update(function=99),
                                lambda d: d['p0'].update(mode=2 if d['p0']['mode'] == 1 else 1),
                                lambda d: d['v0'].update(view={'None': True})])
            if any(p['path'] for p in case['expected']['places']):
                changes.append(lambda d: d.update(s0=d['s0'] + 1))
            for change in changes:
                bad = copy.deepcopy(raw)
                change(bad['value']['data']['Some'])
                with self.assertRaises(ValueError):
                    v.check(case, json.dumps(bad))

    def test_copied_local_loses_source_address_but_reference_alias_keeps_it(self):
        alias, copied = v.fixtures()[5:7]
        self.assertEqual(alias['expected']['values'][1], [0, None])
        self.assertEqual(copied['expected']['values'][2], [None, None])
        bad = observation(copied)
        bad['value']['data']['Some']['v2']['place'] = {'Some': 0}
        with self.assertRaises(ValueError):
            v.check(copied, json.dumps(bad))

    def test_unexecuted_suite_does_not_claim_borrow_permissions(self):
        with tempfile.TemporaryDirectory() as tmp:
            def stop(*args, **kwargs):
                raise RuntimeError('not executed')
            result = {}
            with self.assertRaises(RuntimeError):
                v.accept(SimpleNamespace(directory=Path(tmp), run=stop), Path('not-run'), 'not-run', result)
            self.assertEqual(result['status'], 'incomplete')
            self.assertIs(result['reference_sources_verified'], False)
            self.assertIs(result['reference_borrowing_verified'], False)
