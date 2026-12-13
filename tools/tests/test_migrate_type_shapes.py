"""D065 shape migration: rewrite text, offset map and literal scan."""
import re
import unittest

from tools.migrate_type_shapes import Decl, OffsetMap, edits_for, is_format, rewrite, scan

TOKEN = re.compile(r'[A-Za-z_][A-Za-z0-9_]*|\d+|\S')


def decls_of(source):
    decls, _, unclosed = scan(source)
    assert not unclosed
    return decls


class RewriteTests(unittest.TestCase):
    def check(self, old, new):
        decls = decls_of(old)
        got, offsets = rewrite(old, decls)
        self.assertEqual(got, new)
        # Every token other than the replaced keyword keeps its text at the mapped offset.
        data, out = old.encode(), got.encode()
        for m in TOKEN.finditer(old):
            if m.group() in ('struct', 'union'):
                continue
            start = len(old[:m.start()].encode()); text = m.group().encode()
            at = offsets(start)
            self.assertEqual(out[at:at + len(text)], text, (m.group(), start, at))
            self.assertEqual(offsets(start + len(text), inclusive=False), at + len(text))
        self.assertEqual(scan(got)[0], [])

    def test_struct_and_union_forms(self):
        self.check('struct XY { x: i32, y: i32 }\nfn main() {}',
                   'type XY = { x: i32, y: i32 };\nfn main() {}')
        self.check('struct XY{x:i32} fn f(){}', 'type XY = {x:i32}; fn f(){}')
        self.check('pub struct Cell<T> { value: T };', 'pub type Cell<T> = { value: T };')
        self.check('union W { n: u32, b: [u8; 4] }', 'type W = union { n: u32, b: [u8; 4] };')
        self.check('union P<T,E>{ok:T,err:E} union Q { a: u8 } ;',
                   'type P<T,E> = union {ok:T,err:E}; type Q = union { a: u8 } ;')
        self.check('struct Outer { tag: usize, ..XY }', 'type Outer = { tag: usize, ..XY };')

    def test_names_comments_and_new_forms_are_left_alone(self):
        source = 'type A = { a: u8 }; fn struct_count() -> u8 { let union_x = 1; return 0; }'
        self.assertEqual(decls_of(source), [])
        self.assertEqual(decls_of('fn f() { s.struct { } }'), [])

    def test_offsets_of_the_keyword_and_inserted_text(self):
        data = b'struct A { x: u8 } fn'
        edits = edits_for(data, decls_of(data.decode()))
        offsets = OffsetMap(edits)
        self.assertEqual(offsets(0), 0)               # keyword start
        self.assertEqual(offsets(6, inclusive=False), 4)  # keyword end
        self.assertEqual(offsets(7), 5)               # name moves back with the keyword
        self.assertEqual(offsets(8, inclusive=False), 6)  # name end, before ` =`
        self.assertEqual(offsets(9), 9)               # `{`: " =" restores the length
        self.assertEqual(offsets(18, inclusive=False), 18)  # just after `}`
        self.assertEqual(offsets(19), 20)             # `fn` moves past the new `;`

    def test_format_strings_use_doubled_braces(self):
        fragment = 'struct Cell<T>{{value:T}} fn f(x:{name})->Cell<T>{{return Cell::<T>{{value:x}};}}'
        decls, brace, _ = scan(fragment, doubled=True)
        self.assertEqual(brace, b'}}')
        self.assertEqual([d.key() for d in decls], [Decl(False, 0, 14, 23, False).key()])
        got, _ = rewrite(fragment, decls, brace)
        self.assertTrue(got.startswith('type Cell<T> = {{value:T}}; fn f(x:{name})'), got)

    def test_format_placeholders_in_names_and_unrecognised_doubled_braces(self):
        fragment = 'struct S{i} {{ left:S{previous}'
        decls, _, unclosed = scan(fragment, doubled=True)
        self.assertEqual((decls, unclosed), ([], [0]))
        fragment = 'struct S{i} {{ left:S{previous} }} fn f(x:S{levels}) {{}}'
        decls, brace, _ = scan(fragment, doubled=True)
        got, _ = rewrite(fragment, decls, brace)
        self.assertEqual(got, 'type S{i} = {{ left:S{previous} }}; fn f(x:S{levels}) {{}}')
        # A placeholder just before the closing `}}` stays inside the body.
        fragment = 'struct L{i}{{a:L{prior},b:L{prior}}}'
        decls, brace, _ = scan(fragment, doubled=True)
        self.assertEqual(rewrite(fragment, decls, brace)[0], 'type L{i} = {{a:L{prior},b:L{prior}}};')
        # Doubled braces outside a recognised format string are never rewritten.
        self.assertEqual(scan('struct A {{ x: u8 }}')[0:3:2], ([], [0]))

    def test_rust_format_macros_with_a_destination_argument(self):
        for prefix, expected in [
            ('write!(source, ', True),
            ('writeln!(\n            out,\n            ', True),
            ('format!(', True),
            ('let text = ', False),
            ('write(source, ', False),
        ]:
            text = prefix + '"struct N{i}{{a:N{child}}}"'
            a = len(prefix) + 1
            self.assertEqual(is_format(text, a, len(text) - 1, rust=True), expected, prefix)

    def test_heads_closed_outside_the_literal_are_reported(self):
        _, _, unclosed = scan('struct A { x: u8,')
        self.assertEqual(unclosed, [0])


if __name__ == '__main__':
    unittest.main()
