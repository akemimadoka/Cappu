import copy
import unittest

from compiler import verify_match_result_types as v


class MatchResultProtocolTests(unittest.TestCase):
    def test_null_result_is_not_a_normal_void_value(self):
        absent = v.normalize([1, [[1, 8, None, False]], []])
        void = v.normalize([1, [[1, 8, 0, True]], []])
        self.assertIsNone(absent['matches'][0]['result_type'])
        self.assertEqual(void['matches'][0]['result_type'], 0)
        with self.assertRaises(ValueError):
            v.normalize([1, [[1, 8, None, True]], []])

    def test_corrupted_identity_type_and_normal_facts_are_rejected(self):
        case = v.fixtures()[0]
        expected = case['expected']
        raw = [1, [[r['keyword_byte_offset'], r['receiver_type'], r['result_type'], r['normal']]
                   for r in expected['matches']],
               [[r['declaration_byte_offset'], r['type_id']] for r in expected['locals']]]
        self.assertEqual(v.normalize(raw), v.expected_data(case))
        self.assertEqual(len(v.controls(case, raw)), 10)
        for index, value in [(0, True), (1, 8.0), (2, True), (3, 1)]:
            bad = copy.deepcopy(raw); bad[1][0][index] = value
            with self.assertRaises(ValueError):
                v.normalize(bad)

    def test_frozen_cases_distinguish_result_types_and_storage_authority(self):
        rows = {c['id']: c for c in v.fixtures()}
        self.assertIsNone(rows['C3811']['expected']['matches'][0]['result_type'])
        self.assertFalse(rows['C3809']['expected']['matches'][0]['normal'])
        self.assertEqual(rows['C3827']['expected']['matches'][0]['result_type'], 8)
        self.assertEqual(rows['C3838']['expected']['error']['code'], 19)
        for bad, good in (('C3815', 'C3840'), ('C3839', 'C3841')):
            error = rows[bad]['expected']['error']
            source = rows[bad]['source']
            self.assertEqual(error, dict(phase=5, code=19, byte_offset=source.index('Left(_)')))
            self.assertEqual(rows[good]['source'], source.replace('true}', '0}'))
            outer = rows[good]['expected']['matches'][0]
            self.assertTrue(outer['normal'])
            self.assertEqual(outer['result_type'], 3)
        # The trailing wildcard still has an ordinary void result, but it
        # cannot create a runtime successor after complete named coverage.
        inner = rows['C3841']['expected']['matches'][1]
        self.assertEqual(inner['result_type'], 0)
        self.assertFalse(inner['normal'])


if __name__ == '__main__':
    unittest.main()
