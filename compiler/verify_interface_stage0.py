"""B6: verify the Stage 0 J1 v1 (.cappui / .cappui.check) reader and writer.

Stage 0 implements the interface format independently of F0 A5.2. It runs on
the same golden suite (C1300-C1349) and must reproduce the same rejection
categories and the same emitted bytes; the f0-interface gate holds F0 to the
same goldens, so both producers agree byte for byte. Stage 0 also reads its
own emitted interfaces back, rejects stale check records and corrupt inputs,
and refuses scope probes whose bodies or signatures leave scalar-v1.
"""
import argparse
import json
from pathlib import Path
import sys
import uuid

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler.verify_interface import FIXTURES, build_bundle, digest, digest_bytes, fixtures, reference_validate_emitted
from compiler.verify_lexer import LexerFailure

EMIT_OK_KEYS = ["cappui", "check", "deps", "exports", "interface_sha256", "mode", "source_sha256", "status"]
CHECK_OK_KEYS = ["canonical_cappui", "deps", "exports", "interface_sha256", "mode", "status"]
ERR_KEYS = ["category", "code", "message", "status"]
CODES = {
    "malformed_format": "E0001",
    "unsupported_feature": "E0002",
    "semantic_mismatch": "E1012",
    "provenance_mismatch": "E1013",
}

# Stage 0 scope probes: signatures and checked bodies outside scalar-v1 must
# not be summarized by empty effects / ownership records. Dependency
# interfaces are not read in scalar-v1, so using an imported item is outside
# the subset rather than an unknown name; an undeclared alias stays an error.
# An empty spec cannot be emitted, since the reader rejects it.
PROBES = (
    ("probe-private-option-param", "fn hidden(x: Option<i32>) -> i32 { return 1; }\npub fn f() -> i32 { return 2; }\n",
     "unsupported_feature", {}),
    ("probe-heap-body", "pub fn f() -> usize { let v = vec_new::<u8>(); return vec_len(&v); }\n",
     "unsupported_feature", {}),
    ("probe-generic-fn", "pub fn id<T>(x: T) -> T { return x; }\n", "unsupported_feature", {}),
    ("probe-private-concept-leak", "linear concept Live {}\npub class Ticket {}\npub type Pair = { t: Ticket +Live };\n",
     "unsupported_feature", {}),
    ("probe-linear-extern",
     "pub linear concept Live {}\npub class Ticket {}\nextern fn release(t: Ticket ~Live);\n"
     "pub fn eat(t: Ticket ~Live) { release(t); }\n",
     "unsupported_feature", {}),
    ("probe-empty-destructor", "pub class G {\n    drop(&mut self) { }\n}\npub fn f(x: i32) -> i32 { return x; }\n",
     "unsupported_feature", {}),
    ("probe-exclusive-slice", "pub fn zero(s: &mut [u8]) {}\n", "unsupported_feature", {}),
    ("probe-private-exclusive-only",
     "fn inc(p: &mut i32) { *p = *p + 1; }\npub fn f() -> i32 { let mut x: i32 = 1; inc(&mut x); return x; }\n",
     "unsupported_feature", {}),
    ("probe-private-reference-only", "fn len(s: &[u8]) -> usize { return 0; }\npub fn f() -> usize { return len(b\"x\"); }\n",
     "unsupported_feature", {}),
    ("probe-pub-read-field", "pub class R { pub read v: i32 }\npub fn f() -> i32 { return 1; }\n",
     "unsupported_feature", {}),
    ("probe-private-class-leak", "class Hidden { priv v: i32 }\npub fn h(x: Hidden) -> i32 { return 1; }\n",
     "unsupported_feature", {}),
    ("probe-shape-option-field", "pub type P = { x: Option<i32> };\npub fn f() -> i32 { return 1; }\n",
     "unsupported_feature", {}),
    ("probe-shape-generic", "pub type Cell<T> = { value: T };\npub fn f() -> i32 { return 1; }\n",
     "unsupported_feature", {}),
    # Without EXPECT_ALIAS the request says nothing about `dep_a` (C1344).
    ("probe-dependency-item-use", "import dep_a::core as a;\npub fn f() -> i32 { return a::g(); }\n",
     "unsupported_feature", {}),
    ("probe-dependency-item-import", "import dep_a::core::{g};\npub fn f() -> i32 { return g(); }\n",
     "unsupported_feature", {}),
    ("probe-undeclared-alias", "pub fn f() -> i32 { return b::g(); }\n", "semantic_mismatch", {}),
    ("probe-empty-spec", "pub fn f() -> i32 { return 1; }\n", "malformed_format", {"spec": ""}),
)

# J1 v2 aggregate-v1 slices: transparent record / union shapes and classes
# without capabilities or destructor, with or without a finite tag table. Each source must emit format 2
# (or v1 when only private types are used) and read back unchanged through
# MODE CHECK.
AGGREGATE_PROBES = (
    ("aggregate-records", 2,
     "pub type P = { x: i32, y: u8 };\ntype Q = { p: P, z: usize };\npub type U = union { a: u32, b: u8 };\n"
     "pub fn f(p: P, q: Q) -> Q { let r = Q { p: p, z: q.z + 1 }; return r; }\npub fn g(x: i32) -> i32 { return x; }\n"),
    ("aggregate-private-shape-stays-v1", 1,
     "type P = { x: i32 };\npub fn f() -> i32 { let p = P { x: 1 }; return p.x; }\n"),
    ("aggregate-empty-shape", 2, "pub type E = {};\npub fn f(e: E) -> i32 { return 1; }\n"),
    ("aggregate-private-class-stays-v1", 1, "class P { x: i32 }\npub fn f() -> i32 { return 1; }\n"),
    ("aggregate-classes", 2,
     "pub class Counter { priv n: u32, pub copy }\npub class Plain { priv v: i32 }\n"
     "type Inner = { x: u8, y: bool };\npub class Pair { pub a: Counter, priv b: Inner, priv p: Plain }\n"
     "pub type Wrap = { c: Counter, z: i32 };\n"
     "pub fn counter(n: u32) -> Counter { return Counter { n: n }; }\n"
     "pub fn count(c: Counter) -> u32 { return c.n; }\n"
     "pub fn pair(c: Counter, p: Plain) -> Pair { return Pair { a: c, b: Inner { x: 1, y: true }, p: p }; }\n"
     "pub fn wrap(w: Wrap) -> i32 { return w.z; }\n"),
    ("aggregate-tagged-classes", 2,
     "type Payload = union { none: u8, some: i32 };\n"
     "pub class Opt {\n    priv tag: u8,\n    priv payload: Payload,\n"
     "    invariant((self.tag == 0 && active(self.payload.none)) || (self.tag == 1 && active(self.payload.some)))\n"
     "    pub match { None: none, Some: some }\n}\n"
     "type Sign = union { neg: i32, pos: u32 };\n"
     "pub class Signed {\n    priv t: i32,\n    priv v: Sign,\n"
     "    invariant((self.t == -1 && active(self.v.neg)) || (self.t == 1 && active(self.v.pos)))\n    pub copy\n}\n"
     "pub fn some(x: i32) -> Opt { return Opt { tag: 1, payload: Payload { some: x } }; }\n"
     "pub fn get(o: Opt) -> i32 { match o { Some(x) => { return x; }, None(_) => { return 0; } }; }\n"
     "pub fn pick(o: Opt) -> i32 { let v = match o { Some(x) => x, None(_) => 0 }; return v; }\n"
     "pub fn neg(x: i32) -> Signed { return Signed { t: -1, v: Sign { neg: x } }; }\n"),
    ("aggregate-shared-references", 2,
     "type Q = { a: u8, b: i32 };\npub type P = { x: i32, y: Q };\n"
     "pub fn px(p: &P) -> &i32 ensures borrows { return <- p.y.b; } { return &p.y.b; }\n"
     "pub fn whole(p: &P) -> &P ensures borrows { return <- p; } { return p; }\n"
     "pub fn sum(p: &P) -> i32 { return p.x + p.y.b; }\n"
     "pub fn first(s: &[u8]) -> &[u8] ensures borrows { return <- s; } { return s; }\n"
     "pub fn hello() -> &[u8] { return b\"hi\"; }\n"),
    ("aggregate-exclusive-references", 2,
     "type Q = { a: u8, b: i32 };\npub type P = { x: i32, y: Q };\npub class C { priv n: u32 }\n"
     "pub fn bump(p: &mut P) { p.x = p.x + 1; }\npub fn set(p: &mut i32, v: i32) { *p = v; }\n"
     "pub fn yb(p: &mut P) -> &mut i32 ensures borrows { return <- p.y.b; } { return &mut p.y.b; }\n"
     "pub fn peek(p: &mut P) -> &Q ensures borrows { return <- p.y; } { return &p.y; }\n"
     "pub fn twice(p: &mut P) { bump(p); set(&mut p.x, 3); }\n"
     "pub fn tick(c: &mut C) { c.n = c.n + 1; }\npub fn read(p: &P) -> i32 { return p.x; }\n"),
    ("aggregate-leaf-borrows", 2,
     "type Q = { a: u8, b: i32 };\npub type P = { x: i32, y: Q };\n"
     "pub type View = { x: &i32, b: &mut i32 };\npub type Both = { v: View, s: &[u8] };\n"
     "pub fn split(p: &mut P) -> View ensures borrows { return.b <- p.y.b; return.x <- p.x; }"
     " { return View { x: &p.x, b: &mut p.y.b }; }\n"
     "pub fn mix(p: &P, q: &mut Q, s: &[u8]) -> Both"
     " ensures borrows { return.v.x <- p.x; return.v.b <- q.b; return.s <- s; }"
     " { return Both { v: View { x: &p.x, b: &mut q.b }, s: s }; }\n"),
    ("aggregate-write-domains", 2,
     "type Q = { a: u8, b: i32 };\npub type P = { x: i32, y: Q };\n"
     "pub linear concept Live {}\npub class Ticket {}\npub type Pair = { t: Ticket +Live, n: i32 };\n"
     "pub fn only(p: &mut P, q: &mut Q) writes(q.b, p.y, p.x) { p.x = 1; p.y.a = 2; q.b = 3; }\n"
     "pub fn none(p: &mut P) writes() { let v = p.x; }\npub fn whole(p: &mut P) writes(p) { p.x = 0; }\n"
     "pub fn swap(p: &mut Pair, t: Ticket +Live) -> Ticket +Live writes(p.t)"
     " ensures ownership { return <- p.t; p.t <- t; } { return replace(&mut p.t, t); }\n"),
    ("aggregate-private-concept-stays-v1", 1,
     "linear concept Live {}\nclass Ticket {}\npub fn f() -> i32 { return 1; }\n"),
    ("aggregate-capabilities", 2,
     "pub linear concept Live {}\npub class Ticket {}\npub type Pair = { t: Ticket +Live, n: i32 };\n"
     "pub class Holder { priv p: Pair, pub k: u8 }\npub fn f(x: i32) -> i32 { return x; }\n"
     "pub fn n(p: &Pair) -> i32 { return p.n; }\n"),
    ("aggregate-ownership", 2,
     "pub linear concept Live {}\npub class Ticket {}\npub type Pair = { t: Ticket +Live, n: i32 };\n"
     "type Two = { slot: Ticket +Live, keep: Ticket +Live };\n"
     "pub fn keep(t: Ticket +Live) -> Ticket +Live { return t; }\n"
     "pub fn wrap(t: Ticket +Live, n: i32) -> Pair { return Pair { t: t, n: n }; }\n"
     "pub fn pick(p: Pair) -> Ticket +Live { return p.t; }\n"
     "pub fn swap(p: &mut Pair, t: Ticket +Live) -> Ticket +Live ensures ownership { return <- p.t; p.t <- t; }"
     " { return replace(&mut p.t, t); }\n"
     "pub fn touch(p: &mut Pair) { p.n = 1; }\n"
     "pub fn rotate(s: &mut Two, t: Ticket +Live) -> Ticket +Live ensures ownership { return <- s.slot; s.slot <- t; }"
     " { return replace(&mut s.slot, t); }\n"),
    ("aggregate-variant-routes", 2,
     "pub linear concept Live {}\npub class Ticket {}\ntype Two = union { a: Ticket +Live, b: Ticket +Live };\n"
     "pub class Either {\n    priv tag: i32,\n    priv payload: Two,\n"
     "    invariant((self.tag == 2 && active(self.payload.a)) || (self.tag == -1 && active(self.payload.b)))\n"
     "    pub match { A: a, B: b }\n}\n"
     "pub fn left(t: Ticket +Live) -> Either ensures ownership { return.payload.a <- t; }"
     " { return Either { tag: 2, payload: Two { a: t } }; }\n"
     "pub fn unwrap(e: Either) -> Ticket +Live ensures ownership { return <- e.payload.a; return <- e.payload.b; }"
     " { match e { A(x) => { return x; }, B(y) => { return y; } }; }\n"
     "pub fn pick(t: Ticket +Live, l: bool) -> Either ensures ownership { return.payload.a <- t; return.payload.b <- t; }"
     " { if l { return Either { tag: 2, payload: Two { a: t } }; } return Either { tag: -1, payload: Two { b: t } }; }\n"),
    ("aggregate-destructors", 2,
     "pub type P = { n: i32 };\npub class Guard {\n    priv n: i32,\n    drop(&mut self) { self.n = 0; }\n}\n"
     "pub class Outer {\n    pub g: Guard,\n    drop(&mut self) { }\n}\n"
     "pub fn make(n: i32) -> Guard { return Guard { n: n }; }\npub fn eat(g: Guard) { }\n"
     "pub fn peek(g: &Guard) -> i32 { return g.n; }\npub fn wrap(n: i32) -> Outer { return Outer { g: make(n) }; }\n"
     "pub fn p(x: i32) -> P { return P { n: x }; }\n"),
    ("aggregate-class-forward-reference", 2,
     "pub class A { pub z: Z }\npub class Z { priv v: i32 }\npub fn a(x: A) -> i32 { return 1; }\n"),
)

