"""The generic instance observer must reject wrong instances, arguments and diagnostics."""
import copy
import json
from pathlib import Path
import re
import tempfile
from types import SimpleNamespace
import unittest

from compiler import verify_generic_instances as v


def zero():
    return dict(id=0, kind=0, declaration=0, caps=0)


def encode(source, name):
    for id_, spelled in v.PRIMITIVES.items():
        if spelled == name:
            return dict(id=id_, kind=0, declaration=0, caps=0)
    params = [n for group in re.findall(r'\bfn\s+[A-Za-z_]\w*\s*<([^>]*)>', source)
              for n in re.findall(r'(?:^|,)\s*([A-Za-z_]\w*)', group)]
    if name in params:
        return dict(id=7, kind=6, declaration=params.index(name), caps=0)
    base, _, caps = name.partition('+')
    names = re.findall(r'\b(?:type|class)\s+([A-Za-z_]\w*)', source)
    return dict(id=7, kind=2, declaration=names.index(base), caps=int(caps or 0))


class GenericInstances(unittest.TestCase):
    def raw(self, case):
        f, source = case['f0'], case['source']
        empty = dict(function=0, at=0, n=0, a0=zero(), a1=zero())
        value = dict(error={'None': True}, count=0, **{f'i{i}': empty for i in range(v.LIMIT)})
        if 'instances' not in f:
            value['error'] = {'Some': dict(phase=f['phase'], code=f['code'], position=v.position_of(source.encode(), f))}
            return v.protocol.returned(value)
        functions = re.findall(r'\bfn\s+([A-Za-z_]\w*)', source)
        value['count'] = len(f['instances'])
        for i, n in enumerate(f['instances']):
            args = [encode(source, a) for a in n['arguments']] + [zero(), zero()]
            value[f'i{i}'] = dict(function=functions.index(n['function']), at=v.position_of(source.encode(), n)['byte_offset'],
                                  n=len(n['arguments']), a0=args[0], a1=args[1])
        return v.protocol.returned(value)

    def test_observations(self):
        for case in v.fixtures():
            raw = self.raw(case)
            v.check(case, json.dumps(raw))
            corrupt = copy.deepcopy(raw)
            if 'instances' in case['f0']:
                corrupt['value']['i0']['at'] += 1
                variants = [corrupt]
                other = copy.deepcopy(raw)
                other['value']['i0']['a0']['id'] = (other['value']['i0']['a0']['id'] + 1) % 6
                other['value']['i0']['a0']['kind'] = 0
                variants.append(other)
                fewer = copy.deepcopy(raw)
                fewer['value']['count'] -= 1
                variants.append(fewer)
            else:
                corrupt['value']['error']['Some']['code'] += 1
                variants = [corrupt]
            for broken in variants:
                with self.assertRaises(ValueError):
                    v.check(case, json.dumps(broken))

    def test_fixture_rules(self):
        cases = v.fixtures()
        self.assertEqual({c['stage0'].get('code') for c in cases} - {None}, set(v.RULES.values()))

    def test_unexecuted_check_stays_incomplete(self):
        def stop(*args, **kwargs):
            raise RuntimeError('stopped')
        with tempfile.TemporaryDirectory() as folder:
            result = {}
            with self.assertRaises(RuntimeError):
                v.accept(SimpleNamespace(directory=Path(folder), run=stop), Path('missing'), 'missing', result)
            self.assertEqual(result['status'], 'incomplete')
            self.assertIs(result['generic_instances_verified'], False)


if __name__ == '__main__':
    unittest.main()
