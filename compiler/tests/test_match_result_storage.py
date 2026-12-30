import copy
import unittest

from compiler import verify_match_result_storage as v


def encode(expected):
    return [1, [[m['at'], m['type_id'], m['normal'], m['slot_at'], m['scope_at'],
                 [[a['at'], a['tail_at'], None if a['source'] is None else
                   [a['source']['kind'], a['source']['at']], a['reserve']] for a in m['arms']]]
                for m in expected['matches']],
            [[p['at'], p['slot_at'], p['path']] for p in expected['projections']]]


class MatchResultStorageProtocolTests(unittest.TestCase):
    def test_void_and_no_normal_result_remain_distinct_without_slots(self):
        rows = {c['id']: c for c in v.fixtures()}
        absent = v.normalize(encode(rows['C3901']['expected']))['matches'][0]
        void = v.normalize(encode(rows['C3902']['expected']))['matches'][0]
        self.assertEqual((absent['type_id'], absent['normal'], absent['slot_at']), (3, False, None))
        self.assertEqual((void['type_id'], void['normal'], void['slot_at']), (0, True, None))
        self.assertFalse(any(a['reserve'] for a in absent['arms']))
        self.assertTrue(all(a['reserve'] for a in void['arms']))

    def test_dead_tail_must_type_check_before_preparation(self):
        rows = {c['id']: c for c in v.fixtures()}
        for rejected, accepted in [('C3910', 'C3918'), ('C3912', 'C3919')]:
            bad, good = rows[rejected], rows[accepted]
            self.assertEqual(bad['source'].replace(';true}', ';0}'), good['source'])
            at = bad['source'].encode().index(b'Left(_)=>')
            self.assertEqual(bad['expected'], {'error': dict(phase=5, code=19, byte_offset=at)})
            arms = good['expected']['matches'][0]['arms']
            self.assertEqual([a['reserve'] for a in arms], [False, True])
            self.assertEqual(arms[0]['source']['at'], good['source'].encode().index(b';0}') + 1)
            self.assertEqual(arms[0]['tail_at'], arms[0]['source']['at'])

    def test_forged_storage_facts_and_duplicates_are_rejected(self):
        case = v.fixtures()[0]; raw = encode(case['expected'])
        self.assertEqual(v.normalize(raw), v.expected_data(case))
        self.assertEqual(len(v.controls(case, raw)), 13)
        for col, value in [(0, True), (1, 3.0), (2, 1), (3, True), (4, False)]:
            bad = copy.deepcopy(raw); bad[1][0][col] = value
            with self.assertRaises(ValueError):
                v.normalize(bad)

    def test_real_projection_paths_and_coverage_survive_protocol(self):
        rows = {c['id']: c for c in v.fixtures()}
        case = rows['C3907']; raw = encode(case['expected'])
        self.assertEqual(v.normalize(raw), v.expected_data(case))
        bad = copy.deepcopy(raw); bad[2][0][2] = [True]
        with self.assertRaises(ValueError):
            v.normalize(bad)
        bad = copy.deepcopy(raw); bad[2].append(copy.deepcopy(bad[2][0]))
        with self.assertRaises(ValueError):
            v.normalize(bad)
        arms = v.normalize(encode(rows['C3911']['expected']))['matches'][0]['arms']
        self.assertEqual([a['reserve'] for a in arms], [True, False, True])


if __name__ == '__main__':
    unittest.main()