# Mutations of the aggregate-records interface that the reader must classify
# before it consults the production record.
V2_CONTROLS = (
    ("v2-resource-feature", '"features":["aggregate-v1","scalar-v1"]',
     '"features":["aggregate-v1","resource-v1","scalar-v1"]', "semantic_mismatch"),
    ("v2-unknown-feature", '"features":["aggregate-v1","scalar-v1"]',
     '"features":["aggregate-v1","generic-v1","scalar-v1"]', "unsupported_feature"),
    ("v2-wrong-offset", '"name":"y","offset":4', '"name":"y","offset":5', "semantic_mismatch"),
    ("v2-wrong-layout", '"layout":{"align":4,"size":8}', '"layout":{"align":4,"size":12}', "semantic_mismatch"),
    ("v2-not-copy", '"allow_drop":true,"capabilities":[],"copy":true,"destructor":null,"fields":[{"align":4,"name":"x"',
     '"allow_drop":true,"capabilities":[],"copy":false,"destructor":null,"fields":[{"align":4,"name":"x"',
     "semantic_mismatch"),
    ("v2-capabilities", '"capabilities":[],"copy":true,"destructor":null,"fields":[{"align":4,"name":"x"',
     '"capabilities":[{"linear":true,"name":"Live"}],"copy":true,"destructor":null,"fields":[{"align":4,"name":"x"',
     "unsupported_feature"),
    ("v2-borrows", '{"borrows":[],"effects":[],"kind":"fn","name":"f"',
     '{"borrows":[{"kind":"static"}],"effects":[],"kind":"fn","name":"f"', "semantic_mismatch"),
    ("v2-reference-param", '"params":["i32"]', '"params":["&i32"]', "semantic_mismatch"),
    # Another module the header does not expect as a dependency.
    ("v2-foreign-class-param", '"params":["i32"]', '"params":["root::dep::C"]', "semantic_mismatch"),
    ("v2-broken-shape", '"params":["i32"]', '"params":["{x:i32"]', "malformed_format"),
    ("v2-missing-borrows", '{"borrows":[],"effects":[],"kind":"fn","name":"g"', '{"effects":[],"kind":"fn","name":"g"',
     "malformed_format"),
    ("v2-type-after-fn", None, None, "malformed_format"),
)

# Shared fixtures whose expected rejection predates a B6 slice Stage 0 already
# implements; F0 keeps the shared expectation until A5.5 reaches the same slice.
# Stage 0 must instead emit the given format and read it back unchanged.
STAGE0_AHEAD = {"C1315": 2}

# Mutations of the aggregate-classes interface: Copy and drop eligibility,
# field visibility and class references are recomputed by the reader.
CLASS_CONTROLS = (
    ("class-copy-with-non-copy-field", '"copy":false,"destructor":null,"fields":[{"align":4,"name":"a"',
     '"copy":true,"destructor":null,"fields":[{"align":4,"name":"a"', "semantic_mismatch"),
    ("class-transparent-copy-mismatch", '"copy":true,"destructor":null,"fields":[{"align":4,"name":"c"',
     '"copy":false,"destructor":null,"fields":[{"align":4,"name":"c"', "semantic_mismatch"),
    ("class-not-droppable", '{"allow_drop":true,"capabilities":[],"copy":true,"destructor":null,"fields":[{"align":4,"name":"n"',
     '{"allow_drop":false,"capabilities":[],"copy":true,"destructor":null,"fields":[{"align":4,"name":"n"',
     "semantic_mismatch"),
    ("class-private-field-in-shape", '"name":"z","offset":4,"size":4,"ty":"i32","visibility":"pub"',
     '"name":"z","offset":4,"size":4,"ty":"i32","visibility":"priv"', "semantic_mismatch"),
    ("class-unknown-own-class", '"params":["root::main::Counter"]', '"params":["root::main::Missing"]',
     "semantic_mismatch"),
    ("class-contains-itself", '"name":"v","offset":0,"size":4,"ty":"i32","visibility":"priv"',
     '"name":"v","offset":0,"size":4,"ty":"root::main::Plain","visibility":"priv"', "semantic_mismatch"),
    ("class-foreign-class", '"params":["root::main::Counter"]', '"params":["root::other::Counter"]',
     "semantic_mismatch"),
    ("class-capability-modifier", '"params":["root::main::Counter"]', '"params":["root::main::Counter +root::other::Live"]',
     "semantic_mismatch"),
    ("class-tag-on-public-field", '"name":"Pair","shape":"class","tag":null',
     '"name":"Pair","shape":"class","tag":{"field":"a","members":[],"payload":"b"}', "semantic_mismatch"),
    ("class-tag-on-record", '"name":"Wrap","shape":"record","tag":null',
     '"name":"Wrap","shape":"record","tag":{"field":"z","members":[],"payload":"c"}', "semantic_mismatch"),
)

# Mutations of the shared-reference interface (resource-v1, borrows only).
REFERENCE_CONTROLS = (
    ("ref-missing-borrows", '{"borrows":[{"kind":"static"}],"effects":[],"kind":"fn","name":"hello"',
     '{"borrows":[],"effects":[],"kind":"fn","name":"hello"', "semantic_mismatch"),
    ("ref-static-non-bytes", '{"borrows":[{"kind":"shared","param":0,"source_path":[]}],"effects":[],"kind":"fn","name":"whole"',
     '{"borrows":[{"kind":"static"}],"effects":[],"kind":"fn","name":"whole"', "semantic_mismatch"),
    ("ref-path-wrong-type", '"source_path":[{"i":1,"k":"field"},{"i":1,"k":"field"}]',
     '"source_path":[{"i":1,"k":"field"},{"i":0,"k":"field"}]', "semantic_mismatch"),
    ("ref-path-out-of-range", '"source_path":[{"i":1,"k":"field"},{"i":1,"k":"field"}]',
     '"source_path":[{"i":1,"k":"field"},{"i":2,"k":"field"}]', "semantic_mismatch"),
    ("ref-param-out-of-range", '{"borrows":[{"kind":"shared","param":0,"source_path":[]}],"effects":[],"kind":"fn","name":"first"',
     '{"borrows":[{"kind":"shared","param":1,"source_path":[]}],"effects":[],"kind":"fn","name":"first"',
     "semantic_mismatch"),
    ("ref-unsorted-borrows", '{"borrows":[{"kind":"static"}],"effects":[],"kind":"fn","name":"hello"',
     '{"borrows":[{"kind":"shared","param":0,"source_path":[]},{"kind":"static"}],"effects":[],"kind":"fn","name":"hello"',
     "malformed_format"),
    ("ref-exclusive-source", '"borrows":[{"kind":"shared","param":0,"source_path":[]}],"effects":[],"kind":"fn","name":"first"',
     '"borrows":[{"kind":"exclusive","param":0,"source_path":[]}],"effects":[],"kind":"fn","name":"first"',
     "semantic_mismatch"),
    ("ref-variant-step", '"source_path":[{"i":1,"k":"field"},{"i":1,"k":"field"}]', '"source_path":[{"k":"some"}]',
     "unsupported_feature"),
    ("ref-exclusive-param", '"params":["&[u8]"]', '"params":["&mut [u8]"]', "unsupported_feature"),
    ("ref-missing-resource-feature", '"features":["aggregate-v1","resource-v1","scalar-v1"]',
     '"features":["aggregate-v1","scalar-v1"]', "semantic_mismatch"),
)

