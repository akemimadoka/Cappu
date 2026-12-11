"""Tool-independent controls for the cleanup IR verifier."""
import copy
import struct
import unittest
from compiler import verify_cleanup_ir as v


def prior_observation(case):
    return dict(functions=copy.deepcopy(case['functions']),
                flags={k: sorted(x) for k, x in case['flags'].items()},
                destructors=[[] for _ in case['destructors']])


def empty_value(**top):
    value = dict(phase=0, code=0, at=0, count=0)
    value.update({f'r{i}': dict.fromkeys(v.ROW, 0) for i in range(v.CAP)})
    value.update(top)
    return value


class CleanupIrTests(unittest.TestCase):
    def test_fixture_scope(self):
        cases, rejected = v.fixtures()
        self.assertEqual(len(cases), 38)
        self.assertEqual(len(rejected), 3)
        self.assertTrue(all(c['expected']['status'] == 'rejected' for c in rejected))

    def test_destructor_entries_take_function_ids(self):
        cases, _ = v.fixtures()
        c912 = next(c for c in cases if c['id'] == 'C912')
        names = v.function_names(c912['source'])
        self.assertEqual(names[:3], ['observe', 'drop', 'note'])
        self.assertEqual(names.count('drop'), 2)
        c910 = next(c for c in cases if c['id'] == 'C910')
        raw = v.encode(c910['source'])
        grants = [struct.unpack_from('<IB', raw, 1 + i * 5) for i in range(raw[0])]
        names = v.function_names(c910['source'])
        self.assertEqual(grants, [(i, v.OPS[n]) for i, n in enumerate(names) if n in v.OPS])
        self.assertEqual(raw[321:], c910['source'].encode())

    def test_priors_pass_and_every_mutation_is_rejected(self):
        cases, _ = v.fixtures()
        total = 0
        for case in cases:
            observed = prior_observation(case)
            v.compare(case, observed)
            applied = v.controls(case, observed)
            self.assertIn('delete', applied)
            if case['flags']:
                self.assertIn('unguard', applied)
                self.assertIn('unflag', applied)
            total += len(applied)
        self.assertGreaterEqual(total, 40)

    def test_destructor_items_are_rejected(self):
        cases, _ = v.fixtures()
        case = cases[0]
        observed = prior_observation(case)
        observed['destructors'][0] = [[2, [['self', None, 'drop']]]]
        with self.assertRaises(ValueError):
            v.compare(case, observed)

    def test_decode_rejects_padding_and_failed_rows(self):
        bad = empty_value(count=1)
        bad['r0'] = dict(a=5, b=0, c=0, d=0, e=0, f=0, g=0, h=0, i=0, j=0)
        bad['r1'] = dict(a=4, b=1, c=0, d=0, e=0, f=0, g=0, h=0, i=0, j=0)
        with self.assertRaises(ValueError):
            v.decode('', bad)
        failed = empty_value(phase=11, code=10, at=5, count=1)
        with self.assertRaises(ValueError):
            v.decode('', failed)
        self.assertEqual(v.decode('', empty_value(phase=11, code=10, at=5)), dict(error=[11, 10, 5]))

    def test_items_on_other_boundaries_are_rejected(self):
        value = empty_value(count=2)
        value['r0'] = dict(a=5, b=0, c=0, d=0, e=0, f=0, g=0, h=0, i=0, j=0)
        value['r1'] = dict(a=6, b=11, c=0, d=1, e=0, f=0, g=0, h=0, i=0, j=0)
        with self.assertRaises(ValueError):
            v.decode('', value)


if __name__ == '__main__':
    unittest.main()
