"""Negative controls for frozen B9 reference execution priors and scope claims."""
import copy
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from compiler import verify_reference_execution as v
from compiler import verify_resource_reference as reference


class ReferenceExecution(unittest.TestCase):
    def test_frozen_matrix_and_reference_boundary(self):
        data = json.loads(v.FIXTURES.read_text(encoding='utf-8'))
        self.assertEqual(len(v.validate(data)), 14)
        for change in [lambda d: d['cases'].pop(),
                       lambda d: d.update(scope='f0-verified'),
                       lambda d: d.update(range='C5100-C5199'),
                       lambda d: d['cases'][0].update(source='fn main(){}'),
                       lambda d: d['cases'][0]['expected'].update(value=11),
                       lambda d: d['cases'][9].update(events=[1, 3, 2, 4]),
                       lambda d: d['cases'][10]['expected'].update(byte_offset=31),
                       lambda d: d['cases'][11]['expected'].update(code='E2001'),
                       lambda d: d['cases'][5]['expected']['issued'][0].update(id=False),
                       lambda d: d['cases'][5].update(bindings={})]:
            bad = copy.deepcopy(data)
            change(bad)
            with self.assertRaises(ValueError):
                v.validate(bad)

    def test_independent_values_order_and_capability_ledgers(self):
        cases = v.fixtures()
        self.assertEqual([c['expected']['value'] for c in cases[:10]],
                         [10, 7, 49, 23, 55, 3, 6, 15, 52, 1234])
        for case in cases[:10]:
            output = json.dumps(case['expected'])
            trace = ''.join(f'observe[{n}]\n' for n in case['events'])
            v.check(case, output, trace)
            bad = copy.deepcopy(case['expected'])
            bad['value'] += 1
            with self.assertRaises(ValueError):
                v.check(case, json.dumps(bad), trace)
        case = cases[9]
        for trace in ['observe[2]\nobserve[1]\nobserve[3]\nobserve[4]\n', 'observe[1]\nobserve[2]\nobserve[3]\n']:
            with self.assertRaises(ValueError):
                v.check(case, json.dumps(case['expected']), trace)
        case = cases[5]
        for change in [lambda e: e.update(consumed=[]),
                       lambda e: e['issued'][0].update(id=1),
                       lambda e: e['capabilities_consumed'].pop(),
                       lambda e: e.update(choices_used=True)]:
            bad = copy.deepcopy(case['expected'])
            change(bad)
            with self.assertRaises(ValueError):
                v.check(case, json.dumps(bad), '')

    def test_trap_is_located_and_produces_no_value(self):
        case = v.fixtures()[10]
        at = reference.position(case['source'].encode(), case['expected']['byte_offset'])
        diagnostic = f"input:{at['line']}:{at['column']}: error[E4010]: division by zero\n"
        v.check(case, '', diagnostic)
        for output, error in [('{"status":"returned","value":4}', diagnostic),
                              ('', diagnostic.replace(f":{at['column']}:", f":{at['column'] + 1}:")),
                              ('', diagnostic.replace('E4010', 'E4001'))]:
            with self.assertRaises(ValueError):
                v.check(case, output, error)

    def test_rejection_cannot_produce_value_or_runtime_events(self):
        for case in v.fixtures()[11:]:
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