# Per-leaf borrow sources of record results (D077): `return_path` names the
# reference leaf, present exactly for a record result; every leaf has one
# source of its kind, and exclusive leaves of one parameter are disjoint.
F0_ = '{"i":0,"k":"field"}'
F1_ = '{"i":1,"k":"field"}'
SPLIT_X = '{"kind":"shared","param":0,"return_path":[' + F0_ + '],"source_path":[' + F0_ + ']}'
SPLIT_B = '{"kind":"exclusive","param":0,"return_path":[' + F1_ + '],"source_path":[' + F1_ + ',' + F1_ + ']}'
MIX_S = '{"kind":"shared","param":2,"return_path":[' + F1_ + '],"source_path":[]}'
MIX_VX = '{"kind":"shared","param":0,"return_path":[' + F0_ + ',' + F0_ + '],"source_path":[' + F0_ + ']}'
LEAF_EXPECTED = ('"borrows":[' + SPLIT_X + ',' + SPLIT_B + ']', MIX_VX, MIX_S,
                 '"ret":"{v:{x:&i32,b:&mut i32},s:&[u8]}"', '"ty":"{x:&i32,b:&mut i32}"')
LEAF_CONTROLS = (
    ("leaf-missing-return-path", SPLIT_X, SPLIT_X.replace('"return_path":[' + F0_ + '],', ''),
     "semantic_mismatch"),
    ("leaf-empty-return-path", SPLIT_X, SPLIT_X.replace('"return_path":[' + F0_ + ']', '"return_path":[]'),
     "malformed_format"),
    ("leaf-unsorted", SPLIT_X + ',' + SPLIT_B, SPLIT_B + ',' + SPLIT_X, "malformed_format"),
    ("leaf-missing-source", SPLIT_X + ',' + SPLIT_B, SPLIT_B, "semantic_mismatch"),
    ("leaf-wrong-kind", SPLIT_B, SPLIT_B.replace('"exclusive"', '"shared"'), "semantic_mismatch"),
    ("leaf-not-a-leaf", MIX_VX, MIX_VX.replace('"return_path":[' + F0_ + ',' + F0_ + ']', '"return_path":[' + F0_ + ']'),
     "semantic_mismatch"),
    ("leaf-two-sources", MIX_VX, MIX_VX + ',' + MIX_VX.replace('"source_path":[' + F0_ + ']',
                                                                '"source_path":[' + F1_ + ',' + F1_ + ']'),
     "semantic_mismatch"),
    ("leaf-overlapping-exclusive", SPLIT_X, SPLIT_X.replace('"source_path":[' + F0_ + ']',
                                                            '"source_path":[' + F1_ + ',' + F1_ + ']'),
     "semantic_mismatch"),
    ("leaf-static", '"borrows":[' + SPLIT_X, '"borrows":[{"kind":"static"},' + SPLIT_X, "semantic_mismatch"),
    ("leaf-variant-return-path", SPLIT_X, SPLIT_X.replace('"return_path":[' + F0_ + ']', '"return_path":[{"k":"some"}]'),
     "unsupported_feature"),
    ("leaf-reference-in-union", '"ty":"{x:&i32,b:&mut i32}"', '"ty":"union{x:&i32,b:&mut i32}"',
     "unsupported_feature"),
    ("leaf-reference-in-class", '"name":"View","shape":"record"', '"name":"View","shape":"class"',
     "unsupported_feature"),
    ("leaf-reference-below-union", '"ty":"{x:&i32,b:&mut i32}"', '"ty":"union{v:{x:&i32,b:&mut i32}}"',
     "unsupported_feature"),
    ("leaf-reference-below-nested-union", '"ty":"{x:&i32,b:&mut i32}"',
     '"ty":"{u:union{v:{x:&i32,b:&mut i32}}}"', "unsupported_feature"),
    ("leaf-nested-reference", '"ty":"{x:&i32,b:&mut i32}"', '"ty":"&{x:&i32,b:&mut i32}"', "unsupported_feature"),
    ("leaf-mut-slice-field", '"ty":"&[u8]","visibility":"pub"}],"kind":"type"',
     '"ty":"&mut [u8]","visibility":"pub"}],"kind":"type"', "unsupported_feature"),
)

# Mutations of the exclusive-reference interface: borrow kinds follow the
# returned reference, and an omitted `writes(...)` is the §4.2 default
# domain exactly when a parameter is `&mut` (Stage 0 has no writable globals).
TICK_WRITES = '"params":["&mut root::main::C"],"reads":[],"ret":"void","visibility":"pub","writes":'
YB_SIGNATURE = '"reads":[],"ret":"&mut i32","visibility":"pub","writes":[{"kind":"default"}]'
EXCLUSIVE_CONTROLS = (
    ("excl-default-without-mut", '"ret":"i32","visibility":"pub","writes":[]}',
     '"ret":"i32","visibility":"pub","writes":[{"kind":"default"}]}', "semantic_mismatch"),
    ("excl-duplicate-default", TICK_WRITES + '[{"kind":"default"}]',
     TICK_WRITES + '[{"kind":"default"},{"kind":"default"}]', "malformed_format"),
    ("excl-default-extra-field", TICK_WRITES + '[{"kind":"default"}]',
     TICK_WRITES + '[{"kind":"default","param":0}]', "malformed_format"),
    ("excl-write-entry-without-path", TICK_WRITES + '[{"kind":"default"}]',
     TICK_WRITES + '[{"kind":"param","param":0}]', "malformed_format"),
    ("excl-writes-not-array", TICK_WRITES + '[{"kind":"default"}]', TICK_WRITES + '{}', "malformed_format"),
    ("excl-shared-kind-for-mut-result", '{"kind":"exclusive","param":0', '{"kind":"shared","param":0',
     "semantic_mismatch"),
    ("excl-exclusive-kind-for-shared-result",
     '{"borrows":[{"kind":"shared","param":0,"source_path":[{"i":1,"k":"field"}]}]',
     '{"borrows":[{"kind":"exclusive","param":0,"source_path":[{"i":1,"k":"field"}]}]', "semantic_mismatch"),
    ("excl-mut-result-from-shared-param", '"params":["&mut {x:i32,y:{a:u8,b:i32}}"],' + YB_SIGNATURE,
     '"params":["&{x:i32,y:{a:u8,b:i32}}"],' + YB_SIGNATURE.replace('[{"kind":"default"}]', '[]'),
     "semantic_mismatch"),
    ("excl-mut-slice-param", '"params":["&mut i32","i32"]', '"params":["&mut [u8]","i32"]', "unsupported_feature"),
)

# Explicit `writes(...)` domains (#289): canonical sorted parameter paths,
# no prefix-covered entry, field steps below `&mut` parameters only, and
# every storage destination that does not keep its leaf in place covered.
W0 = '{"kind":"param","param":0,"path":[{"i":0,"k":"field"}]}'
W1 = '{"kind":"param","param":0,"path":[{"i":1,"k":"field"}]}'
W2 = '{"kind":"param","param":1,"path":[{"i":1,"k":"field"}]}'
W_ONLY = f'"writes":[{W0},{W1},{W2}]'
W_WHOLE = '"writes":[{"kind":"param","param":0,"path":[]}]'
W_SWAP = f'"writes":[{W0}]}}'
W_NONE = '"name":"none","ownership":[],"params":["&mut {x:i32,y:{a:u8,b:i32}}"],"reads":[],"ret":"void","visibility":"pub","writes":[]'
WRITE_EXPECTED = (W_ONLY, W_WHOLE, W_SWAP, W_NONE)
WRITE_CONTROLS = (
    ("write-unsorted", W_ONLY, f'"writes":[{W1},{W0},{W2}]', "malformed_format"),
    ("write-duplicate", W_ONLY, f'"writes":[{W0},{W0},{W1},{W2}]', "malformed_format"),
    ("write-redundant-prefix", W_WHOLE, W_WHOLE[:-1] + f',{W0}]', "malformed_format"),
    ("write-default-mixed", W_WHOLE, '"writes":[{"kind":"default"},' + W_WHOLE[10:], "malformed_format"),
    ("write-by-value-param", W_SWAP, '"writes":[{"kind":"param","param":1,"path":[]}]}', "semantic_mismatch"),
    ("write-param-out-of-range", W_WHOLE, W_WHOLE.replace('"param":0', '"param":3'), "semantic_mismatch"),
    ("write-path-out-of-range", W_WHOLE, W_WHOLE.replace('[]', '[{"i":2,"k":"field"}]'), "semantic_mismatch"),
    ("write-through-scalar", W_WHOLE, W_WHOLE.replace('[]', '[{"i":0,"k":"field"},{"i":0,"k":"field"}]'),
     "semantic_mismatch"),
    ("write-uncovered-storage", W_SWAP, W_SWAP.replace('"i":0', '"i":1'), "semantic_mismatch"),
    ("write-variant-step", W_WHOLE,
     W_WHOLE.replace('[]', '[{"k":"variant","member":0,"payload":1,"tag":0,"value":0}]'), "unsupported_feature"),
    ("write-bytes-domain", W_WHOLE, W_WHOLE.replace('"param",', '"bytes",'), "unsupported_feature"),
)

