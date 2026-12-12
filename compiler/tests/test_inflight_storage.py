import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from compiler import verify_inflight_storage as v


class InflightStorageProtocolTests(unittest.TestCase):
    def test_scope_alias_order_and_proof_guard_cannot_be_forged(self):
        case = v.fixtures()[6]
        good = v.protocol.returned(v.expected(case))
        self.assertEqual(v.check(case, json.dumps(good)), good['value'])
        for key, value in [('scope', 0), ('ordinal', 2), ('new_place', False),
                           ('lookup_ok', False), ('distinct', False), ('value', True)]:
            bad = copy.deepcopy(good)
            bad['value']['r0'][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                v.check(case, json.dumps(bad))
        bad = copy.deepcopy(good)
        bad['value']['path_phase'] = 0
        bad['value']['path_code'] = 0
        with self.assertRaises(ValueError):
            v.check(case, json.dumps(bad))

    def test_fixture_flags_cannot_weaken_position_priors(self):
        original = json.loads(v.FIXTURES.read_text(encoding='utf-8'))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'fixture.json'
            for key, value in [('root_ok', False), ('scope_ok', 1), ('value', True)]:
                data = copy.deepcopy(original)
                data['cases'][0]['rows'][0][key] = value
                path.write_text(json.dumps(data), encoding='utf-8')
                with patch.object(v, 'FIXTURES', path), self.subTest(key=key), self.assertRaises(ValueError):
                    v.fixtures()

    def test_failed_native_build_retains_incomplete_claims(self):
        class FailedRecorder:
            def run(self, *args, **kwargs):
                raise RuntimeError('native compiler unavailable')

        with tempfile.TemporaryDirectory() as directory:
            recorder = FailedRecorder()
            recorder.directory = Path(directory)
            result = {}
            with self.assertRaises(RuntimeError):
                v.accept(recorder, Path('cappu'), 'missing-cc', result)
            self.assertEqual(result['status'], 'incomplete')
            self.assertFalse(result['prepared_positions_verified'])
            self.assertFalse(result['initialization_and_moves_verified'])
            self.assertFalse(result['user_execution_verified'])


if __name__ == '__main__':
    unittest.main()
