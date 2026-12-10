"""Tool-independent controls for the resource C11 verifier."""
import unittest
from compiler import verify_cleanup_ir as cleanup
from compiler import verify_resource_c11 as v


class ResourceC11Tests(unittest.TestCase):
    def test_scope_partitions_the_cleanup_cases(self):
        cases, _ = cleanup.fixtures()
        flagged = {c['id'] for c in cases if c['flags']}
        ids = {c['id'] for c in cases}
        self.assertEqual(set(v.SUPPORTED), ids - set(v.LEDGER))
        self.assertTrue(flagged & set(v.SUPPORTED) & set(v.VM_CASES))
        self.assertTrue(set(v.VM_CASES) <= set(v.SUPPORTED))

    def test_expectations_cover_every_supported_case(self):
        expected = v.expectations()
        self.assertEqual(set(expected), set(v.SUPPORTED))
        self.assertEqual(expected['C912']['status'], 'trapped')
        self.assertEqual(expected['C916'], dict(status='returned', value=None, **v.EMPTY_LEDGER))
        self.assertTrue(all(e['status'] in ('returned', 'trapped') for e in expected.values()))

    def test_trap_probes_bind_observe(self):
        for body in v.TRAP_PROBES.values():
            names = cleanup.function_names(v.PRELUDE + body)
            self.assertEqual(names[0], 'observe')
            self.assertIn('main', names)

    def test_driver_outcome_requires_a_returned_envelope(self):
        self.assertEqual(v.driver_outcome('{"status":"returned","value":{"stage":0}}'), {'stage': 0})
        with self.assertRaises(Exception):
            v.driver_outcome('{"status":"trapped"}')


if __name__ == '__main__':
    unittest.main()