# Mutations of the capability interface: concept records, use-site
# modifiers and allow_drop recomputed from linear fields.
CONCEPT_LINE = '{"kind":"concept","linear":true,"name":"Live","visibility":"pub"}'
PAIR_TICKET = '"ty":"root::main::Ticket +root::main::Live","visibility":"pub"'
CAPABILITY_CONTROLS = (
    ("cap-unknown-concept", PAIR_TICKET, PAIR_TICKET.replace("main::Live", "main::Dead"), "semantic_mismatch"),
    ("cap-foreign-concept", PAIR_TICKET, PAIR_TICKET.replace("main::Live", "other::Live"), "semantic_mismatch"),
    ("cap-bare-concept", PAIR_TICKET, PAIR_TICKET.replace("+root::main::Live", "+Live"), "malformed_format"),
    ("cap-consumed-modifier", PAIR_TICKET, PAIR_TICKET.replace("+root", "~root"), "semantic_mismatch"),
    ("cap-linear-record-droppable", '{"allow_drop":false,"capabilities":[],"copy":false,"destructor":null,"fields":[{"align":8,"name":"t"',
     '{"allow_drop":true,"capabilities":[],"copy":false,"destructor":null,"fields":[{"align":8,"name":"t"', "semantic_mismatch"),
    ("cap-plain-class-not-droppable", '{"allow_drop":true,"capabilities":[],"copy":false,"destructor":null,"fields":[],',
     '{"allow_drop":false,"capabilities":[],"copy":false,"destructor":null,"fields":[],', "semantic_mismatch"),
    ("cap-resource-class-copy", '{"allow_drop":true,"capabilities":[],"copy":false,"destructor":null,"fields":[],',
     '{"allow_drop":true,"capabilities":[],"copy":true,"destructor":null,"fields":[],', "semantic_mismatch"),
    ("cap-resource-class-layout", '"fields":[],"kind":"type","layout":{"align":8,"size":8}',
     '"fields":[],"kind":"type","layout":{"align":1,"size":0}', "semantic_mismatch"),
    ("cap-nonlinear-concept", CONCEPT_LINE, CONCEPT_LINE.replace("true", "false"), "unsupported_feature"),
    ("cap-missing-concept-record", CONCEPT_LINE + "\n", "", "semantic_mismatch"),
    ("cap-concept-extra-field", CONCEPT_LINE, CONCEPT_LINE[:-1] + ',"x":1}', "malformed_format"),
    ("cap-missing-resource-feature", '"features":["aggregate-v1","resource-v1","scalar-v1"]',
     '"features":["aggregate-v1","scalar-v1"]', "semantic_mismatch"),
    ("cap-concept-after-type", None, None, "malformed_format"),
)

# Mutations of the ownership summaries in aggregate-ownership. `rotate` reads
# `s.slot` into the result, keeps `s.keep` in place and stores `t` in
# `s.slot`; `wrap` routes `t` to field 0 of its result.
KEPT = ('{"consumed":[],"dest":{"kind":"storage","param":0,"path":[{"i":1,"k":"field"}]},'
        '"input_param":0,"input_path":[{"i":1,"k":"field"}]}')
TAKEN = '{"consumed":[],"dest":{"kind":"return","path":[]},"input_param":0,"input_path":[{"i":0,"k":"field"}]}'
STORED = ('{"consumed":[],"dest":{"kind":"storage","param":0,"path":[{"i":0,"k":"field"}]},'
          '"input_param":1,"input_path":[]}],"params":["&mut {slot')
WRAPPED = '"dest":{"kind":"return","path":[{"i":0,"k":"field"}]}'
LIVE = '"root::main::Live"'
OWNERSHIP_CONTROLS = (
    ("own-missing-leaf", KEPT + ",", "", "semantic_mismatch"),
    ("own-unsorted", TAKEN + "," + KEPT, KEPT + "," + TAKEN, "malformed_format"),
    ("own-unknown-consumed", KEPT, KEPT.replace("[],", '["root::main::Dead"],', 1), "semantic_mismatch"),
    ("own-consumed-with-dest", KEPT, KEPT.replace("[],", f"[{LIVE}],", 1), "semantic_mismatch"),
    ("own-kept-without-dest", KEPT, KEPT.replace('{"kind":"storage","param":0,"path":[{"i":1,"k":"field"}]}', "null"),
     "semantic_mismatch"),
    ("own-dest-wrong-type", WRAPPED, WRAPPED.replace('"i":0', '"i":1'), "semantic_mismatch"),
    ("own-dest-out-of-range", WRAPPED, WRAPPED.replace('"i":0', '"i":2'), "semantic_mismatch"),
    ("own-double-claim", STORED, STORED.replace('"i":0', '"i":1', 1), "semantic_mismatch"),
    ("own-storage-by-value", STORED, STORED.replace('"param":0', '"param":1', 1), "semantic_mismatch"),
    ("own-non-leaf-entry", '"name":"touch","ownership":[]',
     '"name":"touch","ownership":[{"consumed":[],"dest":null,"input_param":0,"input_path":[{"i":1,"k":"field"}]}]',
     "semantic_mismatch"),
    ("own-option-step", WRAPPED, '"dest":{"kind":"return","path":[{"k":"some"}]}', "unsupported_feature"),
    ("own-untagged-cases", WRAPPED, '"dest":{"kind":"return_cases","paths":[[{"i":0,"k":"field"}],[{"i":1,"k":"field"}]]}',
     "semantic_mismatch"),
    ("own-extra-field", WRAPPED, WRAPPED[:-1] + ',"x":1}', "malformed_format"),
    ("own-unconsumed-tilde", '"params":["root::main::Ticket +root::main::Live"]',
     '"params":["root::main::Ticket ~root::main::Live"]', "semantic_mismatch"),
    ("own-tilde-result", '"reads":[],"ret":"{t:root::main::Ticket +root::main::Live,n:i32}"',
     '"reads":[],"ret":"{t:root::main::Ticket ~root::main::Live,n:i32}"', "semantic_mismatch"),
)

# Mutations of the variant routes in aggregate-variant-routes. Member `a`
# (index 0) has tag value 2 and `b` (index 1) has -1, so path order (by tag,
# payload, value, member) differs from member order.
VA = '{"k":"variant","member":0,"payload":1,"tag":0,"value":2}'
VB = '{"k":"variant","member":1,"payload":1,"tag":0,"value":-1}'
LEFT = '"name":"left","ownership":[{"consumed":[],"dest":{"kind":"return","path":[' + VA + ']}'
CASES = '"paths":[[' + VB + '],[' + VA + ']]'
UNWRAP_B = '{"consumed":[],"dest":{"kind":"return","path":[]},"input_param":0,"input_path":[' + VB + ']}'
UNWRAP_A = '{"consumed":[],"dest":{"kind":"return","path":[]},"input_param":0,"input_path":[' + VA + ']}'
VARIANT_CONTROLS = (
    ("var-cases-unsorted", CASES, '"paths":[[' + VA + '],[' + VB + ']]', "malformed_format"),
    ("var-single-case", CASES, '"paths":[[' + VA + ']]', "malformed_format"),
    ("var-cases-same-member", CASES, '"paths":[[' + VB + '],[' + VB.replace('"value":-1', '"value":2') + ']]',
     "semantic_mismatch"),
    ("var-unknown-value", LEFT, LEFT.replace('"value":2', '"value":5'), "semantic_mismatch"),
    ("var-wrong-tag-field", LEFT, LEFT.replace('"tag":0', '"tag":1'), "semantic_mismatch"),
    ("var-nested-variant", LEFT, LEFT.replace('"path":[' + VA, '"path":[{"i":0,"k":"field"},' + VA), "unsupported_feature"),
    ("var-extra-field", LEFT, LEFT.replace(VA, VA[:-1] + ',"x":1}'), "malformed_format"),
    ("var-string-value", LEFT, LEFT.replace('"value":2', '"value":"2"'), "malformed_format"),
    ("var-missing-case-leaf", UNWRAP_B + ",", "", "semantic_mismatch"),
    ("var-unsorted-leaves", UNWRAP_B + "," + UNWRAP_A, UNWRAP_A + "," + UNWRAP_B, "malformed_format"),
    ("var-tagged-input-consumed", UNWRAP_B,
     UNWRAP_B.replace('"consumed":[],"dest":{"kind":"return","path":[]}', '"consumed":["root::main::Live"],"dest":null'),
     "unsupported_feature"),
)

# Mutations of the destructor records in aggregate-destructors: a stage 1
# destructor has no cleanup dependencies and the default write domain of
# its exclusive `self`; its class is droppable and never Copy.
DTOR = '"destructor":{"deps":[],"writes":[{"kind":"default"}]}'
GUARD_DTOR = '"copy":false,' + DTOR + ',"fields":[{"align":4,"name":"n"'
DESTRUCTOR_CONTROLS = (
    ("dtor-dependency", GUARD_DTOR, GUARD_DTOR.replace('"deps":[]', '"deps":["root::main::P"]'), "unsupported_feature"),
    ("dtor-dependency-malformed", GUARD_DTOR, GUARD_DTOR.replace('"deps":[]', '"deps":[1]'), "malformed_format"),
    ("dtor-empty-writes", GUARD_DTOR, GUARD_DTOR.replace('"writes":[{"kind":"default"}]', '"writes":[]'),
     "unsupported_feature"),
    ("dtor-duplicate-default", GUARD_DTOR,
     GUARD_DTOR.replace('[{"kind":"default"}]', '[{"kind":"default"},{"kind":"default"}]'), "malformed_format"),
    ("dtor-extra-field", GUARD_DTOR, GUARD_DTOR.replace('"deps":[]', '"deps":[],"x":1'), "malformed_format"),
    ("dtor-not-object", GUARD_DTOR, GUARD_DTOR.replace(DTOR, '"destructor":true'), "malformed_format"),
    ("dtor-copy", GUARD_DTOR, GUARD_DTOR.replace('"copy":false', '"copy":true'), "semantic_mismatch"),
    ("dtor-on-record", '"copy":true,"destructor":null', '"copy":true,' + DTOR, "semantic_mismatch"),
)

# Dependency interfaces carried in the request (`DEP_INTERFACE` right after
# its `EXPECT_DEP`) are checked eagerly, whether or not the module uses them.
# Each control names how the supplied block is placed or altered.
DEP_SOURCE = "pub fn g() -> i32 { return 1; }\n"
DEP_CONTROLS = (
    ("dep-interface-accepted", "valid", None),
    ("dep-interface-digest", "digest", "semantic_mismatch"),
    ("dep-interface-identity", "identity", "semantic_mismatch"),
    ("dep-interface-spec", "spec", "semantic_mismatch"),
    ("dep-interface-corrupt", "corrupt", "malformed_format"),
    ("dep-interface-unsupported", "unsupported", "unsupported_feature"),
    ("dep-interface-orphan", "orphan", "malformed_format"),
    ("dep-interface-repeated", "repeated", "malformed_format"),
)


