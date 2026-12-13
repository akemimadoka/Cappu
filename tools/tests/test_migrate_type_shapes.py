"""D065 shape migration: rewrite text, offset map, literal decoding and scan."""
import re
import unittest

from tools.migrate_type_shapes import (
    OffsetMap, Undecodable, decode_host, edits_for, is_format, rewrite, rewrite_literal, scan,
)

TOKEN = re.compile(r'[A-Za-z_][A-Za-z0-9_]*|\d+|\S')


def decls_of(source):
    decls, unclosed = scan(source)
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

    def test_heads_in_cappu_comments_and_literals_are_not_declarations(self):
        source = ('// struct C { x: u8 }\n/* struct D { /* nested */ y: u8 } */\n'
                  'fn main(){let s=b"\\n struct Fake { x: u8 }"; let c=b\'{\';}\n'
                  'struct Real { s: u8 }')
        decls = decls_of(source)
        self.assertEqual([source.encode()[d.keyword:d.head_end] for d in decls], [b'struct Real'])
        got, _ = rewrite(source, decls)
        self.assertEqual(got, source.replace('struct Real { s: u8 }', 'type Real = { s: u8 };'))

    def test_heads_closed_outside_the_literal_are_reported(self):
        self.assertEqual(scan('struct A { x: u8,'), ([], [0]))


def parse(source):
    """Stand-in for Stage 0: the masked scan, None if a head is never closed."""
    decls, unclosed = scan(source)
    return None if unclosed else decls


class LiteralTests(unittest.TestCase):
    def literal(self, raw, prefix='"', rust=True, fmt=False):
        return rewrite_literal(parse, raw, prefix, rust, fmt)

    def test_only_parser_confirmed_declarations_are_rewritten(self):
        # Review counterexample: a Python raw literal whose byte string holds a fake head.
        raw = 'fn main(){let s=b"\\n struct Fake { x: u8 }";} struct Real { x: u8 }'
        got, count = self.literal(raw, "r'''", rust=False)
        self.assertEqual(count, 1)
        self.assertEqual(got, raw.replace('struct Real { x: u8 }', 'type Real = { x: u8 };'))
        # Every byte outside the declaration, the fake head included, is unchanged.
        self.assertEqual(got[:raw.index('struct Real')], raw[:raw.index('struct Real')])

    def test_host_escapes_are_decoded_and_kept(self):
        got, count = self.literal('struct A {\\n    x: u8,\\n}\\nfn main() {}')
        self.assertEqual((got, count), ('type A = {\\n    x: u8,\\n};\\nfn main() {}', 1))
        self.assertEqual(decode_host('a\\u{41}\\\n   b', '"', rust=True), ('aAb', [0, 1, 12, 13]))
        got, _ = self.literal('struct A{x:u8}\\tfn f(){}', '"', rust=False)
        self.assertEqual(got, 'type A = {x:u8};\\tfn f(){}')
        with self.assertRaises(Undecodable):
            self.literal('struct A{x:u8} \\101', '"', rust=False)  # octal escapes are not modelled
        with self.assertRaises(Undecodable):
            self.literal('\\x73truct A{x:u8}')  # keyword written through an escape

    def test_format_strings_use_doubled_braces_and_placeholders(self):
        got, _ = self.literal('struct L{i}{{a:L{prior},b:L{prior}}}', fmt=True)
        self.assertEqual(got, 'type L{i} = {{a:L{prior},b:L{prior}}};')
        got, _ = self.literal('{NOTE}\n struct Pair{{a:Note}}\n fn main(){{}}', fmt=True)
        self.assertEqual(got, '{NOTE}\n type Pair = {{a:Note}};\n fn main(){{}}')
        got, _ = self.literal('struct Cell<T> {{ value: {ty} }} fn f(){{}}', 'f"', rust=False, fmt=True)
        self.assertEqual(got, 'type Cell<T> = {{ value: {ty} }}; fn f(){{}}')

    def test_literals_the_parser_rejects_are_left_alone(self):
        with self.assertRaises(Undecodable):
            self.literal('struct A { x: u8,')

    def test_rust_format_macros_with_a_destination_argument(self):
        for prefix, expected in [
            ('write!(source, ', True),
            ('writeln!(\n            out,\n            ', True),
            ('format!(', True),
            ('format!(r#', True),
            ('let text = ', False),
            ('write(source, ', False),
        ]:
            text = prefix + '"struct N{i}{{a:N{child}}}"'
            a = len(prefix) + 1
            self.assertEqual(is_format(text, a, len(text) - 1, rust=True), expected, prefix)


if __name__ == '__main__':
    unittest.main()
