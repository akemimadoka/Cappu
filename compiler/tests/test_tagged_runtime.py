"""Independent runtime observations preserve provenance and distinct ID arenas."""
import json
import unittest

from compiler import verify_tagged_runtime as runtime


class TaggedRuntimeTests(unittest.TestCase):
    def test_interleaved_declarations_preserve_source_ids(self):
        cases, _ = runtime.fixtures()
        self.assertEqual([e['syntax'] for e in cases[3]['expected']['data']['expressions']], [0, 22])
        self.assertEqual([e['syntax'] for e in cases[4]['expected']['data']['expressions']], [21, 43])
        self.assertEqual(cases[5]['expected']['data']['links'], [])
        self.assertEqual(cases[5]['expected']['data']['syntax_expressions'], 21)

    def test_block_and_store_operands_have_distinct_id_namespaces(self):
        data = runtime.fixtures()[0][10]['expected']['data']
        self.assertEqual(data['statements'][3]['kind'], 3)
        self.assertEqual(data['statements'][3]['item'], {'Some': 0})
        self.assertEqual(data['statements'][1]['then_block'], {'Some': 4})
        self.assertEqual(data['blocks'][1], dict(start=1, count=4))
        self.assertEqual(data['links'], [2, 0, 1, 3, 4])
        source = runtime.fixtures()[0][10]['source'].encode()
        self.assertEqual(data['statements'][3]['byte_offset'], source.index(b'}return p.x;'))

    def test_runtime_active_name_and_bad_constructor_are_retained(self):
        cases, _ = runtime.fixtures()
        self.assertEqual(cases[14]['seed_exit'], 0)
        self.assertEqual([e['node']['kind'] for e in cases[14]['expected']['data']['expressions']], [2, 2, 1, 4])
        bad = cases[19]
        self.assertEqual(bad['seed_exit'], 1)
        self.assertEqual([e['node']['kind'] for e in bad['expected']['data']['expressions']], [1, 1, 5, 5])
        self.assertEqual((runtime.guard_expected(bad)['phase'], runtime.guard_expected(bad)['code']), (8, 12))

    def test_tokens_origins_and_unused_rows_are_strict(self):
        case = runtime.fixtures()[0][7]; raw = runtime.expected(case)
        d = raw['data']['Some']
        self.assertEqual(d['e2']['node']['origin']['start'], case['source'].encode().index(b'(1+2)'))
        for field, value in (('syntax_expressions', False), ('syntax_expressions', 0.0)):
            bad = runtime.expected(case); bad['data']['Some'][field] = value
            with self.assertRaises(ValueError): runtime.check(case, json.dumps(runtime.protocol.returned(bad)))
        bad = runtime.expected(case); bad['data']['Some']['e15']['syntax'] = 0.0
        with self.assertRaises(ValueError): runtime.check(case, json.dumps(runtime.protocol.returned(bad)))

    def test_wide_ghost_call_links_and_declaration_failures(self):
        cases, probes = runtime.fixtures(); d = probes[0]['expected']['data']
        self.assertEqual(d['syntax_expressions'], 770)
        self.assertEqual(d['expressions'][0]['syntax'], 769)
        self.assertEqual(d['links'], [0])
        self.assertEqual(d['expressions'][0]['node']['origin']['start'], probes[0]['source'].encode().index(b'return 7')+7)
        self.assertEqual([runtime.guard_expected(c)['phase'] for c in cases[17:19]], [2, 2])


if __name__ == '__main__':
    unittest.main()
