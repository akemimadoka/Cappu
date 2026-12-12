"""Tool-independent controls for the resource C11 verifier."""
import json
import re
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

    def test_generated_stdio_keeps_lf_on_windows(self):
        # Exact output comparison relies on the shared runtime switching both
        # streams to binary mode before main writes anything.
        templates = v.ROOT / 'compiler/templates/c11'
        headers = (templates / 'headers.c.inc').read_text(encoding='ascii')
        runtime = (templates / 'runtime.c.inc').read_text(encoding='ascii')
        tokens = json.loads((templates / 'tokens.json').read_text(encoding='ascii'))
        self.assertIn('#ifdef _WIN32\n#include <fcntl.h>\n#include <io.h>\n#endif', headers)
        for stream in ('out', 'err'):
            self.assertIn(f'if ({stream} >= 0) (void)_setmode({stream}, _O_BINARY);', runtime)
        configure = runtime.index('static int cap_configure(')
        self.assertTrue(runtime[configure:].split('\n', 2)[1].strip() == 'cap_binary_stdio();')
        self.assertTrue(tokens['main_begin'].startswith('int main(int argc,char **argv){if(cap_configure(argc,argv))'))
        self.assertFalse(hasattr(v, 'same_text'))

    def test_tagged_probes_have_priors_and_the_mutation_target(self):
        for source, prior in v.TAGGED_PROBES.values():
            names = cleanup.function_names(source)
            self.assertEqual(names[0], 'observe')
            self.assertIn('main', names)
            self.assertTrue(all(type(e) is int for e in prior))
        self.assertIn(v.TAG_MUTATION[0], v.TAGGED_PROBES)
        self.assertNotEqual(v.TAG_MUTATION[3], v.TAGGED_PROBES[v.TAG_MUTATION[0]][1])
        self.assertIn('union', v.UNION_SCOPE[1])

    def test_refined_probes_pair_a_compound_condition_with_a_nested_if(self):
        # The compound source keeps the no-normal match in a condition operand;
        # the equivalent source runs it as a statement, which Stage 0 accepts.
        for name, (source, equivalent, prior) in v.REFINED_PROBES.items():
            self.assertNotIn(name, v.VALUE_PROBES)
            self.assertEqual(cleanup.function_names(source), cleanup.function_names(equivalent))
            self.assertRegex(source, r'(\|\||&&)\(?' + re.escape(v.NO_NORMAL) + r'\)?[{)]')
            self.assertIn(v.NO_NORMAL + ';', equivalent)
            self.assertNotIn('||', equivalent.split('fn g(')[1])
            self.assertNotIn('&&', equivalent.split('fn g(')[1])
            self.assertIn('payload.a.tag', source)
            self.assertTrue(prior and all(type(e) is int for e in prior))
        name, source, at = v.REFINED_WRONG
        self.assertEqual(source.count(at), 1)
        self.assertIn('v.tag==1||' + v.NO_NORMAL, source)

    def test_inflight_priors_route_static_cases_and_a_vm_emitter(self):
        cases = v.inflight.fixtures()
        static = {c['id'] for c in cases if c['expected']['status'] in ('rejected', 'unsupported')}
        self.assertEqual(set(v.INFLIGHT_STATIC), static)
        for case in cases:
            if case['id'] in v.INFLIGHT_STATIC:
                stage, code, at = v.INFLIGHT_STATIC[case['id']]
                self.assertEqual(stage, 4)
                self.assertLess(at, len(case['source'].encode()))
        # C4708's rejection stays at the prior's own return.
        self.assertEqual(v.INFLIGHT_STATIC['C4708'][2], next(c for c in cases if c['id'] == 'C4708')['expected']['byte_offset'])
        self.assertTrue(set(v.INFLIGHT_VM) and set(v.INFLIGHT_VM) <= {c['id'] for c in cases} - static)

    def test_driver_outcome_requires_a_returned_envelope(self):
        self.assertEqual(v.driver_outcome('{"status":"returned","value":{"stage":0}}'), {'stage': 0})
        with self.assertRaises(Exception):
            v.driver_outcome('{"status":"trapped"}')


if __name__ == '__main__':
    unittest.main()