# Imported items by what the request says about their module: `root` is the
# module's own package; other aliases map through EXPECT_ALIAS. A module the
# request rules out (known package, not expected) is a mismatch; an unmapped
# alias or an expected dependency whose interface is not supplied is outside
# the subset.
ALIAS_SOURCE = "import dep_a::core as a;\npub fn f() -> i32 { return a::g(); }\n"
ROOT_SOURCE = "import root::util as u;\npub fn f() -> i32 { return u::g(); }\n"
ITEM_SOURCE = "import dep_a::core::{g};\npub fn f() -> i32 { return %s; }\n"
SHA = "a" * 64
ALIAS_PROBES = (
    ("alias-expected-no-interface", ALIAS_SOURCE, [("dep_a", "dep:alpha")], ["dep:alpha::core"],
     "unsupported_feature"),
    ("alias-unexpected-module", ALIAS_SOURCE, [("dep_a", "dep:alpha")], ["dep:alpha::other"], "semantic_mismatch"),
    ("alias-other-package", ALIAS_SOURCE, [("dep_a", "dep:beta")], ["dep:alpha::core"], "semantic_mismatch"),
    ("root-expected-no-interface", ROOT_SOURCE, [], ["root::util"], "unsupported_feature"),
    ("root-unexpected-module", ROOT_SOURCE, [], [], "semantic_mismatch"),
    ("alias-unmapped", ALIAS_SOURCE, [("dep_b", "dep:alpha")], ["dep:alpha::core"], "unsupported_feature"),
    ("alias-unused", "import dep_a::core as a;\npub fn f() -> i32 { return 1; }\n", [], [], None),
    # An item import is judged where its item is used, never by itself.
    ("item-unused-unmapped", ITEM_SOURCE % "1", [], [], None),
    ("item-unused-unexpected", ITEM_SOURCE % "1", [("dep_a", "dep:alpha")], [], None),
    ("item-unused-no-interface", ITEM_SOURCE % "1", [("dep_a", "dep:alpha")], ["dep:alpha::core"], None),
    ("item-used-unmapped", ITEM_SOURCE % "g()", [], [], "unsupported_feature"),
    ("item-used-unexpected", ITEM_SOURCE % "g()", [("dep_a", "dep:alpha")], [], "semantic_mismatch"),
    ("item-used-no-interface", ITEM_SOURCE % "g()", [("dep_a", "dep:alpha")], ["dep:alpha::core"],
     "unsupported_feature"),
    ("item-type-used-unexpected", "import root::util::{C as D};\npub fn f(x: D) -> i32 { return 1; }\n", [], [],
     "semantic_mismatch"),
    ("alias-root", ROOT_SOURCE, [("root", "root")], ["root::util"], "malformed_format"),
    ("alias-repeated", ALIAS_SOURCE, [("dep_a", "dep:alpha"), ("dep_a", "dep:alpha")], [], "malformed_format"),
    ("alias-bad-package", ALIAS_SOURCE, [("dep_a", "alpha")], [], "malformed_format"),
)


def _alias_bundle(context, source, aliases, deps):
    bundle = build_bundle("emit", {**context, "deps": [{"module": m, "sha256": SHA} for m in deps]}, source=source)
    header = b"CAPPU-INTERFACE-BUNDLE 1\n"
    lines = b"".join(f"EXPECT_ALIAS {len(a)} {len(p)}\n{a}\n{p}\n".encode("ascii") for a, p in aliases)
    return header + lines + bundle[len(header):]


def _dep_bundle(context, source, module, block, placement):
    """An EMIT bundle expecting `module` with `block` as its interface."""
    sha = "0" * 64 if placement == "digest" else digest_bytes(block)
    bundle = build_bundle("emit", {**context, "deps": [{"module": module, "sha256": sha}]}, source=source)
    expect = f"EXPECT_DEP {len(module)} 64\n{module}\n{sha}\n".encode("ascii")
    item = f"DEP_INTERFACE {len(block)}\n".encode("ascii") + block + b"\n"
    if bundle.count(expect) != 1:
        raise LexerFailure("outcome_mismatch", "dependency anchor is not unique")
    if placement == "orphan":
        header = b"CAPPU-INTERFACE-BUNDLE 1\n"
        return header + item + bundle[len(header):]
    return bundle.replace(expect, expect + item * (2 if placement == "repeated" else 1))


# CHECK resolves another module's classes through the supplied dependency
# interface: (name, class named by the parameter, interface supplied, outcome).
FOREIGN_DEP = "pub class C { pub v: i32 }\npub fn g() -> i32 { return 1; }\n"
FOREIGN_MAIN = "pub class C { pub v: i32 }\npub fn f(c: C) -> i32 { return c.v; }\n"
FOREIGN_CHECKS = (
    ("foreign-class-resolved", "root::dep::C", True, None),
    ("foreign-class-not-public", "root::dep::D", True, "semantic_mismatch"),
    ("foreign-class-no-interface", "root::dep::C", False, "unsupported_feature"),
    ("foreign-class-unexpected-module", "root::else::C", True, "semantic_mismatch"),
)


def _foreign_check(context, payload, dep_block, class_name, supplied):
    """A CHECK bundle whose interface takes `class_name` in place of its own C."""
    lines = payload["cappui"].split("\n")
    own = [line for line in lines if '"kind":"type"' in line]
    if len(own) != 1:
        raise LexerFailure("outcome_mismatch", "foreign check: expected one own type record")
    cappui = "\n".join(line for line in lines if line not in own).replace('"root::main::C"', f'"{class_name}"')
    new_sha = digest_bytes(cappui.encode("utf-8"))
    check = payload["check"].replace(payload["interface_sha256"], new_sha)
    bundle = build_bundle("check", context, cappui=cappui, check=check)
    if not supplied:
        return bundle, cappui
    sha = context["deps"][0]["sha256"]
    expect = f"EXPECT_DEP 9 64\nroot::dep\n{sha}\n".encode("ascii")
    item = f"DEP_INTERFACE {len(dep_block)}\n".encode("ascii") + dep_block + b"\n"
    return bundle.replace(expect, expect + item), cappui


# EMIT builds a stub for each dependency whose interface is supplied: its
# concepts, shapes and classes without tag tables. Each case emits the
# dependency under (alias, package, module), then the importing module; an
# accepted interface must read back with the dependency interface supplied.
EMIT_DEP = (
    "pub linear concept Live {}\npub class Ticket {}\npub type P = { x: i32, y: u8 };\n"
    "pub class C { pub v: i32, priv w: P, pub copy }\npub class Guard { priv n: i32, drop(&mut self) { self.n = 0; } }\n"
    "pub class E { priv tag: i32, priv payload: U,"
    " invariant((self.tag == 2 && active(self.payload.a)) || (self.tag == -1 && active(self.payload.b)))"
    " pub match { A: a, B: b } pub copy }\n"
    "pub class F { priv tag: u8, priv payload: U,"
    " invariant((self.tag == 0 && active(self.payload.b)) || (self.tag == 1 && active(self.payload.a))) }\n"
    "type U = union { a: i32, b: u32 };\npub fn g() -> i32 { return 1; }\n"
    "pub fn set(c: &mut C, v: i32) { c.v = v; }\n"
    "pub fn setv(c: &mut C, v: i32) writes(c.v) { c.v = v; }\npub fn look(c: &mut C) writes() { }\n"
    "pub fn at(c: &C) -> &i32 ensures borrows { return <- c.v; } { return &c.v; }\n"
    "pub fn pick(a: &C, b: &mut C) -> &i32 ensures borrows { return <- b.v; } { return &b.v; }\n"
    "pub fn lit() -> &[u8] { return b\"hi\"; }\n"
    "pub type View = { x: &u8, n: &mut i32 };\n"
    "pub fn split(p: &mut P) -> View ensures borrows { return.x <- p.y; return.n <- p.x; }"
    " { return View { x: &p.y, n: &mut p.x }; }\n"
    "pub fn keep(t: Ticket +Live) -> Ticket +Live { return t; }\n"
    "pub type Hold = { t: Ticket +Live, n: i32 };\n"
    "unsafe extern fn issue_raw() -> Ticket +Live;\nunsafe extern fn release_raw(t: Ticket ~Live);\n"
    "pub fn issue() -> Ticket +Live { unsafe { return issue_raw(); } }\n"
    "pub fn release(t: Ticket ~Live) { unsafe { release_raw(t); } }\n"
    "pub fn swap(p: &mut Hold, t: Ticket +Live) -> Ticket +Live ensures ownership { return <- p.t; p.t <- t; }"
    " { return replace(&mut p.t, t); }\n"
    "pub fn eat(h: Hold) ensures ownership { consume h.t ~Live; } { release(h.t); }\n"
    "type V = union { a: Ticket +Live, b: Ticket +Live };\n"
    "pub class Either { priv tag: i32, priv payload: V,"
    " invariant((self.tag == 2 && active(self.payload.a)) || (self.tag == -1 && active(self.payload.b)))"
    " pub match { A: a, B: b } }\n"
    "pub fn left(t: Ticket +Live) -> Either ensures ownership { return.payload.a <- t; }"
    " { return Either { tag: 2, payload: V { a: t } }; }\n"
    "pub fn unwrap(e: Either) -> Ticket +Live ensures ownership { return <- e.payload.a; return <- e.payload.b; }"
    " { match e { A(x) => { return x; }, B(y) => { return y; } }; }\n"
)
ROOT_DEP = ("root", "root", "root::dep")
MULTI_BORROW = ('"borrows":[{"kind":"shared","param":1,"source_path":[{"i":0,"k":"field"}]}],"effects":[],"kind":"fn","name":"pick"',
                '"borrows":[{"kind":"shared","param":0,"source_path":[{"i":0,"k":"field"}]},'
                '{"kind":"shared","param":1,"source_path":[{"i":0,"k":"field"}]}],"effects":[],"kind":"fn","name":"pick"')
