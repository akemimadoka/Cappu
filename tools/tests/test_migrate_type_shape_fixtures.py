"""D065 fixture migration: path patterns, position mapping, audit and side tables."""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools import migrate_type_shape_fixtures as fixtures
from tools import migrate_type_shapes as shapes


def lexical_locate(_cappu, source):
    decls, unclosed = shapes.scan(source)
    return None if unclosed else decls


def report():
    return {'migrated': 0, 'sensitive': {}, 'unparsed': []}


def migrate(case, patterns, **flags):
    entry = report()
    with mock.patch.object(shapes, 'locate', lexical_locate):
        omap = fixtures.migrate_case('cappu', case, [fixtures.parse_pattern(p) for p in patterns], entry, 'T', **flags)
    return omap, entry


class PatternTests(unittest.TestCase):
    def leaves(self, node, pattern):
        got = []
        fixtures.visit(node, fixtures.parse_pattern(pattern)[0], lambda c, k: got.append(c[k]) or 1)
        return got

    def test_keys_indices_and_filters(self):
        case = {'queries': [{'kind': 16, 'index': 1}, {'kind': 15, 'index': 2}, {'kind': 9, 'index': 3}],
                'expected': {'rows': [[1, 2, [3, 4]], [5, 6, []]],
                             'queries': [{'c': 10}, {'c': 20}, {'c': 30}],
                             'bindings': [{'kind': 'local', 'index': 7}, {'kind': 'parameter', 'index': 0}]}}
        self.assertEqual(self.leaves(case, 'expected.rows.[].[1]'), [2, 6])
        self.assertEqual(self.leaves(case, 'expected.rows.[].[2].[]'), [3, 4])
        self.assertEqual(self.leaves(case, 'queries.[kind=9|16].index'), [1, 3])
        self.assertEqual(self.leaves(case, 'expected.queries.[@queries/kind=16].c'), [10])
        self.assertEqual(self.leaves(case, 'expected.bindings.[kind=local].index'), [7])
        self.assertEqual(self.leaves(case, 'expected.missing.[].x'), [])

    def test_parallel_lists_must_match(self):
        case = {'queries': [{'kind': 16}], 'expected': {'queries': []}}
        with self.assertRaises(ValueError):
            self.leaves(case, 'expected.queries.[@queries/kind=16].c')

    def test_suffixes(self):
        self.assertEqual(fixtures.parse_pattern('a.b:end')[1], 'end')
        self.assertEqual(fixtures.parse_pattern('source_sha256@sha256')[1], 'sha256')
        self.assertEqual(fixtures.parse_pattern('a.[2]')[0], [('key', 'a'), ('index', 2)])


