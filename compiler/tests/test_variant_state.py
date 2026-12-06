"""Member candidates, partial payloads and absence are distinct observations."""
import copy
import json
import unittest

from compiler import verify_scalar_reference as protocol
from compiler import verify_variant_state as state
from compiler import verify_variant_state_scale as scale


class VariantStateTests(unittest.TestCase):
    def test_frozen_matrix_and_partial_payload_observations(self):
        rows = state.fixtures()
        self.assertEqual(len(rows), 36)
        self.assertEqual(rows[19]['expected']['queries'][0], dict(found=True, reachable=True,
            initialized=1, present=2, selection=2, members=1))
        self.assertEqual(rows[35]['queries'][2]['root'], 1)

    def test_partial_and_member_selection_cannot_be_forged(self):
        for index, field, replacement in [(19, 'initialized', 2), (19, 'present', 0),
                                           (10, 'selection', 2), (22, 'members', 1)]:
            case = state.fixtures()[index]
            raw = protocol.returned(state.expected_value(case))
            if 'error' in case['expected']:
                raw['value']['error']['Some']['code'] = replacement
            else:
                raw['value']['q0'][field] = replacement
            with self.assertRaises(ValueError):
                state.check(case, json.dumps(raw))

    def test_boolean_and_float_are_not_state_numbers(self):
        case = state.fixtures()[0]
        for field in ('initialized', 'present', 'selection', 'members'):
            for replacement in (True, 2.0):
                raw = protocol.returned(state.expected_value(case))
                raw['value']['q0'][field] = replacement
                with self.assertRaises(ValueError):
                    state.check(case, json.dumps(raw))

    def test_dead_paths_and_unused_slots_are_exact(self):
        case = state.fixtures()[25]
        for slot, key, value in [('q0', 'reachable', True), ('q0', 'initialized', 2),
                                  ('q7', 'found', True), ('q7', 'members', False)]:
            raw = protocol.returned(state.expected_value(case))
            raw['value'][slot][key] = value
            with self.assertRaises(ValueError):
                state.check(case, json.dumps(raw))

    def test_wide_probes_preserve_high_members_and_budget_errors(self):
        probes = protocol.decode(state.FIXTURES.read_text(encoding='utf-8'))['probes']
        self.assertEqual(len(probes), 4)
        raw = state.expected_probe(probes[1])
        self.assertTrue(raw['value']['low'] and raw['value']['high'])
        self.assertEqual(raw['value']['count'], 70)
        for key, value in [('high', False), ('count', 64), ('selected', 2.0)]:
            bad = copy.deepcopy(raw)
            bad['value'][key] = value
            with self.assertRaises(ValueError):
                protocol.require_equal(probes[1], bad, raw, 'corrupt_wide_state')
        for case in probes[2:]:
            self.assertEqual(case['expected']['error'], dict(phase=8, code=10, byte_offset=0))

    def test_padded_sources_keep_state_oracles_and_shift_storage_identity(self):
        originals = {c['id']: c for c in state.fixtures()}
        self.assertEqual(len(state.padded_cases()), 9)
        for case in state.padded_cases():
            original = originals[case['id'].removeprefix('padded-')]
            self.assertTrue(case['source'].endswith(original['source']))
            state.check(case, json.dumps(protocol.returned(state.expected_value(case))))
            for old, new in zip(original['queries'], case['queries']):
                self.assertGreater(new['at'], old['at'])
                self.assertEqual(new['root']-old['root'], 1 if old['root_kind'] in (2, 3) else 0)

    def test_extra_state_size_and_foreign_function_are_strict_observations(self):
        for case in scale.fixtures():
            value = scale.expected_value(case)
            scale.check(case, json.dumps(protocol.returned(value)))
            for key, replacement in [('extra_states', value['extra_states']+1), ('unions', True)]:
                bad = copy.deepcopy(value)
                bad[key] = replacement
                with self.assertRaises(ValueError):
                    scale.check(case, json.dumps(protocol.returned(bad)))
            value['last']['foreign'] = False
            with self.assertRaises(ValueError):
                scale.check(case, json.dumps(protocol.returned(value)))


if __name__ == '__main__':
    unittest.main()