ALPHA_DEP = ("alpha", "dep:alpha", "dep:alpha::core")
FOREIGN_EMITS = (
    ("emit-foreign-class", ROOT_DEP,
     "import root::dep as d;\npub class Box { pub c: d::C }\npub fn f(c: d::C) -> i32 { return c.v; }\n"
     "pub fn h(p: d::P) -> i32 { return p.x; }\npub fn k(g: d::Guard) { }\n",
     ['"ty":"root::dep::C"', '"params":["root::dep::C"]', '"params":["{x:i32,y:u8}"]', '"params":["root::dep::Guard"]']),
    ("emit-foreign-capability", ROOT_DEP,
     "import root::dep as d;\npub class Hold { pub t: d::Ticket +d::Live }\npub fn f(h: Hold) -> Hold { return h; }\n",
     ['"ty":"root::dep::Ticket +root::dep::Live"']),
    ("emit-foreign-alias", ALPHA_DEP, "import alpha::core as c;\npub fn f(x: c::C) -> i32 { return x.v; }\n",
     ['"params":["dep:alpha::core::C"]']),
    ("emit-foreign-tagged", ROOT_DEP,
     "import root::dep as d;\npub fn f(e: d::E) -> i32 { match e { A(x) => { return x; }, B(y) => { return 0; } }; }\n"
     "pub fn h(x: d::F) -> d::F { return x; }\n",
     ['"params":["root::dep::E"]', '"ret":"root::dep::F"']),
    ("emit-foreign-call", ROOT_DEP,
     "import root::dep as d;\npub fn f(c: &mut d::C) -> i32 { d::set(c, d::g()); return c.v; }\n",
     ['"params":["&mut root::dep::C"]', '"writes":[{"kind":"default"}]']),
    ("emit-foreign-call-borrows", ROOT_DEP,
     "import root::dep as d;\npub fn f(c: &d::C) -> i32 { return *d::at(c); }\n"
     "pub fn g(a: &d::C, b: &mut d::C) -> &i32 ensures borrows { return <- b.v; } { return d::pick(a, b); }\n",
     ['"borrows":[{"kind":"shared","param":1,"source_path":[{"i":0,"k":"field"}]}]']),
    ("emit-foreign-call-leaves", ROOT_DEP,
     "import root::dep as d;\npub fn f(p: &mut d::P) -> u8 { let v = d::split(p); return *v.x; }\n"
     "pub fn g(p: &mut d::P) -> d::View ensures borrows { return.x <- p.y; return.n <- p.x; }"
     " { return d::split(p); }\n",
     ['"borrows":[{"kind":"shared","param":0,"return_path":[{"i":0,"k":"field"}],"source_path":[{"i":1,"k":"field"}]},'
      '{"kind":"exclusive","param":0,"return_path":[{"i":1,"k":"field"}],"source_path":[{"i":0,"k":"field"}]}]',
      '"ret":"{x:&u8,n:&mut i32}"']),
    ("emit-foreign-call-leaves-wrong-source", ROOT_DEP,
     "import root::dep as d;\n"
     "pub fn g(p: &mut d::P, q: &mut d::P) -> d::View ensures borrows { return.x <- q.y; return.n <- p.x; }"
     " { return d::split(p); }\n",
     "semantic_mismatch"),
    ("emit-foreign-call-wrong-source", ROOT_DEP,
     "import root::dep as d;\n"
     "pub fn g(a: &d::C, b: &mut d::C) -> &i32 ensures borrows { return <- a.v; } { return d::pick(a, b); }\n",
     "semantic_mismatch"),
    ("emit-foreign-call-ownership", ROOT_DEP,
     "import root::dep as d;\npub fn f(t: d::Ticket +d::Live) -> d::Ticket +d::Live { return d::unwrap(d::left(d::keep(t))); }\n"
     "pub fn g() { let mut h = d::Hold { t: d::issue(), n: 1 }; let old = d::swap(&mut h, d::issue()); d::release(old); d::eat(h); }\n"
     "pub fn k(t: d::Ticket ~d::Live) { d::release(t); }\n",
     ['"name":"f","ownership":[{"consumed":[],"dest":{"kind":"return","path":[]},"input_param":0,"input_path":[]}]',
      '"name":"k","ownership":[{"consumed":["root::dep::Live"],"dest":null,"input_param":0,"input_path":[]}]']),
    ("emit-foreign-call-leak", ROOT_DEP,
     "import root::dep as d;\npub fn f(t: d::Ticket +d::Live) { let x = d::keep(t); }\n", "semantic_mismatch"),
    ("emit-foreign-call-static", ROOT_DEP,
     "import root::dep as d;\npub fn f() -> &[u8] { return d::lit(); }\n", "unsupported_feature"),
    # A J1 v2 reader accepts several borrow sources; Stage 0 states one, so a
    # stub defers the function without affecting importers that do not call it.
    ("emit-foreign-multi-borrow-unused", ROOT_DEP, "import root::dep as d;\npub fn f() -> i32 { return d::g(); }\n",
     ['"name":"f"'], MULTI_BORROW),
    ("emit-foreign-multi-borrow", ROOT_DEP,
     "import root::dep as d;\npub fn f(a: &d::C, b: &mut d::C) -> i32 { return *d::pick(a, b); }\n",
     "unsupported_feature", MULTI_BORROW),
    ("emit-foreign-call-writes", ROOT_DEP,
     "import root::dep as d;\npub fn f(c: &mut d::C) writes(c.v) { d::setv(c, 1); d::look(c); }\n",
     ['"name":"f","ownership":[],"params":["&mut root::dep::C"],"reads":[],"ret":"void",'
      '"visibility":"pub","writes":[{"kind":"param","param":0,"path":[{"i":0,"k":"field"}]}]']),
    ("emit-foreign-call-writes-outside", ROOT_DEP,
     "import root::dep as d;\npub fn f(c: &mut d::C) writes() { d::setv(c, 1); }\n", "semantic_mismatch"),
    ("emit-foreign-absent", ROOT_DEP, "import root::dep as d;\npub fn f(x: d::Nope) -> i32 { return 1; }\n",
     "semantic_mismatch"),
    ("emit-foreign-item-absent", ROOT_DEP, "import root::dep::{Nope};\npub fn f(x: Nope) -> i32 { return 1; }\n",
     "semantic_mismatch"),
    ("emit-foreign-item-absent-unused", ROOT_DEP,
     "import root::dep::{Nope, C};\npub fn f(c: C) -> i32 { return c.v; }\n", ['"params":["root::dep::C"]']),
    ("emit-foreign-private-field", ROOT_DEP, "import root::dep as d;\npub fn f(c: d::C) -> i32 { return c.w.x; }\n",
     "semantic_mismatch"),
)


# J1 v2 phase 1 attaches DEP_INTERFACE to direct dependencies only: a direct
# dependency whose interface names a third module's class is outside the
# subset (E0002) whether or not the caller uses that item.
TWO_HOP_OTHER = "pub class X { pub v: i32, pub copy }\n"
TWO_HOP_DEP = "import root::other as o;\npub fn f(x: o::X) -> i32 { return x.v; }\npub fn g() -> i32 { return 1; }\n"
TWO_HOP = (
    ("emit-two-hop-used", "import root::dep as d;\npub fn h(x: i32) -> i32 { return d::g() + x; }\n"),
    ("emit-two-hop-unused", "import root::dep as d;\npub fn h(x: i32) -> i32 { return x; }\n"),
)


def _with_dep(bundle, module, sha, block, alias=None):
    expect = f"EXPECT_DEP {len(module)} 64\n{module}\n{sha}\n".encode("ascii")
    if bundle.count(expect) != 1:
        raise LexerFailure("outcome_mismatch", "dependency anchor is not unique")
    bundle = bundle.replace(expect, expect + f"DEP_INTERFACE {len(block)}\n".encode("ascii") + block + b"\n")
    if alias is None:
        return bundle
    header = b"CAPPU-INTERFACE-BUNDLE 1\n"
    return header + f"EXPECT_ALIAS {len(alias[0])} {len(alias[1])}\n{alias[0]}\n{alias[1]}\n".encode("ascii") \
        + bundle[len(header):]


# Mutations of the tag tables in aggregate-tagged-classes (§2.6 invariants).
TAG_CONTROLS = (
    ("tag-duplicate-value", '{"member":"some","name":"Some","tag_value":1}',
     '{"member":"some","name":"Some","tag_value":0}', "semantic_mismatch"),
    ("tag-value-out-of-range", '{"member":"some","name":"Some","tag_value":1}',
     '{"member":"some","name":"Some","tag_value":256}', "semantic_mismatch"),
    ("tag-unknown-member", '{"member":"some","name":"Some","tag_value":1}',
     '{"member":"other","name":"Some","tag_value":1}', "semantic_mismatch"),
    ("tag-missing-member", ',{"member":"some","name":"Some","tag_value":1}', '', "semantic_mismatch"),
    ("tag-partial-names", '{"member":"some","name":"Some","tag_value":1}',
     '{"member":"some","name":null,"tag_value":1}', "semantic_mismatch"),
    ("tag-repeated-name", '{"member":"some","name":"Some","tag_value":1}',
     '{"member":"some","name":"None","tag_value":1}', "semantic_mismatch"),
    ("tag-payload-not-union", '"payload":"payload"}', '"payload":"tag"}', "semantic_mismatch"),
    ("tag-malformed-value", '{"member":"some","name":"Some","tag_value":1}',
     '{"member":"some","name":"Some","tag_value":"1"}', "malformed_format"),
)

# B3a capability primitives (§2.2.1): private `unsafe extern fn` grant or
# discharge this module's concepts; the build binds them as linear-cap-v1
# exactly when a module declares some.
TRUSTED_SOURCE = (
    "pub linear concept Live {}\npub linear concept Used {}\npub class Ticket {}\n"
    "unsafe extern fn issue_raw() -> Ticket +Live +Used;\n"
    "unsafe extern fn burn(t: Ticket +Live ~Used) -> Ticket +Live;\n"
    "unsafe extern fn release_raw(ticket: Ticket ~Live);\n"
    "pub fn issue() -> Ticket +Live +Used { unsafe { return issue_raw(); } }\n"
    "pub fn spend(t: Ticket +Live ~Used) -> Ticket +Live { unsafe { return burn(t); } }\n"
    "pub fn release(ticket: Ticket ~Live) { unsafe { release_raw(ticket); } }\n")
TRUSTED_EXPECTED = (
    '"name":"release","ownership":[{"consumed":["root::main::Live"],"dest":null,"input_param":0,"input_path":[]}],'
    '"params":["root::main::Ticket ~root::main::Live"]',
    '"name":"spend","ownership":[{"consumed":["root::main::Used"],"dest":{"kind":"return","path":[]},'
    '"input_param":0,"input_path":[]}],"params":["root::main::Ticket +root::main::Live ~root::main::Used"]',
)
TRUSTED_PROBES = (
    ("trusted-primitives", TRUSTED_SOURCE, "linear-cap-v1", None),
    ("trusted-without-binding", TRUSTED_SOURCE, "none-v1", "semantic_mismatch"),
    ("binding-without-primitives", "pub fn f(x: i32) -> i32 { return x; }\n", "linear-cap-v1", "semantic_mismatch"),
)