class MigrateCaseTests(unittest.TestCase):
    def test_listed_positions_are_mapped_and_others_audited(self):
        source = 'struct P{x:i32}fn main(){let p=P{x:1};}'
        case = {'source': source, 'source_sha256': hashlib.sha256(source.encode()).hexdigest(),
                'expected': {'at': source.index('let'), 'name': {'start': 9, 'end': 10},
                             'type_id': source.index('let'), 'zero': 0}}
        omap, entry = migrate(case, ['source_sha256@sha256', 'expected.at',
                                     'expected.name.start', 'expected.name.end:end'])
        new = case['source']
        self.assertEqual(new, 'type P = {x:i32};fn main(){let p=P{x:1};}')
        self.assertEqual(case['source_sha256'], hashlib.sha256(new.encode()).hexdigest())
        self.assertEqual(case['expected']['at'], new.index('let'))
        self.assertEqual(new[case['expected']['name']['start']:case['expected']['name']['end']], 'x')
        self.assertEqual(case['expected']['zero'], 0)
        # An unlisted integer that the map would move stays frozen and is reported.
        self.assertEqual(case['expected']['type_id'], source.index('let'))
        self.assertEqual(entry['sensitive'], {'expected.type_id': 1})
        self.assertIsNotNone(omap)

    def test_cleanup_places_under_any_key(self):
        source = 'struct P{a:i32}fn main(){f().a;}'
        at = source.index('f()')
        case = {'source': source, 'functions': {'main': [[1, [[f'${at}.a', 'x', 'drop'], ['p', None, 'drop']]]]},
                'flags': {'main': [f'#{at}']}}
        migrate(case, ['functions.*.[].[1].[].[0]@place', 'functions.*.[].[1].[].[1]@place', 'flags.*.[]@place'])
        new_at = case['source'].index('f()')
        self.assertEqual(case['functions']['main'][0][1], [[f'${new_at}.a', 'x', 'drop'], ['p', None, 'drop']])
        self.assertEqual(case['flags'], {'main': [f'#{new_at}']})

    def test_open_heads_rewrite_only_the_head(self):
        case = {'source': 'union U{x:i32', 'expected': {'at': 13}}
        migrate(case, ['expected.at'], open_head=True)
        self.assertEqual(case, {'source': 'type U = union {x:i32', 'expected': {'at': 21}})
        # A listed case whose head does close is a listing error.
        with mock.patch.object(shapes, 'locate', lambda _c, _s: None), self.assertRaises(ValueError):
            fixtures.migrate_case('cappu', {'source': 'union U{x:i32}'}, [], report(), 'T', open_head=True)

    def test_union_name_and_exclusive_end(self):
        source = 'union U{a:i32}fn f(){}'
        case = {'source': source, 'expected': {'name': 6, 'close': source.index('}') + 1}}
        migrate(case, ['expected.name', 'expected.close:end'])
        new = case['source']
        self.assertEqual(new, 'type U = union {a:i32};fn f(){}')
        self.assertEqual(new[case['expected']['name']], 'U')
        self.assertEqual(new[:case['expected']['close']], 'type U = union {a:i32}')

    def test_non_integer_position_is_rejected(self):
        case = {'source': 'struct P{x:i32}', 'expected': {'at': 'x'}}
        with self.assertRaises(ValueError):
            migrate(case, ['expected.at'])

    def test_sources_without_old_declarations_are_left_alone(self):
        case = {'source': 'type P = {x:i32};', 'expected': {'at': 3}}
        omap, _ = migrate(case, ['expected.at'])
        self.assertIsNone(omap)
        self.assertEqual(case, {'source': 'type P = {x:i32};', 'expected': {'at': 3}})


