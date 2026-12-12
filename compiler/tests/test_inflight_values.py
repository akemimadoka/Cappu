"""Controls for the in-flight lifetime priors and the reference-only boundary."""
import copy
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from compiler import verify_inflight_values as v


class InflightValuePriors(unittest.TestCase):
    def setUp(self):
        self.data = json.loads(v.FIXTURES.read_text(encoding='utf-8'))

    def test_matrix_and_frozen_sources(self):
        cases = v.validate(self.data)
        self.assertEqual(len(cases), 13)
        self.assertEqual({k: sum(c['expected']['status'] == k for c in cases) for k in v.COUNTS}, v.COUNTS)
        for change in [lambda d: d['cases'].pop(),
                       lambda d: d['cases'][0].update(source=d['cases'][0]['source'] + ' '),
                       lambda d: d.update(scope='f0-verified'),
                       lambda d: d['cases'][6]['expected']['issued'][0].update(id=False),
                       lambda d: d['cases'][9]['expected'].update(byte_offset=True)]:
            bad = copy.deepcopy(self.data)
            change(bad)
            with self.assertRaises(ValueError):
                v.validate(bad)

    def test_trace_and_identity_mutations_are_rejected(self):
        case = v.fixtures()[3]
        stdout = json.dumps(case['expected'])
        stderr = ''.join(f'observe[{n}]\n' for n in case['events'])
        v.reference.check(case, stdout, stderr)
        for trace in [list(reversed(case['events'])), case['events'][:-1], [99] + case['events']]:
            with self.assertRaises(ValueError):
                v.reference.check(case, stdout, ''.join(f'observe[{n}]\n' for n in trace))
        case = v.fixtures()[6]
        for change in [lambda e: e['issued'][0].update(id=1),
                       lambda e: e.update(consumed=[]),
                       lambda e: e['capabilities_consumed'][0].update(capability='Other'),
                       lambda e: e.update(choices_used=True)]:
            bad = copy.deepcopy(case['expected'])
            change(bad)
            with self.assertRaises(ValueError):
                v.reference.check(case, json.dumps(bad), ''.join(f'observe[{n}]\n' for n in case['events']))

    def test_trap_does_not_allow_a_result_or_later_cleanup(self):
        case = v.fixtures()[9]
        at = v.reference.position(case['source'].encode(), case['expected']['byte_offset'])
        stderr = 'observe[4]\nobserve[8]\n' + f"input:{at['line']}:{at['column']}: error[E4010]: trap\n"
        v.reference.check(case, '', stderr)
        for stdout, diagnostic in [('{}', stderr), ('', stderr + 'observe[1]\n'), ('', stderr.replace('E4010', 'E4003'))]:
            with self.assertRaises(ValueError):
                v.reference.check(case, stdout, diagnostic)

    def test_reference_report_never_upgrades_to_f0(self):
        with tempfile.TemporaryDirectory() as tmp:
            def stop(*args, **kwargs):
                raise RuntimeError('tool not run')
            recorder = SimpleNamespace(directory=Path(tmp), run=stop)
            result = {}
            with self.assertRaises(RuntimeError):
                v.accept(recorder, Path('not-run'), 'not-run', result)
            self.assertEqual(result['status'], 'incomplete')
            self.assertEqual(result['mode'], 'reference-only')
            self.assertIs(result['f0_inflight_verified'], False)
            self.assertIs(result['native_reference_programs_verified'], False)


if __name__ == '__main__':
    unittest.main()