# EMIT checks the module under its requested identity: the same source must be
# accepted or rejected as in a real project where every imported module exists.
PROJECT_PROBES = (
    ("project-unused-sibling-import", "caller",
     "import root::target as dep;\npub fn f() -> i32 { return 1; }\n", None),
    ("project-self-import", "caller",
     "import root::caller as me;\npub fn f() -> i32 { return 1; }\n", "semantic_mismatch"),
    ("project-nested-module", "lib::util",
     "import root::target as dep;\npub fn g(x: u8) -> u8 { return x; }\n", None),
)


def expected_exit(category):
    return 2 if category == "unsupported_feature" else 1


def _strict(text, context):
    raw = text.encode("utf-8")
    if not raw.endswith(b"\n") or raw.endswith(b"\n\n") or b"\r" in raw:
        raise LexerFailure("outcome_mismatch", f"{context}: report must be one LF-terminated line")

    def no_dup(pairs):
        keys = [key for key, _ in pairs]
        if len(set(keys)) != len(keys):
            raise LexerFailure("outcome_mismatch", f"{context}: duplicate report key")
        return dict(pairs)

    try:
        payload = json.loads(raw[:-1], object_pairs_hook=no_dup)
    except ValueError as error:
        raise LexerFailure("outcome_mismatch", f"{context}: malformed report: {error}") from error
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n"
    if canonical != text:
        raise LexerFailure("outcome_mismatch", f"{context}: report is not canonical compact JSON")
    return payload


def _run(recorder, binary, directory, name, bundle, exit_code):
    path = directory / f"{name}.bundle"
    path.write_bytes(bundle)
    text = recorder.run([binary, "interface", path], expected=exit_code, kind="decision_mismatch",
                        separate_stderr=True)
    return _strict(text, name)


def _expect_error(payload, category, context):
    if list(payload) != ERR_KEYS or payload["status"] != "error" or payload["category"] != category \
            or payload["code"] != CODES[category]:
        raise LexerFailure("outcome_mismatch", f"{context}: expected {category}, observed {payload}")


