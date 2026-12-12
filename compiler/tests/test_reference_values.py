"""Negative controls for call-period reference observations and scope claims."""
import copy
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from compiler import verify_reference_values as v


class CallPeriodReferences(unittest.TestCase):
    def test_frozen_matrix_and_reference_boundary(self):
        data = json.loads(v.FIXTURES.read_text(encoding='utf-8'))
        self.assertEqual(len(v.validate(data)), 15)
        for change in [lambda d: d['cases'].pop(),
                       lambda d: d.update(scope='f0-verified'),
                       lambda d: d['cases'][0].update(source='fn main(){}'),
                       lambda d: d['cases'][8]['expected'].update(code='E2001'),
                       lambda d: d['cases'][5]['expected']['issued'][0].update(id=False)]:
            bad = copy.deepcopy(data)
            change(bad)
            with self.assertRaises(ValueError):
                v.validate(bad)

    def test_independent_values_order_and_capability_ledgers(self):
        cases = v.fixtures()
        self.assertEqual([c['expected']['value'] for c in cases[:8]],
                         [23, 34, 76, 16, 9, 9, 6, 6])
        self.assertEqual(cases[6]['events'], [1, 2])
        for case in cases[:8]:
            output = json.dumps(case['expected'])
            trace = ''.join(f'observe[{n}]\n' for n in case['events'])
            v.check(case, output, trace)
            bad = copy.deepcopy(case['expected'])
            bad['value'] += 1
            with self.assertRaises(ValueError):
                v.check(case, json.dumps(bad), trace)
        case = cases[6]
        for trace in ['observe[2]\nobserve[1]\n', 'observe[1]\n', 'observe[1]\nobserve[2]\nobserve[3]\n']:
            with self.assertRaises(ValueError):
                v.check(case, json.dumps(case['expected']), trace)
        for case in (cases[5], cases[7]):
            for change in [lambda e: e.update(consumed=[]),
                           lambda e: e['issued'][0].update(id=1),
                           lambda e: e['capabilities_consumed'].pop(),
                           lambda e: e.update(choices_used=True)]:
                bad = copy.deepcopy(case['expected'])
                change(bad)
                with self.assertRaises(ValueError):
                    v.check(case, json.dumps(bad), '')

    def test_rejection_cannot_produce_value_or_runtime_events(self):
        for case in v.fixtures()[8:]:
            diagnostic = f"input:1:1: error[{case['expected']['code']}]: rejected\n"
            v.check(case, '', diagnostic)
            for output, error in [('{}', diagnostic),
                                  ('', 'observe[1]\n' + diagnostic),
                                  ('', diagnostic.replace(case['expected']['code'], 'E0002'))]:
                with self.assertRaises(ValueError):
                    v.check(case, output, error)

    def test_unexecuted_report_remains_incomplete(self):
        with tempfile.TemporaryDirectory() as tmp:
            def stop(*args, **kwargs):
                raise RuntimeError('not executed')
            result = {}
            recorder = SimpleNamespace(directory=Path(tmp), run=stop)
            with self.assertRaises(RuntimeError):
                v.accept(recorder, Path('not-run'), 'not-run', result)
            self.assertEqual(result['status'], 'incomplete')
            self.assertEqual(result['mode'], 'reference-only')
            self.assertIs(result['f0_references_verified'], False)
            self.assertIs(result['native_reference_programs_verified'], False)
