import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from compiler import verify_inflight_checked as v


class InflightCheckedProtocolTests(unittest.TestCase):
    def test_identity_capability_and_cell_facts_cannot_be_forged(self):
        case = v.fixtures()[1]
        good = v.protocol.returned(v.expected(case))
        self.assertEqual(v.check(case, json.dumps(good)), good['value'])
        for key, value in [('caps', 0), ('slots', 0), ('pending', 2), ('separate_source', True), ('caps', True)]:
            bad = copy.deepcopy(good)
            bad['value']['r0'][key] = value
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                v.check(case, json.dumps(bad))
        for key, value in [('aligned', False), ('fresh', 2), ('mode', False), ('input_matches', False)]:
            bad = copy.deepcopy(good)
            bad['value'][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                v.check(case, json.dumps(bad))

    def test_return_state_handoff_and_plan_result_are_required(self):
        case = v.fixtures()[10]
        good = v.protocol.returned(v.expected(case))
        self.assertEqual(good['value']['input_pending'], 1)
        self.assertEqual((good['value']['plan_phase'], good['value']['plan_code']), (0, 0))
        # The in-flight return plans; reporting the former 10/10 guard is a forgery.
        for key, value in [('input_pending', 0), ('plan_phase', 10), ('plan_code', 10), ('plan_at', 493), ('rigid', True)]:
            bad = copy.deepcopy(good)
            bad['value'][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                v.check(case, json.dumps(bad))
        bad = copy.deepcopy(good)
        bad['issued'] = [0]
        with self.assertRaises(ValueError):
            v.check(case, json.dumps(bad))

    def test_fixture_grant_and_focus_types_remain_strict(self):
        original = json.loads(v.FIXTURES.read_text(encoding='utf-8'))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'fixture.json'
            for section in ('grant', 'focus', 'error'):
                data = copy.deepcopy(original)
                if section == 'grant':
                    data['cases'][0]['grants'][0]['function'] = False
                elif section == 'focus':
                    data['cases'][0]['focus']['at'] = False
                else:
                    data['cases'][0]['error']['at'] = False
                path.write_text(json.dumps(data), encoding='utf-8')
                with patch.object(v, 'FIXTURES', path), self.subTest(section=section), self.assertRaises(ValueError):
                    v.fixtures()


if __name__ == '__main__':
    unittest.main()
