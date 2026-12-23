"""Signature identity and kernel boundary observations must fail closed."""

import copy
import json
import unittest

from compiler import verify_resource_signatures as v


def sample():
    case = v.fixtures()[1]
    s = case['source'].encode()
    expected = case['expected']['data']
    def token(name, at):
        return dict(kind=1, start=at, end=at + len(name))
    caps, uses = [], []
    for u in expected['uses']:
        start = len(caps)
        for c in u['capabilities']:
            caps.append(dict(concept_id=c['concept_id'], consumed=c['consumed'],
                             operator=dict(kind=3, start=c['operator_byte'], end=c['operator_byte']+1),
                             name=token(c['name'], c['name_byte'])))
        uses.append(dict(name=token(u['name'], u['byte_offset']), kind=u['kind'], index=u['index'],
                         capabilities=dict(start=start, count=len(caps)-start)))
    data = dict(concepts=[token(c['name'], c['byte_offset']) for c in expected['concepts']],
                declarations=[dict(kind=d['kind'], name=token(d['name'], d['byte_offset']), fields=d['fields'], type_parameters=v.RANGE.copy()) for d in expected['declarations']],
                uses=uses, capabilities=caps,
                parameters=[dict(name=token(p['name'], p['byte_offset']), type_use=p['type_use']) for p in expected['parameters']],
                functions=[dict(name=token(f['name'], f['byte_offset']), parameters=dict(start=0 if i==0 else 1, count=len(f['parameters'])),
                                result_use={'None': True} if f['result_use'] is None else {'Some': f['result_use']}, body=f['body'], external=f['external']) for i,f in enumerate(expected['functions'])],
                fields=[], annotations=[])
    return case, data, s


class ResourceSignatureTests(unittest.TestCase):
    def test_preserved_and_consumed_identities_remain_separate(self):
        case, data, source = sample()
        self.assertTrue(v.protocol.exact(v.normalize(data, source), case['expected']['data']))
        self.assertEqual(v.negative_controls(case, data), 6)

    def test_builtin_and_nominal_types_cannot_be_interchanged(self):
        _, data, source = sample()
        data['uses'][0]['kind'] = 0
        with self.assertRaises(ValueError):
            v.normalize(data, source)

    def test_same_spelling_from_another_occurrence_is_not_equal(self):
        case, data, source = sample()
        data['capabilities'][1]['name'] = copy.deepcopy(data['capabilities'][2]['name'])
        with self.assertRaises(v.protocol.ReferenceFailure):
            v.protocol.require_equal(case, v.normalize(data, source), case['expected']['data'], 'wrong_origin')

    def test_unknown_capability_and_boolean_identity_are_rejected(self):
        for value in [999, True]:
            _, data, source = sample()
            data['capabilities'][0]['concept_id'] = value
            with self.subTest(value=value), self.assertRaises(ValueError):
                v.normalize(data, source)

    def test_erased_or_reused_capability_rows_fail(self):
        for mutation in [lambda d: d['uses'][0]['capabilities'].__setitem__('count', 0),
                         lambda d: d['uses'][1].__setitem__('capabilities', d['uses'][0]['capabilities'])]:
            _, data, source = sample(); mutation(data)
            with self.assertRaises(ValueError):
                v.normalize(data, source)

    def test_capacity_is_an_observer_limit(self):
        flat = {}
        for name,prefix,_,_,_,cap,zero in v.TABLES:
            flat[name] = 0
            for i in range(cap): flat[prefix+str(i)] = copy.deepcopy(zero)
        self.assertTrue(all(not rows for rows in v.expand(flat).values()))
        flat['uses'] = 999
        with self.assertRaises(ValueError): v.expand(flat)

    def test_unused_observer_fields_must_stay_zero(self):
        flat = {}
        for name,prefix,_,_,_,cap,zero in v.TABLES:
            flat[name] = 0
            for i in range(cap): flat[prefix+str(i)] = copy.deepcopy(zero)
        flat['k0']['consumed'] = True
        with self.assertRaises(ValueError): v.expand(flat)

    def test_success_error_none_tag_requires_a_boolean(self):
        case, data, _ = sample()
        flat = {}
        for name,prefix,_,_,_,cap,zero in v.TABLES:
            flat[name] = len(data[name])
            for i in range(cap): flat[prefix+str(i)] = copy.deepcopy(data[name][i] if i < len(data[name]) else zero)
        raw = v.protocol.returned(dict(data={'Some': flat}, error={'None': True}))
        self.assertIsNotNone(v.check(case, json.dumps(raw)))
        for flag in [1, False, None, {}]:
            bad = copy.deepcopy(raw); bad['value']['error']['None'] = flag
            with self.subTest(flag=flag), self.assertRaises(ValueError):
                v.check(case, json.dumps(bad))


if __name__ == '__main__':
    unittest.main()