class SideTableTests(unittest.TestCase):
    def test_entries_use_the_owner_case_map(self):
        source = 'struct P{x:i32}fn main(){bad}'
        case = {'source': source}
        omap, _ = migrate(case, [])
        row = {'phase': 1, 'byte_offset': source.index('bad')}
        fixtures.map_entry(row, [fixtures.parse_pattern('byte_offset')], omap, 'T')
        self.assertEqual(row, {'phase': 1, 'byte_offset': case['source'].index('bad')})

    def run_cli(self, root, *only):
        argv = ['--cappu', 'cappu', '--write']
        for rel in only:
            argv += ['--only', rel]
        with mock.patch.object(shapes, 'locate', lexical_locate), mock.patch.object(fixtures, 'FIXTURES', root), \
                mock.patch('builtins.print'):
            return fixtures.main(argv)

    def write_fixtures(self, root):
        source = 'struct P{x:i32}fn main(){bad}'
        (root / 'aggregate-layout').mkdir()
        files = {
            'aggregate-layout/cases.json': {'cases': [{'id': 'C1', 'source': source, 'expected': {'byte_offset': 0}}]},
            'aggregate-layout/ir.json': {'rejections': {'C1': {'byte_offset': source.index('bad')}}, 'cases': []},
        }
        for rel, data in files.items():
            (root / rel).write_bytes((json.dumps(data, indent=2) + '\n').encode('utf-8'))
        return source

    def test_cli_migrates_side_tables_and_reruns_as_no_op(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            self.write_fixtures(root)
            # The holder is listed first; owners still run before it.
            self.run_cli(root, 'aggregate-layout/ir.json', 'aggregate-layout/cases.json')
            new = json.loads((root / 'aggregate-layout/cases.json').read_text(encoding='utf-8'))['cases'][0]['source']
            self.assertEqual(new, 'type P = {x:i32};fn main(){bad}')
            ir = json.loads((root / 'aggregate-layout/ir.json').read_text(encoding='utf-8'))
            self.assertEqual(ir['rejections']['C1']['byte_offset'], new.index('bad'))
            before = {p: p.read_bytes() for p in root.rglob('*.json')}
            # Rerun with an owner that has nothing left to rewrite: no error, no change.
            self.assertEqual(self.run_cli(root, 'aggregate-layout/cases.json', 'aggregate-layout/ir.json'), 0)
            self.assertEqual({p: p.read_bytes() for p in root.rglob('*.json')}, before)

    def test_cli_reports_a_missing_owner(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            self.write_fixtures(root)
            with self.assertRaisesRegex(ValueError, 'needs aggregate-layout/cases.json'):
                self.run_cli(root, 'aggregate-layout/ir.json')

    def test_side_tables_name_known_owners(self):
        for rel, tables in fixtures.SIDE_TABLES.items():
            self.assertIn(rel, fixtures.SPECS)
            for owner, _ in tables.values():
                self.assertIn(owner, fixtures.SPECS)


class DerivedTests(unittest.TestCase):
    def test_changes_compose_like_the_verifier(self):
        base = {'data': {'types': [{'kind': 0}, {'kind': 1}]}, 'error': None}
        changes = [{'path': ['data', 'types', 1, 'kind'], 'value': 3}, {'path': [], 'value': {'x': 1}}]
        self.assertEqual(fixtures.apply_changes(base, changes[:1])['data']['types'][1], {'kind': 3})
        self.assertEqual(fixtures.apply_changes(base, changes), {'x': 1})
        self.assertEqual(base['data']['types'][1], {'kind': 1})

    def test_leaf_changes(self):
        base = {'a': [{'name': {'start': 1, 'end': 2}, 't': 5}], 'b': [1]}
        goal = {'a': [{'name': {'start': 7, 'end': 8}, 't': 5}], 'b': [1, 2]}
        self.assertEqual(fixtures.leaf_changes(base, goal), [
            {'path': ['a', 0, 'name', 'start'], 'value': 7}, {'path': ['a', 0, 'name', 'end'], 'value': 8},
            {'path': ['b'], 'value': [1, 2]}])
        self.assertEqual(fixtures.apply_changes(base, fixtures.leaf_changes(base, goal)), goal)

    def test_rebuild_maps_the_composed_expectation_with_the_variant_map(self):
        # Reference `struct P{x:i32}` and variant `union  P{x:i32}` share old
        # offsets; after migration the variant's later positions move further.
        variant = 'union  P{x:i32}fn f(){}'
        case = {'source': variant, 'changes': [{'path': ['data', 'kind'], 'value': 3}]}
        omap, _ = migrate(case, [])
        x = variant.index('x')
        before = {'data': {'kind': 0, 'name': {'start': x, 'end': x + 1}}}
        reference = 'type P = {x:i32};fn f(){}'.index('x')
        after = {'data': {'kind': 0, 'name': {'start': reference, 'end': reference + 1}}}
        patterns = [fixtures.parse_pattern(p) for p in ('expected.data.name.start', 'expected.data.name.end:end')]
        changes = fixtures.rebuild_changes(case, before, after, omap, patterns, 'T')
        new_x = case['source'].index('x')
        self.assertEqual(changes, [{'path': ['data', 'kind'], 'value': 3},
                                   {'path': ['data', 'name', 'start'], 'value': new_x},
                                   {'path': ['data', 'name', 'end'], 'value': new_x + 1}])


class StyleTests(unittest.TestCase):
    def test_hand_formatted_files_keep_their_layout_for_string_changes(self):
        text = '{"cases": [\n  {"source": "struct P{}",\n      "n": 1}]}\n'
        old = json.loads(text)
        new = {'cases': [{'source': 'type P = {};', 'n': 1}]}
        self.assertEqual(fixtures.replace_strings(text, old, new),
                         '{"cases": [\n  {"source": "type P = {};",\n      "n": 1}]}\n')
        self.assertIsNone(fixtures.replace_strings(text, old, {'cases': [{'source': 'struct P{}', 'n': 2}]}))

    def test_only_reproducible_formatting_is_written(self):
        data = {'a': [1, 'é']}
        for indent in (1, 2):
            for ascii_only in (True, False):
                text = json.dumps(data, indent=indent, ensure_ascii=ascii_only) + '\n'
                self.assertEqual(fixtures.dump_style(text, data), (indent, ascii_only, '\n'))
        self.assertIsNone(fixtures.dump_style('{"a": [1, "é"]}', data))


if __name__ == '__main__':
    unittest.main()
