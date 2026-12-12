import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from compiler import verify_inflight_state as v


class InflightStateProtocolTests(unittest.TestCase):
    def test_early_return_snapshots_do_not_accept_premature_move_or_revived_source(self):
        case = v.fixtures()[2]
        good = v.protocol.returned(v.expected(case))
        self.assertEqual(v.check(case, json.dumps(good)), good['value'])
        for key, value in [('pending', 0), ('source', 2), ('created', 0), ('retired', 1), ('pending', True)]:
            bad = copy.deepcopy(good)
            bad['value']['r0'][key] = value
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                v.check(case, json.dumps(bad))

    def test_union_snapshots_factory_guards_and_envelope_are_strict(self):
        case = v.fixtures()[8]
        good = v.protocol.returned(v.expected(case))
        for key, value in [('selection', 0), ('members', 0), ('consumed', 0)]:
            bad = copy.deepcopy(good)
            bad['value']['r0'][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                v.check(case, json.dumps(bad))
        for key in ('guarded', 'requires_mode', 'reachable'):
            bad = copy.deepcopy(good)
            bad['value'][key] = False
            with self.subTest(key=key), self.assertRaises(ValueError):
                v.check(case, json.dumps(bad))
        bad = copy.deepcopy(good)
        bad['issued'] = [0]
        with self.assertRaises(ValueError):
            v.check(case, json.dumps(bad))

    def test_fixture_numeric_and_rejection_fields_do_not_accept_booleans(self):
        original = json.loads(v.FIXTURES.read_text(encoding='utf-8-sig'))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'fixture.json'
            for section in ('row', 'focus', 'error'):
                data = copy.deepcopy(original)
                if section == 'row':
                    data['cases'][0]['rows'][0]['pending'] = False
                elif section == 'focus':
                    data['cases'][0]['focus']['kind'] = True
                else:
                    data['cases'][6]['error']['at'] = False
                path.write_text(json.dumps(data), encoding='utf-8')
                with patch.object(v, 'FIXTURES', path), self.subTest(section=section), self.assertRaises(ValueError):
                    v.fixtures()


if __name__ == '__main__':
    unittest.main()
