"""Corruption controls for the seed-only A4b oracle."""

import copy
import json
import unittest

from compiler import verify_resource_reference as reference


class ResourceReferenceTests(unittest.TestCase):
    def setUp(self):
        self.cases = {case['id']: case for case in reference.fixtures()}

    def test_frozen_scope_is_explicitly_seed_only(self):
        self.assertEqual(len(self.cases), 24)
        self.assertEqual(self.cases['C578']['expected']['value'], {'resource': 1})

    def test_equal_resource_counts_do_not_hide_a_swapped_identity(self):
        case = self.cases['C578']
        forged = copy.deepcopy(case['expected'])
        forged['value'] = {'resource': 0}
        with self.assertRaises(reference.scalar.ReferenceFailure):
            reference.check(case, json.dumps(forged), '')

    def test_missing_capability_discharge_is_rejected(self):
        case = self.cases['C572']
        forged = copy.deepcopy(case['expected'])
        forged['capabilities_consumed'] = []
        with self.assertRaises(reference.scalar.ReferenceFailure):
            reference.check(case, json.dumps(forged), '')

    def test_bool_cannot_replace_an_integer_identity(self):
        case = self.cases['C573']
        forged = copy.deepcopy(case['expected'])
        forged['value'] = {'resource': False}
        with self.assertRaises(reference.scalar.ReferenceFailure):
            reference.check(case, json.dumps(forged), '')

    def test_cleanup_events_require_order_and_multiplicity(self):
        case = self.cases['C587']
        reference.check(case, json.dumps(case['expected']), 'observe[2]\nobserve[1]\n')
        for stderr in ('observe[1]\nobserve[2]\n', 'observe[2]\n', 'observe[2]\nobserve[1]\nobserve[1]\n'):
            with self.subTest(stderr=stderr), self.assertRaises(reference.scalar.ReferenceFailure):
                reference.check(case, json.dumps(case['expected']), stderr)

    def test_success_cannot_hide_a_diagnostic_or_a_second_json_value(self):
        case = self.cases['C572']
        for stdout, stderr in ((json.dumps(case['expected']), 'error[E3002]: hidden'),
                               (json.dumps(case['expected']) + '{}', '')):
            with self.subTest(stdout=stdout), self.assertRaises(reference.scalar.ReferenceFailure):
                reference.check(case, stdout, stderr)

    def test_trap_requires_its_exact_location_and_stops_cleanup(self):
        case = self.cases['C594']
        location = reference.position(case['source'].encode(), case['expected']['byte_offset'])
        diagnostic = f"input:{location['line']}:{location['column']}: error[E4010]: overflow"
        reference.check(case, '', 'observe[9]\n' + diagnostic)
        for stderr in ('observe[9]\nobserve[10]\n' + diagnostic,
                       diagnostic + '\nobserve[9]',
                       'observe[9]\ninput:1:1: error[E4010]: overflow',
                       'observe[9]\n' + diagnostic + '\nerror[E3002]: hidden'):
            with self.subTest(stderr=stderr), self.assertRaises(reference.scalar.ReferenceFailure):
                reference.check(case, '', stderr)

    def test_static_rejection_cannot_be_a_runtime_resource_limit(self):
        case = self.cases['C576']
        reference.check(case, '', 'input:1:1: error[E3002]: leaked')
        with self.assertRaises(reference.scalar.ReferenceFailure):
            reference.check(case, '', 'input:1:1: error[E4004]: exhausted')


class ResourceFlowReferenceTests(unittest.TestCase):
    def setUp(self):
        self.cases = {case['id']: case for case in reference.fixtures('flow')}

    def test_partial_discharge_keeps_other_capability_live(self):
        case = self.cases['C708']
        reference.check(case, json.dumps(case['expected']), '')
        for change in (lambda v: v.__setitem__('consumed', [0]),
                       lambda v: v['capabilities_consumed'][0].__setitem__('capability', 'B')):
            forged = copy.deepcopy(case['expected'])
            change(forged)
            with self.assertRaises(reference.scalar.ReferenceFailure):
                reference.check(case, json.dumps(forged), '')

    def test_equal_counts_do_not_hide_swapped_summary_leaf_discharge(self):
        case = self.cases['C716']
        reference.check(case, json.dumps(case['expected']), '')
        forged = copy.deepcopy(case['expected'])
        forged['capabilities_consumed'][2], forged['capabilities_consumed'][3] = (
            forged['capabilities_consumed'][3], forged['capabilities_consumed'][2])
        with self.assertRaises(reference.scalar.ReferenceFailure):
            reference.check(case, json.dumps(forged), '')

    def test_wide_ledger_cannot_lose_or_duplicate_last_capability(self):
        case = self.cases['C722']
        reference.check(case, json.dumps(case['expected']), '')
        for truncate in (False, True):
            forged = copy.deepcopy(case['expected'])
            if truncate:
                forged['capabilities_consumed'] = forged['capabilities_consumed'][:64]
            else:
                forged['capabilities_consumed'][-1] = copy.deepcopy(forged['capabilities_consumed'][-2])
            with self.subTest(truncate=truncate), self.assertRaises(reference.scalar.ReferenceFailure):
                reference.check(case, json.dumps(forged), '')

    def test_fresh_iteration_cannot_discharge_previous_iteration_identity(self):
        case = self.cases['C721']
        reference.check(case, json.dumps(case['expected']), '')
        forged = copy.deepcopy(case['expected'])
        forged['capabilities_consumed'][-1]['resource'] = 0
        with self.assertRaises(reference.scalar.ReferenceFailure):
            reference.check(case, json.dumps(forged), '')

    def test_type_or_loop_rejection_cannot_be_range_unsupported(self):
        for key in ('C712', 'C720'):
            case = self.cases[key]
            reference.check(case, '', 'input:1:1: error[' + case['expected']['code'] + ']: invalid')
            with self.subTest(case=key), self.assertRaises(reference.scalar.ReferenceFailure):
                reference.check(case, '', 'input:1:1: error[E0002]: unsupported')


if __name__ == '__main__':
    unittest.main()
