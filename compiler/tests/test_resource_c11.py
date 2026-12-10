"""Tool-independent controls for the resource C11 verifier."""
import unittest
from compiler import verify_cleanup_ir as cleanup
from compiler import verify_resource_c11 as v


class ResourceC11Tests(unittest.TestCase):
    def test_scope_partitions_the_cleanup_cases(self):
        cases, _ = cleanup.fixtures()
        flagged = {c['id'] for c in cases if c['flags']}
        ids = {c['id'] for c in cases}
        self.assertEqual(set(v.SUPPORTED) | set(v.PENDING), ids)
        self.assertFalse(set(v.SUPPORTED) & set(v.PENDING))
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

    def test_ledger_probes_bind_every_extern(self):
        for body in (*v.LEDGER_PROBES.values(), v.LEDGER_HELD[1]):
            names = cleanup.function_names(v.LEDGER_PRELUDE + body)
            externs = [n for n in names if n != 'main' and n in v.LEDGER_BINDINGS]
            self.assertTrue({'issue', 'spend', 'release'} <= set(externs))
            self.assertIn('main', names)
        self.assertIn('C910', v.SUPPORTED)

    def test_ledger_output_ignores_text_mode_line_endings(self):
        self.assertTrue(v.same_text('{"a":1}\r\n', '{"a":1}\n'))
        self.assertFalse(v.same_text('{"consumed":[1,0]}\n', '{"consumed":[1, 0]}\n'))

    def test_tagged_probes_have_priors_and_the_mutation_target(self):
        for source, prior in v.TAGGED_PROBES.values():
            names = cleanup.function_names(source)
            self.assertEqual(names[0], 'observe')
            self.assertIn('main', names)
            self.assertTrue(all(type(e) is int for e in prior))
        self.assertIn(v.TAG_MUTATION[0], v.TAGGED_PROBES)
        self.assertNotEqual(v.TAG_MUTATION[3], v.TAGGED_PROBES[v.TAG_MUTATION[0]][1])
        self.assertIn('union', v.UNION_SCOPE[1])

    def test_driver_outcome_requires_a_returned_envelope(self):
        self.assertEqual(v.driver_outcome('{"status":"returned","value":{"stage":0}}'), {'stage': 0})
        with self.assertRaises(Exception):
            v.driver_outcome('{"status":"trapped"}')


if __name__ == '__main__':
    unittest.main()
