"""Reject erased descriptor identities, capability requirements and body guards."""
import copy
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from compiler import verify_reference_model as v


class ReferenceModel(unittest.TestCase):
    def test_complete_identity_and_referent_observations(self):
        for case in v.fixtures():
            e = case['expected']
            if 'parameters' not in e:
                continue
            uses = e['parameters']
            data = dict(types=e['types'], count=len(uses), **{f'u{i}': uses[i] if i < len(uses) else v.ZERO for i in range(4)})
            output = dict(data={'Some': data}, error={'None': True})
            v.check(case, json.dumps(v.protocol.returned(output)))
            for change in [lambda u: u.update(id=u['id'] + 1),
                           lambda u: u['ty'].update(kind=u['ty']['kind'] + 1),
                           lambda u: u['ty'].update(base=u['ty']['base'] + 1),
                           lambda u: u['ty'].update(copyable=not u['ty']['copyable']),
                           lambda u: u['ty'].update(discardable=not u['ty']['discardable']),
                           lambda u: u['ty']['fields'].update(count=1),
                           lambda u: u['ty']['capabilities'].update(count=u['ty']['capabilities']['count'] + 1),
                           lambda u: u.update(required=u['required'] + 1),
                           lambda u: u.update(c0=u['c0'] + 1)]:
                bad = copy.deepcopy(output)
                change(bad['data']['Some']['u0'])
                with self.assertRaises(ValueError):
                    v.check(case, json.dumps(v.protocol.returned(bad)))

    def test_explicit_model_cannot_upgrade_to_body_or_contracts(self):
        for case in v.fixtures()[:9]:
            at = case['source'].encode().index(b'&')
            output = dict(ordinary=dict(phase=4, code=10, at=at),
                          body=dict(phase=5, code=10, at=at), contracts=dict(phase=5, code=10, at=at))
            v.check_guards(case, json.dumps(v.protocol.returned(output)))
            for key in output:
                for field, value in [('phase', 0), ('code', 0), ('at', at + 1)]:
                    bad = copy.deepcopy(output)
                    bad[key][field] = value
                    with self.assertRaises(ValueError):
                        v.check_guards(case, json.dumps(v.protocol.returned(bad)))

    def test_same_code_at_wrong_source_position_is_rejected(self):
        for case in v.fixtures()[10:]:
            e = case['expected']['diagnostic']
            diagnostic = dict(phase=e['phase'], code=e['code'], position=v.position(case['source'].encode(), e['byte_offset']))
            output = dict(data={'None': True}, error={'Some': diagnostic})
            v.check(case, json.dumps(v.protocol.returned(output)))
            diagnostic['position']['byte_offset'] += 1
            with self.assertRaises(ValueError):
                v.check(case, json.dumps(v.protocol.returned(output)))

    def test_unexecuted_suite_does_not_claim_borrowing(self):
        with tempfile.TemporaryDirectory() as tmp:
            def stop(*args, **kwargs):
                raise RuntimeError('not executed')
            result = {}
            with self.assertRaises(RuntimeError):
                v.accept(SimpleNamespace(directory=Path(tmp), run=stop), Path('not-run'), 'not-run', result)
            self.assertEqual(result['status'], 'incomplete')
            self.assertIs(result['reference_type_identities_verified'], False)
            self.assertIs(result['reference_borrowing_verified'], False)