def accept(recorder, binary):
    root = recorder.directory / "stage0-interface"
    root.mkdir()
    emitted = {}
    records = []
    for case in fixtures():
        cid = case["id"]
        expected = case["expected"]
        bundle = build_bundle(case["mode"], case["context"], source=case.get("source"),
                              cappui=case.get("cappui"), check=case.get("check"))
        if cid in STAGE0_AHEAD:
            payload = _run(recorder, binary, root, cid, bundle, 0)
            fmt = json.loads(payload.get("cappui", "null\n").split("\n")[0] or "null")
            if payload.get("status") != "ok" or not isinstance(fmt, dict) or fmt.get("format") != STAGE0_AHEAD[cid]:
                raise LexerFailure("outcome_mismatch", f"{cid}: Stage 0 should emit format {STAGE0_AHEAD[cid]}: {payload}")
            context = {**case["context"], "source_sha256": payload["source_sha256"]}
            back = _run(recorder, binary, root, f"{cid}-roundtrip",
                        build_bundle("check", context, cappui=payload["cappui"], check=payload["check"]), 0)
            if back.get("canonical_cappui") != payload["cappui"]:
                raise LexerFailure("outcome_mismatch", f"{cid}: Stage 0 round trip differs: {back}")
            records.append({"id": cid, "status": "passed", "stage0": "ahead-of-shared-fixture"})
            continue
        exit_code = 0 if expected["status"] == "ok" else expected_exit(expected["category"])
        payload = _run(recorder, binary, root, cid, bundle, exit_code)
        if expected["status"] != "ok":
            _expect_error(payload, expected["category"], cid)
        elif case["mode"] == "emit":
            if list(payload) != EMIT_OK_KEYS or payload["status"] != "ok" or payload["mode"] != "emit" \
                    or payload["cappui"] != expected["cappui"] or payload["check"] != expected["cappui_check"] \
                    or payload["interface_sha256"] != expected["interface_sha256"] \
                    or payload["source_sha256"] != expected["source_sha256"] \
                    or payload["exports"] != expected["exports"] or payload["deps"] != expected["deps"]:
                raise LexerFailure("outcome_mismatch", f"{cid}: Stage 0 emitted bytes differ from the goldens")
            reference_validate_emitted(payload["cappui"].encode("utf-8"), payload["check"].encode("utf-8"),
                                       case["context"], case["source"].encode("utf-8"))
            emitted[cid] = payload
            # Read the emitted interface back through Stage 0 MODE CHECK.
            context = {**case["context"], "source_sha256": payload["source_sha256"]}
            back = _run(recorder, binary, root, f"{cid}-roundtrip",
                        build_bundle("check", context, cappui=payload["cappui"], check=payload["check"]), 0)
            if list(back) != CHECK_OK_KEYS or back["canonical_cappui"] != payload["cappui"] \
                    or back["interface_sha256"] != payload["interface_sha256"]:
                raise LexerFailure("outcome_mismatch", f"{cid}: Stage 0 round trip differs: {back}")
        else:
            if list(payload) != CHECK_OK_KEYS or payload["canonical_cappui"] != expected["cappui"] \
                    or payload["interface_sha256"] != expected["interface_sha256"]:
                raise LexerFailure("outcome_mismatch", f"{cid}: Stage 0 check payload differs: {payload}")
        peer = case.get("same_interface_as")
        if peer is not None and emitted[peer]["cappui"] != payload["cappui"]:
            raise LexerFailure("outcome_mismatch", f"{cid}: interface differs from {peer}")
        stale_peer = case.get("different_source_sha_from")
        if stale_peer is not None:
            old = emitted[stale_peer]
            context = {**case["context"], "source_sha256": payload["source_sha256"]}
            stale = _run(recorder, binary, root, f"{cid}-stale",
                         build_bundle("check", context, cappui=old["cappui"], check=old["check"]), 1)
            _expect_error(stale, "provenance_mismatch", f"{cid}-stale")
        records.append({"id": cid, "status": "passed", "stage0": payload.get("status")})

    c1300 = next(case for case in fixtures() if case["id"] == "C1300")
    valid = c1300["expected"]["cappui"].encode("utf-8")
    context = {**c1300["context"], "source_sha256": c1300["expected"]["source_sha256"]}
    controls = (
        ("corrupt-bundle-control", b"CAPPU-INTERFACE-BUNDLE 99\nEND\n"),
        ("bom-cappui-control", build_bundle("check", context, cappui=b"\xef\xbb\xbf" + valid, check=None)),
        ("crlf-cappui-control", build_bundle("check", context, cappui=valid.replace(b"\n", b"\r\n"), check=None)),
    )
    for name, bundle in controls:
        _expect_error(_run(recorder, binary, root, name, bundle, 1), "malformed_format", name)
    for name, source, category, overrides in PROBES:
        bundle = build_bundle("emit", {**c1300["context"], **overrides}, source=source)
        _expect_error(_run(recorder, binary, root, name, bundle, expected_exit(category)), category, name)
    aggregate = {}
    for name, fmt, source in AGGREGATE_PROBES:
        payload = _run(recorder, binary, root, name, build_bundle("emit", c1300["context"], source=source), 0)
        lines = payload.get("cappui", "").split("\n")
        if payload.get("status") != "ok" or json.loads(lines[0])["format"] != fmt:
            raise LexerFailure("outcome_mismatch", f"{name}: expected a format {fmt} interface: {payload}")
        context = {**c1300["context"], "source_sha256": payload["source_sha256"]}
        back = _run(recorder, binary, root, f"{name}-roundtrip",
                    build_bundle("check", context, cappui=payload["cappui"], check=payload["check"]), 0)
        if back.get("canonical_cappui") != payload["cappui"] or back.get("interface_sha256") != payload["interface_sha256"]:
            raise LexerFailure("outcome_mismatch", f"{name}: Stage 0 v2 round trip differs: {back}")
        aggregate[name] = (payload, context)
    written = aggregate["aggregate-write-domains"][0]["cappui"]
    if not all(written.count(part) == 1 for part in WRITE_EXPECTED):
        raise LexerFailure("outcome_mismatch", f"aggregate-write-domains: expected canonical write domains: {written}")
    leaves = aggregate["aggregate-leaf-borrows"][0]["cappui"]
    if not all(leaves.count(part) == 1 for part in LEAF_EXPECTED):
        raise LexerFailure("outcome_mismatch", f"aggregate-leaf-borrows: expected per-leaf borrow sources: {leaves}")
    payload, context = aggregate["aggregate-records"]
    for name, old, new, category in V2_CONTROLS:
        if old is None:
            lines = payload["cappui"].split("\n")
            mutated = "\n".join([lines[0], lines[3], lines[1], lines[2], *lines[4:]])
        else:
            if payload["cappui"].count(old) != 1:
                raise LexerFailure("outcome_mismatch", f"{name}: control anchor is not unique")
            mutated = payload["cappui"].replace(old, new)
        bundle = build_bundle("check", context, cappui=mutated, check=payload["check"])
        _expect_error(_run(recorder, binary, root, name, bundle, expected_exit(category)), category, name)
    payload, context = aggregate["aggregate-capabilities"]
    for name, old, new, category in CAPABILITY_CONTROLS:
        if old is None:
            lines = payload["cappui"].split("\n")
            mutated = "\n".join([lines[0], lines[2], lines[1], *lines[3:]])
        else:
            if payload["cappui"].count(old) != 1:
                raise LexerFailure("outcome_mismatch", f"{name}: control anchor is not unique")
            mutated = payload["cappui"].replace(old, new)
        bundle = build_bundle("check", context, cappui=mutated, check=payload["check"])
        _expect_error(_run(recorder, binary, root, name, bundle, expected_exit(category)), category, name)
    tagged = aggregate["aggregate-tagged-classes"]
    for (name, old, new, category), (payload, context) in [
        *((control, aggregate["aggregate-classes"]) for control in CLASS_CONTROLS),
        *((control, tagged) for control in TAG_CONTROLS),
        *((control, aggregate["aggregate-shared-references"]) for control in REFERENCE_CONTROLS),
        *((control, aggregate["aggregate-exclusive-references"]) for control in EXCLUSIVE_CONTROLS),
        *((control, aggregate["aggregate-leaf-borrows"]) for control in LEAF_CONTROLS),
        *((control, aggregate["aggregate-write-domains"]) for control in WRITE_CONTROLS),
        *((control, aggregate["aggregate-ownership"]) for control in OWNERSHIP_CONTROLS),
        *((control, aggregate["aggregate-variant-routes"]) for control in VARIANT_CONTROLS),
        *((control, aggregate["aggregate-destructors"]) for control in DESTRUCTOR_CONTROLS),
    ]:
        if payload["cappui"].count(old) != 1:
            raise LexerFailure("outcome_mismatch", f"{name}: control anchor is not unique")
        bundle = build_bundle("check", context, cappui=payload["cappui"].replace(old, new), check=payload["check"])
        _expect_error(_run(recorder, binary, root, name, bundle, expected_exit(category)), category, name)
    for name, source, trust, category in TRUSTED_PROBES:
        context = {**c1300["context"], "trust_binding": trust}
        payload = _run(recorder, binary, root, name, build_bundle("emit", context, source=source),
                       0 if category is None else expected_exit(category))
        if category is not None:
            _expect_error(payload, category, name)
            continue
        if payload.get("status") != "ok" or not all(part in payload["cappui"] for part in TRUSTED_EXPECTED):
            raise LexerFailure("outcome_mismatch", f"{name}: expected consuming summaries: {payload}")
        context = {**context, "source_sha256": payload["source_sha256"]}
        back = _run(recorder, binary, root, f"{name}-roundtrip",
                    build_bundle("check", context, cappui=payload["cappui"], check=payload["check"]), 0)
        if back.get("canonical_cappui") != payload["cappui"]:
            raise LexerFailure("outcome_mismatch", f"{name}: Stage 0 round trip differs: {back}")
        unbound = {**context, "trust_binding": "none-v1"}
        stale = _run(recorder, binary, root, f"{name}-unbound-check",
                     build_bundle("check", unbound, cappui=payload["cappui"], check=payload["check"]),
                     expected_exit("provenance_mismatch"))
        _expect_error(stale, "provenance_mismatch", f"{name}-unbound-check")
    for name, source, aliases, deps, category in ALIAS_PROBES:
        bundle = _alias_bundle(c1300["context"], source, aliases, deps)
        payload = _run(recorder, binary, root, name, bundle, 0 if category is None else expected_exit(category))
        if category is None:
            if payload.get("status") != "ok":
                raise LexerFailure("outcome_mismatch", f"{name}: expected an emitted interface: {payload}")
        else:
            _expect_error(payload, category, name)
    dep = {}
    for module, spec in (("root::dep", None), ("root::other", None), ("root::dep", "0.4.28")):
        context = {**c1300["context"], "module": module, **({"spec": spec} if spec else {})}
        payload = _run(recorder, binary, root, f"dep-{module.replace('::', '-')}-{spec or 'same'}",
                       build_bundle("emit", context, source=DEP_SOURCE), 0)
        dep[(module, spec)] = payload["cappui"].encode("utf-8")
    for name, placement, category in DEP_CONTROLS:
        block = {
            "identity": dep[("root::other", None)],
            "spec": dep[("root::dep", "0.4.28")],
            "corrupt": dep[("root::dep", None)].replace(b'"format":1', b'"format":01'),
            "unsupported": dep[("root::dep", None)].replace(b'"format":1', b'"format":9'),
        }.get(placement, dep[("root::dep", None)])
        bundle = _dep_bundle(c1300["context"], DEP_SOURCE.replace("g()", "f()"), "root::dep", block, placement)
        payload = _run(recorder, binary, root, name, bundle, 0 if category is None else expected_exit(category))
        if category is None:
            if payload.get("status") != "ok":
                raise LexerFailure("outcome_mismatch", f"{name}: expected an emitted interface: {payload}")
        else:
            _expect_error(payload, category, name)
    dep_context = {**c1300["context"], "module": "root::dep"}
    dep_block = _run(recorder, binary, root, "foreign-dep", build_bundle("emit", dep_context, source=FOREIGN_DEP),
                     0)["cappui"].encode("utf-8")
    main_context = {**c1300["context"], "deps": [{"module": "root::dep", "sha256": digest_bytes(dep_block)}]}
    main = _run(recorder, binary, root, "foreign-main", build_bundle("emit", main_context, source=FOREIGN_MAIN), 0)
    main_context = {**main_context, "source_sha256": main["source_sha256"]}
    for name, class_name, supplied, category in FOREIGN_CHECKS:
        bundle, cappui = _foreign_check(main_context, main, dep_block, class_name, supplied)
        payload = _run(recorder, binary, root, name, bundle, 0 if category is None else expected_exit(category))
        if category is None:
            if payload.get("canonical_cappui") != cappui:
                raise LexerFailure("outcome_mismatch", f"{name}: expected the interface read back: {payload}")
        else:
            _expect_error(payload, category, name)
    for name, (alias, package, module), source, expected, *edit in FOREIGN_EMITS:
        dep = _run(recorder, binary, root, f"{name}-dep",
                   build_bundle("emit", {**c1300["context"], "package": package, "module": module,
                                                  "trust_binding": "linear-cap-v1"}, source=EMIT_DEP), 0)
        block = dep["cappui"]
        for old, new in edit:
            if block.count(old) != 1:
                raise LexerFailure("outcome_mismatch", f"{name}: dependency edit anchor is not unique")
            block = block.replace(old, new)
        block = block.encode("utf-8")
        sha = digest_bytes(block)
        mapping = None if alias == "root" else (alias, package)
        context = {**c1300["context"], "deps": [{"module": module, "sha256": sha}]}
        category = expected if isinstance(expected, str) else None
        payload = _run(recorder, binary, root, name,
                       _with_dep(build_bundle("emit", context, source=source), module, sha, block, mapping),
                       0 if category is None else expected_exit(category))
        if category is not None:
            _expect_error(payload, category, name)
            continue
        if payload.get("status") != "ok" or not all(part in payload["cappui"] for part in expected):
            raise LexerFailure("outcome_mismatch", f"{name}: expected the dependency's classes: {payload}")
        context = {**context, "source_sha256": payload["source_sha256"]}
        back = _run(recorder, binary, root, f"{name}-roundtrip",
                    _with_dep(build_bundle("check", context, cappui=payload["cappui"], check=payload["check"]),
                              module, sha, block), 0)
        if back.get("canonical_cappui") != payload["cappui"]:
            raise LexerFailure("outcome_mismatch", f"{name}: round trip differs: {back}")
    other = _run(recorder, binary, root, "two-hop-other",
                 build_bundle("emit", {**c1300["context"], "module": "root::other"}, source=TWO_HOP_OTHER), 0)
    other_block = other["cappui"].encode("utf-8")
    other_sha = digest_bytes(other_block)
    dep = _run(recorder, binary, root, "two-hop-dep",
               _with_dep(build_bundle("emit", {**c1300["context"], "module": "root::dep",
                                               "deps": [{"module": "root::other", "sha256": other_sha}]},
                                      source=TWO_HOP_DEP), "root::other", other_sha, other_block), 0)
    dep_block = dep["cappui"].encode("utf-8")
    dep_sha = digest_bytes(dep_block)
    for name, source in TWO_HOP:
        context = {**c1300["context"], "deps": [{"module": "root::dep", "sha256": dep_sha}]}
        payload = _run(recorder, binary, root, name,
                       _with_dep(build_bundle("emit", context, source=source), "root::dep", dep_sha, dep_block),
                       expected_exit("unsupported_feature"))
        _expect_error(payload, "unsupported_feature", name)
    for name, path, source, category in PROJECT_PROBES:
        context = {**c1300["context"], "module": f"root::{path}"}
        payload = _run(recorder, binary, root, name, build_bundle("emit", context, source=source),
                       0 if category is None else expected_exit(category))
        if category is None:
            if payload.get("status") != "ok":
                raise LexerFailure("outcome_mismatch", f"{name}: expected an emitted interface: {payload}")
        else:
            _expect_error(payload, category, name)
        project = root / f"{name}-project"
        file = path.replace("::", "_") + ".cappu"
        (project).mkdir()
        (project / file).write_text(source, encoding="utf-8", newline="\n")
        (project / "target.cappu").write_text("pub fn stub() {}\n", encoding="utf-8", newline="\n")
        (project / "main.cappu").write_text("fn main() {}\n", encoding="utf-8", newline="\n")
        (project / "cappu.toml").write_text(
            f'[modules]\nmain = "main.cappu"\ntarget = "target.cappu"\n"{path}" = "{file}"\n',
            encoding="utf-8", newline="\n")
        recorder.run([binary, "check", project / "cappu.toml"], expected=0 if category is None else 1,
                     kind="decision_mismatch")
    return {"status": "passed", "cases": records, "controls": len(controls), "probes": len(PROBES),
            "aggregate_probes": len(AGGREGATE_PROBES), "v2_controls": len(V2_CONTROLS),
            "class_controls": len(CLASS_CONTROLS), "tag_controls": len(TAG_CONTROLS),
            "reference_controls": len(REFERENCE_CONTROLS), "exclusive_controls": len(EXCLUSIVE_CONTROLS),
            "leaf_controls": len(LEAF_CONTROLS),
            "write_controls": len(WRITE_CONTROLS),
            "capability_controls": len(CAPABILITY_CONTROLS), "ownership_controls": len(OWNERSHIP_CONTROLS),
            "variant_controls": len(VARIANT_CONTROLS), "trusted_probes": len(TRUSTED_PROBES),
            "destructor_controls": len(DESTRUCTOR_CONTROLS), "dependency_controls": len(DEP_CONTROLS),
            "alias_probes": len(ALIAS_PROBES), "foreign_checks": len(FOREIGN_CHECKS),
            "foreign_emits": len(FOREIGN_EMITS), "two_hop": len(TWO_HOP),
            "stage0_ahead": sorted(STAGE0_AHEAD),
            "project_probes": len(PROJECT_PROBES)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cappu", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--timeout", type=float, default=600)
    args = parser.parse_args(argv)
    if args.timeout <= 0:
        parser.error("--timeout must be positive")
    import verify

    def run(ctx):
        binary = args.cappu.resolve()
        if not binary.is_file():
            raise verify.Failure("tool_missing", "requires a stage 0 binary", incomplete=True)
        ctx.report["compiler_sha256"] = digest(binary)
        ctx.report["interface_manifest_sha256"] = digest(FIXTURES)
        ctx.report["stage0_interface"] = accept(ctx.recorder, binary)

    gate = verify.Gate("stage0-interface", run)
    directory = (args.output or ROOT / "build/interface-stage0" / uuid.uuid4().hex).resolve()
    try:
        report = verify.run_gates(directory, args.timeout, gates=(gate,), complete_acceptance=False)
    except (OSError, ValueError) as error:
        print(f"verification[incomplete]: {error}", file=sys.stderr)
        return 2
    print(f"Stage 0 interface verification {report['status']} (scoped): {directory / 'report.json'}")
    return {"passed": 0, "failed": 1, "incomplete": 2}[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
