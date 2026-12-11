import copy
import json
import unittest

from compiler import verify_copy_destructor as v


class CopyDestructorProtocolTests(unittest.TestCase):
    def test_verdict_metadata_and_envelope_are_checked_exactly(self):
        for case in v.fixtures():
            good = v.protocol.returned(case['expected'])
            v.check(case, json.dumps(good))
            for key in ('phase', 'code', 'at', 'destructors'):
                bad = copy.deepcopy(good); bad['value'][key] += 1
                with self.assertRaises(ValueError): v.check(case, json.dumps(bad))
            bad = copy.deepcopy(good); bad['value']['copyable'] = int(bad['value']['copyable'])
            with self.assertRaises(ValueError): v.check(case, json.dumps(bad))
            bad = copy.deepcopy(good); bad['issued'] = [0]
            with self.assertRaises(ValueError): v.check(case, json.dumps(bad))

    def test_definition_and_zero_storage_boundaries_are_distinct(self):
        cases = {c['id']: c for c in v.fixtures()}
        self.assertEqual(cases['C4403']['expected']['phase'], 4)
        self.assertEqual(cases['C4410']['expected']['phase'], 0)
        self.assertEqual(cases['C4410']['stage0_exit'], 2)
        source = cases['C4412']['source'].encode()
        self.assertEqual(source[cases['C4412']['expected']['at']:][:4], b'copy')


if __name__ == '__main__':
    unittest.main()
