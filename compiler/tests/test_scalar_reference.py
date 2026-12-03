"""Negative controls for the seed-only B03 oracle verifier."""

import contextlib
import copy
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from compiler import verify_scalar_reference as reference


class ScalarReferenceControls(unittest.TestCase):
    def setUp(self):
        self.cases = reference.fixtures()
        self.integer = next(c for c in self.cases if c['expected'].get('outcome', {}).get('value') == 14)
        self.boolean = next(c for c in self.cases if c['name'] == 'false-comparison-result')
        self.trap = next(c for c in self.cases if c['group'] == 'N03')
        self.reject = next(c for c in self.cases if c['group'] == 'N02')

    def test_fixed_results_are_type_sensitive(self):
        reference.check_outcome(self.integer, json.dumps(reference.returned(14)))
        reference.check_outcome(self.boolean, json.dumps(reference.returned(False)))
        for case, value in [(self.integer, 14.0), (self.boolean, 0)]:
            with self.subTest(value=value), self.assertRaises(reference.ReferenceFailure):
                reference.check_outcome(case, json.dumps(reference.returned(value)))

    def test_effects_and_missing_fields_cannot_hide_behind_the_right_value(self):
        good = reference.returned(14)
        for key, value in [('issued', [0]), ('consumed', [0]), ('choices_used', True),
                           ('capabilities_consumed', [{'resource': 0}])]:
            bad = {**good, key: value}
            with self.subTest(key=key), self.assertRaises(reference.ReferenceFailure):
                reference.check_outcome(self.integer, json.dumps(bad))
        del good['issued']
        with self.assertRaises(reference.ReferenceFailure):
            reference.check_outcome(self.integer, json.dumps(good))

    def test_json_duplicates_nonfinite_numbers_and_wrong_status_are_rejected(self):
        for bad in ['{"status":"returned","status":"trapped"}', '{"value":NaN}',
                    '{"status":"trapped","value":14}']:
            with self.subTest(bad=bad), self.assertRaises(reference.ReferenceFailure):
                reference.check_outcome(self.integer, bad)

    def test_domain_trap_requires_exact_code_position_and_single_diagnostic(self):
        position = reference.verify_lexer.position(self.trap['source'].encode(),
                                                   self.trap['expected']['outcome']['byte_offset'])
        good = f"source:{position['line']}:{position['column']}: error[E4010]: overflow\n"
        reference.check_outcome(self.trap, good)
        for bad in [good.replace('E4010', 'E4004'), good.replace(f":{position['column']}:", ':999:'),
                    good + good, good + 'error[E4004]: fuel exhausted\n']:
            with self.subTest(bad=bad), self.assertRaises(reference.ReferenceFailure):
                reference.check_outcome(self.trap, bad)

    def test_query_must_identify_the_frontend_phase_and_exact_position(self):
        e = self.reject['expected']['diagnostic']
        error = {'phase': e['phase'], 'code': e['code'],
                 'position': reference.verify_lexer.position(self.reject['source'].encode(), e['byte_offset'])}
        good = reference.returned({'data': {'None': True}, 'error': {'Some': error}})
        reference.check_query(self.reject, json.dumps(good))
        for field in ['phase', 'code', 'position']:
            bad = copy.deepcopy(good)
            if field == 'position':
                bad['value']['error']['Some']['position']['byte_offset'] += 1
            else:
                bad['value']['error']['Some'][field] = 0
            with self.subTest(field=field), self.assertRaises(reference.ReferenceFailure):
                reference.check_query(self.reject, json.dumps(bad))

    def test_entry_boundary_is_an_accepted_source_with_a_separate_limit(self):
        case = next(c for c in self.cases if c['name'] == 'entry-needs-arguments')
        good = reference.returned({'data': {'Some': {'entry_code': 2, 'entry_byte': 3}},
                                   'error': {'None': True}})
        reference.check_query(case, json.dumps(good))
        good['value']['data']['Some']['entry_code'] = 0
        with self.assertRaises(reference.ReferenceFailure):
            reference.check_query(case, json.dumps(good))

    def test_manifest_must_preserve_case_set_and_existing_reject_oracles(self):
        original = json.loads(reference.FIXTURES.read_text(encoding='utf-8'))
        variants = []
        duplicate = copy.deepcopy(original)
        duplicate['cases'][1]['id'] = duplicate['cases'][0]['id']
        variants.append(duplicate)
        missing = copy.deepcopy(original)
        missing['cases'].pop()
        variants.append(missing)
        changed = copy.deepcopy(original)
        next(c for c in changed['cases'] if c['group'] == 'N02')['expected']['diagnostic']['code'] = 0
        variants.append(changed)
        retired = copy.deepcopy(original)
        retired['implementation_status'] = 'retired'
        variants.append(retired)
        with tempfile.TemporaryDirectory() as directory:
            p = Path(directory) / 'cases.json'
            for manifest in variants:
                p.write_text(json.dumps(manifest), encoding='utf-8')
                with patch.object(reference, 'FIXTURES', p), self.assertRaises(reference.ReferenceFailure):
                    reference.fixtures()

    def test_missing_tool_reports_scoped_incomplete_and_restores_cc(self):
        previous = os.environ.get('CC')
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary) / 'run'
            with contextlib.redirect_stdout(io.StringIO()):
                result = reference.main(['--cappu', 'missing-cappu', '--cc', 'cappu-no-such-cc',
                                         '--output', str(directory)])
            report = json.loads((directory / 'report.json').read_text())
            self.assertEqual(result, 2)
            self.assertEqual(report['status'], 'incomplete')
            self.assertEqual(report['profile'], 'scoped')
            self.assertFalse(report['complete_acceptance'])
            self.assertEqual(report['commands'], [])
        self.assertEqual(os.environ.get('CC'), previous)


if __name__ == '__main__':
    unittest.main()
