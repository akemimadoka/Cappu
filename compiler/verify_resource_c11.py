"""Execute C11 emitted by Cappu's resource backend from the checked cleanup owner.

Every supported cleanup case is emitted by the natively built F0 driver, compiled
with the C compiler and run standalone with an empty PATH. Its observe events,
stdout and exit code must equal both the cleanup prior and the Stage 0 reference
run, including cases whose cleanup is guarded by runtime flags and cases that
issue and consume capability resources: the printed ledger must equal the
reference byte for byte. Finite-tagged classes clean only the payload member
their own tag selects, and a discarded expression result is cleaned whole by
the discard. A value-producing match moves its tail into the result before
the arm's own cleanup, also in operand positions where earlier operands stay
in flight across the arms, in loop conditions that run it every round and in
short-circuit right operands that run it only on their edge. An arm return
while earlier call arguments or constructor fields wait for their consumer
cleans each pending operand with its own evaluation frame (the C4700-C4716
in-flight priors), interleaved with the arm and function locals. An entry result
that holds a resource or a union, and a union needing cleanup outside a
tagged payload, stay outside this unit (stage 5, code 10) and are never
emitted.
"""
import argparse
import json
import os
import re
import shutil
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler import verify_c11
from compiler import verify_cleanup_ir as cleanup
from compiler import verify_inflight_values as inflight
from compiler import verify_resource_reference as reference
from compiler import verify_scalar_reference as protocol
from compiler.verify_lexer import COMPILER_MANIFEST, digest, position

DRIVER = ROOT / 'compiler/resource-driver/cappu.toml'
FIXTURES = cleanup.FIXTURES
# This unit: cleanup with and without runtime flags, and the capability ledger.
SUPPORTED = ('C900', 'C901', 'C902', 'C903', 'C904', 'C905', 'C906', 'C907', 'C908', 'C909', 'C910', 'C911',
             'C912', 'C916', 'C917', 'C918', 'C919', 'C920', 'C921', 'C922', 'C923', 'C924', 'C925',
             'C926', 'C927', 'C928', 'C929', 'C930', 'C931', 'C932',
             'C4600', 'C4601', 'C4602', 'C4603', 'C4604', 'C4605', 'C4606', 'C4607',
             'C4608', 'C4609', 'C4610', 'C4611', 'C4612', 'C4613', 'C4614', 'C4615',
             'C4616', 'C4617', 'C4618', 'C4619', 'C4620', 'C4621')
# Cleanup cases outside this unit; they must report 5/10 without output.
PENDING = ()
VM_CASES = ('C900', 'C905', 'C912', 'C921')
INFLIGHT_VM = ('C4703',)
# Static in-flight priors: (stage, code, byte offset) of the emitter's frontend
# failure. C4708 is the checker's live linear obligation at the prior's return;
# C4712's Copy projection leaves its temporary's residue to the arm's B12,
# outside this unit, where Stage 0 reports E0002 at the projection instead.
INFLIGHT_STATIC = {'C4708': (4, 2, 771), 'C4712': (4, 10, 744)}
# The driver exits 10 + stage on failure.
EMITTER_EXITS = (0, 11, 12, 13, 14, 15, 16)
EMPTY_LEDGER = dict(issued=[], consumed=[], capabilities_consumed=[], choices_used=0)
# Domain errors in expression shapes the fixtures do not cover; the expected
# position comes from the Stage 0 reference run, not from the emitter.
PRELUDE = ('extern fn observe(tag:usize);class Note{pub tag:usize,drop(&mut self){observe(self.tag);}}'
           'type P = {a:usize,b:usize};')
TRAP_PROBES = {
    'trap-parenthesized': 'fn main(){let n=Note{tag:1};let a:usize=1;let b:usize=0;observe((a+1)/b);}',
    'trap-projection': 'fn main(){let n=Note{tag:1};let p=P{a:1,b:0};observe(p.a/p.b);}',
    'trap-callee-local': 'fn f(x:usize)->usize{let k=Note{tag:x};return x*18446744073709551615;}fn main(){let n=Note{tag:1};observe(f(2));}',
    'trap-negate': 'fn main(){let n=Note{tag:1};let a:i32=-2147483647;let b=a-1;observe(5);let c=-b;}',
}
# A large Copy type that is declared but never used must not grow the
# cleanup stack: the receiver copy lives in a heap cell, not a cap_value local.
SCALE_PROBE = ('scale-receiver', 'extern fn observe(tag:usize);class Note{pub tag:usize,drop(&mut self){observe(self.tag);}}'
               'type Big0 = {a:u32};' + ''.join(f'type Big{i} = {{a:Big{i-1},b:Big{i-1}}};' for i in range(1, 21))
               + 'fn main(){let n=Note{tag:7};}')
# Flag mutations of generated C and the flagged cases whose observed cleanup
# they must change, derived from each prior's control flow:
# no-clear (moves leave the flag set) re-cleans a cell moved on the taken path;
# no-set (initialization leaves it clear) skips a cell still owned at cleanup.
# Declarations ("unsigned char cap_flagN=0;") are kept.
FLAG_MUTATIONS = {
    'no-clear': ((re.compile(r'(?<!unsigned char )(cap_flag[0-9]+)=0;'), r'\1=1;'),
                 ('C900', 'C902', 'C904', 'C909', 'C921', 'C923', 'C4607')),
    'no-set': ((re.compile(r'(cap_flag[0-9]+)=1;'), r'\1=0;'), ('C901', 'C902', 'C904', 'C908', 'C932', 'C4605', 'C4607')),
}
# C4605 moves the outer binding only on the inner arm not taken, so leaving
# the flag set is invisible; C4607 runs both the moving and the keeping path.
# C911 traps before the scope cleanup, so neither mutation is observable.
FLAG_SILENT = ('C911',)
# A void field has no C storage; the struct and its JSON printer must still
# compile under -Werror, and the program must match Stage 0.
VOID_PROBE = ('void-field', 'extern fn observe(tag:usize);class Note{pub tag:usize,drop(&mut self){observe(self.tag);}}'
              'type Marker = {a:void};fn unit(){}fn main(){let m=Marker{a:unit()};let n=Note{tag:7};}')
# Ledger probes, compared byte for byte with the Stage 0 run under the same
# bindings: capabilities declared out of name order (masks and JSON follow the
# sorted order), partial consumption returning the remaining capabilities,
# consumption order differing from issue order, resources moved through user
# functions and aggregate fields, and a unit host operation.
LEDGER_PRELUDE = ('extern fn observe(tag:usize);linear concept Zeta{}linear concept Alpha{}class Ticket{}'
                  'extern fn issue()->Ticket +Zeta +Alpha;extern fn spend(t:Ticket +Zeta ~Alpha)->Ticket +Zeta;'
                  'extern fn release(t:Ticket ~Zeta);')
LEDGER_BINDINGS = {'observe': 'observe', 'issue': 'issue', 'spend': 'consume', 'release': 'consume', 'tick': 'unit'}
LEDGER_PROBES = {
    'ledger-sorted-partial': 'fn main(){let a=issue();let b=issue();let c=spend(b);release(c);let d=spend(a);observe(3);release(d);}',
    'ledger-through-aggregate': ('type Pair = {t:Ticket +Zeta,n:usize};fn wrap(t:Ticket +Zeta)->Pair{return Pair{t:t,n:5};}'
                                 'fn main(){let p=wrap(spend(issue()));let q=spend(issue());release(q);observe(p.n);release(p.t);}'),
    'ledger-unit': 'extern fn tick();fn main(){tick();let a=spend(issue());tick();release(a);}',
}
# Ledger mutations of the generated C for ledger-sorted-partial; each must be
# observed: a dropped consume leaves an outstanding capability (E4003 at exit),
# and forwarding resource 0 instead of the consumed identity spends the wrong
# resource.
LEDGER_MUTATIONS = {
    'drop-consume': (re.compile(r'^cap_consume\(.*\);$', re.M), '(void)0;'),
    'forward-wrong': (re.compile(r'(\.id=)cap_v\[[0-9]+\]\.t[0-9]+\.id;'), r'\g<1>0;'),
}
# Finite-tagged payload probes: (source, prior observe events). Each must also
# equal the Stage 0 run. The class cleans the member selected by its own tag,
# including negative tags, aggregate members and a tagged class nested in
# another payload; Copy-only unions need no witness.
TAGGED_PRELUDE = ('extern fn observe(tag:usize);class Note{pub tag:usize,drop(&mut self){observe(self.tag);}}'
                  'type U = union {a:Note,b:usize};class V{priv tag:u8,priv payload:U,'
                  'invariant((self.tag==0&&active(self.payload.a))||(self.tag==1&&active(self.payload.b)))pub match{A:a,B:b}}'
                  'fn mk(c:bool)->V{if c{return V{tag:0,payload:U{a:Note{tag:5}}};}return V{tag:1,payload:U{b:9}};}')
NOTE = 'extern fn observe(tag:usize);class Note{pub tag:usize,drop(&mut self){observe(self.tag);}}'
TAGGED_PROBES = {
    'tagged-whole-a': (TAGGED_PRELUDE + 'fn main(){let v=mk(true);observe(7);}', [7, 5]),
    'tagged-whole-b': (TAGGED_PRELUDE + 'fn main(){let v=mk(false);observe(7);}', [7]),
    'tagged-moved-into-call': (TAGGED_PRELUDE + 'fn eat(v:V){observe(3);}fn main(){let v=mk(true);eat(v);observe(7);}', [3, 5, 7]),
    'tagged-struct-field': (TAGGED_PRELUDE + 'type W = {v:V,n:Note};fn main(){let w=W{v:mk(true),n:Note{tag:8}};observe(7);}', [7, 8, 5]),
    'tagged-reassign': (TAGGED_PRELUDE + 'fn main(){let mut v=mk(true);v=mk(false);observe(7);v=mk(true);observe(6);}', [5, 7, 6, 5]),
    'tagged-negative': (NOTE + 'type U = union {a:Note,b:usize};class V{priv tag:i32,priv payload:U,'
                        'invariant((self.tag==-1&&active(self.payload.a))||(self.tag==2&&active(self.payload.b)))pub match{A:a,B:b}}'
                        'fn main(){let v=V{tag:-1,payload:U{a:Note{tag:5}}};let w=V{tag:2,payload:U{b:3}};observe(7);}', [7, 5]),
    'tagged-aggregate-member': (NOTE + 'type Two = {x:Note,y:Note};type U = union {a:Two,b:Note};class V{priv tag:u8,priv payload:U,'
                                'invariant((self.tag==0&&active(self.payload.a))||(self.tag==1&&active(self.payload.b)))pub match{A:a,B:b}}'
                                'fn main(){let v=V{tag:0,payload:U{a:Two{x:Note{tag:1},y:Note{tag:2}}}};'
                                'let w=V{tag:1,payload:U{b:Note{tag:3}}};observe(7);}', [7, 3, 2, 1]),
    'tagged-nested': (TAGGED_PRELUDE + 'type O = union {v:V,n:usize};class W{priv tag:u8,priv payload:O,'
                      'invariant((self.tag==3&&active(self.payload.v))||(self.tag==4&&active(self.payload.n)))pub match{Inner:v,Num:n}}'
                      'fn main(){let w=W{tag:3,payload:O{v:mk(true)}};let x=W{tag:4,payload:O{n:1}};observe(7);}', [7, 5]),
    # Case values are typed constants of the tag's own type: the u32 / usize
    # high values below must neither warn under -Werror nor compare as signed.
    'tagged-usize-max': (NOTE + 'type U = union {a:Note,b:usize};class V{priv tag:usize,priv payload:U,'
                         'invariant((self.tag==18446744073709551615&&active(self.payload.a))||(self.tag==1&&active(self.payload.b)))pub match{A:a,B:b}}'
                         'fn main(){let v=V{tag:18446744073709551615,payload:U{a:Note{tag:5}}};observe(7);}', [7, 5]),
    'tagged-usize-high-inactive': (NOTE + 'type U = union {a:Note,b:usize};class V{priv tag:usize,priv payload:U,'
                                   'invariant((self.tag==9223372036854775808&&active(self.payload.a))||(self.tag==1&&active(self.payload.b)))pub match{A:a,B:b}}'
                                   'fn main(){let v=V{tag:1,payload:U{b:3}};observe(7);}', [7]),
    'tagged-u32-max': (NOTE + 'type U = union {a:Note,b:usize};class V{priv tag:u32,priv payload:U,'
                       'invariant((self.tag==4294967295&&active(self.payload.a))||(self.tag==0&&active(self.payload.b)))pub match{A:a,B:b}}'
                       'fn main(){let v=V{tag:4294967295,payload:U{a:Note{tag:5}}};let w=V{tag:0,payload:U{b:2}};observe(7);}', [7, 5]),
    'copy-union': ('extern fn observe(tag:usize);type U = union {x:usize,y:usize};fn main(){let u=U{y:4};observe(u.y);}', [4]),
}
# Statement match probes: (source, prior observe events), each also equal to
# the Stage 0 run. B12 cleans the residual before the arm body; the arm's B2
# cleans locals, then the binding. They cover a field read and a Copy payload
# through a binding, a nested match, negative i32 tags, and wildcard arms that
# cover several cases (the case variable).
TRIPLE_PRELUDE = (NOTE + 'type T = union {a:Note,b:Note,c:usize};class W{priv tag:u8,priv payload:T,'
                  'invariant((self.tag==0&&active(self.payload.a))||(self.tag==1&&active(self.payload.b))'
                  '||(self.tag==2&&active(self.payload.c)))pub match{A:a,B:b,C:c}}'
                  'fn mw(k:usize)->W{if k==0{return W{tag:0,payload:T{a:Note{tag:10}}};}'
                  'if k==1{return W{tag:1,payload:T{b:Note{tag:11}}};}return W{tag:2,payload:T{c:12}};}')
MATCH_PROBES = {
    'match-binding-field': (TAGGED_PRELUDE + 'fn main(){match mk(true){A(x)=>{observe(x.tag);},B(_)=>{}};observe(7);}', [5, 5, 7]),
    'match-copy-binding': (TAGGED_PRELUDE + 'fn main(){match mk(false){A(x)=>{observe(1);},B(k)=>{observe(k);}};observe(7);}', [9, 7]),
    'match-nested': (TAGGED_PRELUDE + 'fn main(){match mk(true){A(x)=>{match mk(false){A(y)=>{observe(1);},B(k)=>{observe(k);}};'
                     'observe(2);},B(_)=>{}};observe(7);}', [9, 2, 5, 7]),
    'match-negative': (NOTE + 'type U = union {a:Note,b:usize};class V{priv tag:i32,priv payload:U,'
                       'invariant((self.tag==-1&&active(self.payload.a))||(self.tag==2&&active(self.payload.b)))pub match{A:a,B:b}}'
                       'fn main(){let v=V{tag:-1,payload:U{a:Note{tag:5}}};let w=V{tag:2,payload:U{b:3}};'
                       'match w{A(x)=>{observe(1);},B(k)=>{observe(k);}};match v{A(x)=>{observe(2);},B(k)=>{observe(k);}};observe(7);}',
                       [3, 2, 5, 7]),
    'match-wildcard-cases': (TRIPLE_PRELUDE + 'fn main(){let a=mw(1);match a{A(x)=>{observe(1);},_=>{observe(2);}};'
                             'let b=mw(2);match b{A(x)=>{observe(3);},_=>{observe(4);}};'
                             'match mw(0){B(y)=>{observe(5);},_=>{observe(6);}};observe(7);}', [11, 2, 4, 10, 6, 7]),
}
# Discarded expression results: (source, prior observe events), each also
# equal to the Stage 0 run. The discarded Value has already left every checked
# cell, so the discard itself cleans the whole owner, before the statement's
# own B1 residue: a call result, `let _`, a projected member ahead of its
# temporary's remainder, aggregates in reverse field order, a moved local, a
# local's field, and a finite-tagged class by its own tag. Copy values clean
# nothing.
DISCARD_PRELUDE = (NOTE + 'type Pair = {a:Note,b:Note};type Box2 = {p:Pair,n:Note};type P = {x:usize,y:usize};'
                   'fn mkn(t:usize)->Note{return Note{tag:t};}fn mkp()->Pair{return Pair{a:Note{tag:1},b:Note{tag:2}};}'
                   'fn relay(n:Note)->Note{return n;}fn cp()->P{return P{x:1,y:2};}')
DISCARD_PROBES = {
    'discard-call': (DISCARD_PRELUDE + 'fn main(){mkn(1);observe(9);}', [1, 9]),
    'discard-binding': (DISCARD_PRELUDE + 'fn main(){let _=mkn(1);observe(9);}', [1, 9]),
    'discard-projection-residue': (DISCARD_PRELUDE + 'fn main(){Pair{a:Note{tag:1},b:Note{tag:2}}.a;observe(9);}', [1, 2, 9]),
    'discard-relay': (DISCARD_PRELUDE + 'fn main(){relay(Note{tag:1});observe(9);}', [1, 9]),
    'discard-aggregate': (DISCARD_PRELUDE + 'fn main(){mkp();observe(9);}', [2, 1, 9]),
    'discard-copy': (DISCARD_PRELUDE + 'fn main(){cp();let _=cp();observe(9);}', [9]),
    'discard-nested': (DISCARD_PRELUDE + 'fn main(){let k=Note{tag:7};mkn(1);let _=Box2{p:mkp(),n:mkn(3)};observe(9);}',
                       [1, 3, 2, 1, 9, 7]),
    'discard-moved-local': (DISCARD_PRELUDE + 'fn main(){let x=Note{tag:4};let _=x;observe(9);}', [4, 9]),
    'discard-local-field': (DISCARD_PRELUDE + 'fn main(){let b=Box2{p:mkp(),n:mkn(3)};b.p.b;observe(9);}', [2, 9, 3, 1]),
    'discard-tagged': (TAGGED_PRELUDE + 'fn main(){mk(true);mk(false);let _=mk(true);observe(9);}', [5, 5, 9]),
}
# Value-producing match probes: (source, prior observe events), each also
# equal to the Stage 0 run. Op 15 moves the arm's tail into the match result
# before B14 and the arm's B2; op 16 completes the match after B13. They cover
# both arms of a let, a place assignment, Copy results, a nested tail on the
# outer path, a non-falling tail whose inner arms return, a let inside an arm,
# a statement match beside a value match, and a loop reassigning its own
# operand.
VALUE_PRELUDE = (TAGGED_PRELUDE.replace('fn mk(c:bool)->V{if c{return V{tag:0,payload:U{a:Note{tag:5}}};}return V{tag:1,payload:U{b:9}};}',
                 'fn mkt(c:bool,t:usize)->V{if c{return V{tag:0,payload:U{a:Note{tag:t}}};}return V{tag:1,payload:U{b:t}};}')
                 + 'type Pair = {a:Note,b:Note};type Box = {n:Note,m:usize};')
VALUE_PROBES = {
    'value-let-bound': (VALUE_PRELUDE + 'fn main(){let x=match mkt(true,5){A(n)=>n,B(_)=>Note{tag:2}};observe(9);}', [9, 5]),
    'value-let-constructed': (VALUE_PRELUDE + 'fn main(){let x=match mkt(false,5){A(n)=>n,B(_)=>Note{tag:2}};observe(9);}', [9, 2]),
    'value-assign-place': (VALUE_PRELUDE + 'fn main(){let mut b=Box{n:Note{tag:1},m:0};'
                           'b.n=match mkt(false,7){A(n)=>n,B(k)=>Note{tag:k}};observe(9);}', [1, 9, 7]),
    'value-copy-results': (VALUE_PRELUDE + 'fn main(){let k:usize=match mkt(true,5){A(n)=>{observe(n.tag);1},B(b)=>b};observe(k);'
                           'let j=match mkt(false,7){A(n)=>{observe(n.tag);1},B(b)=>b};observe(j);}', [5, 5, 1, 7]),
    'value-nested-outer-path': (VALUE_PRELUDE + 'fn main(){let x=match mkt(true,1){A(n)=>match mkt(false,2){A(m)=>m,B(_)=>n},'
                                'B(_)=>Note{tag:3}};observe(9);}', [9, 1]),
    'value-diverging-tail': (VALUE_PRELUDE + 'fn g(c:bool)->usize{let x=match mkt(true,4){A(n)=>match mkt(c,5){A(m)=>{return 1;},'
                             'B(_)=>{return 2;}},B(_)=>Note{tag:3}};observe(x.tag);return 0;}fn main(){observe(g(true));observe(g(false));}',
                             [5, 4, 1, 4, 2]),
    'value-let-in-arm': (VALUE_PRELUDE + 'fn main(){let x=match mkt(true,1){A(n)=>{let y=match mkt(false,2){A(m)=>m,B(k)=>Note{tag:k}};'
                         'observe(7);n},B(_)=>Note{tag:3}};observe(9);}', [7, 2, 9, 1]),
    'value-beside-statement-match': (VALUE_PRELUDE + 'fn main(){match mkt(true,1){A(n)=>{observe(2);},B(_)=>{}};'
                                     'let x=match mkt(false,3){A(n)=>n,B(k)=>Note{tag:k}};observe(9);}', [2, 1, 9, 3]),
    'value-loop-assign': (VALUE_PRELUDE + 'fn main(){let mut i:usize=0;let mut q=Note{tag:1};'
                          'while i<2{q=match mkt(i==0,i+10){A(n)=>n,B(k)=>Note{tag:k}};i=i+1;}observe(9);}', [1, 10, 9, 11]),
}
# Operand positions (beyond C4608-C4615): a first argument whose other arm
# returns before the later argument exists, a Copy constructor field, an if
# condition inside a loop body, and a unary operand.
OPERAND_PRELUDE = (VALUE_PRELUDE + 'fn sink(a:Note,b:Note){observe(a.tag*10+b.tag);}'
                   'class Bomb{pub tag:usize,drop(&mut self){observe(self.tag);observe(1/(self.tag-7));}}type BP = {a:Note,b:Bomb};')
VALUE_PROBES.update({
    'operand-first-argument-return': (OPERAND_PRELUDE + 'fn g(c:bool){sink(match mkt(c,5){A(n)=>n,B(_)=>{return;}},Note{tag:1});'
                                      'observe(8);}fn main(){g(true);g(false);observe(9);}', [51, 1, 5, 8, 9]),
    'operand-box-field': (OPERAND_PRELUDE + 'fn main(){let b=Box{n:Note{tag:1},m:match mkt(true,5){A(n)=>n.tag,B(b)=>b}};observe(b.m);}',
                          [5, 5, 1]),
    'operand-condition-in-loop': (OPERAND_PRELUDE + 'fn main(){let mut i:usize=0;while i<2{'
                                  'if match mkt(i==0,i){A(n)=>n.tag==0,B(b)=>b==1}{observe(i+10);}i=i+1;}}', [0, 10, 11]),
    'operand-unary': (OPERAND_PRELUDE + 'fn main(){let b=!match mkt(true,5){A(n)=>n.tag==5,B(_)=>false};if b{observe(1);}observe(9);}',
                      [5, 9]),
})
# Conditional operand positions (beyond C4616-C4621): both edges of && and ||
# with an arm local, a loop condition that runs several rounds before an arm
# returns, || inside an if within a loop, and constant short circuits whose
# right match is never evaluated.
VALUE_PROBES.update({
    'operand-and-edges': (OPERAND_PRELUDE + 'fn f(c:bool,d:bool)->bool{return c&&match mkt(d,5){A(n)=>n.tag==5,'
                          'B(b)=>{let z=Note{tag:3};b==1}};}fn main(){if f(false,true){observe(1);}if f(true,true){observe(2);}'
                          'if f(true,false){observe(3);}observe(9);}', [5, 2, 3, 9]),
    'operand-or-edges': (OPERAND_PRELUDE + 'fn f(c:bool,d:bool)->bool{return c||match mkt(d,5){A(n)=>n.tag==5,'
                         'B(b)=>{let z=Note{tag:3};b==1}};}fn main(){if f(true,true){observe(1);}if f(false,true){observe(2);}'
                         'if f(false,false){observe(3);}observe(9);}', [1, 5, 2, 3, 9]),
    'operand-loop-condition-rounds-return': (OPERAND_PRELUDE + 'fn g(k:usize)->usize{let e=Note{tag:1};let mut i:usize=0;'
                                             'while match mkt(i<k,i+20){A(n)=>n.tag<30,B(_)=>{let z=Note{tag:3};return i;}}{i=i+1;}'
                                             'return 0;}fn main(){observe(g(2));}', [20, 21, 3, 1, 2]),
    'operand-or-in-loop': (OPERAND_PRELUDE + 'fn main(){let mut i:usize=0;while i<2{if i==0||match mkt(true,i+4){A(n)=>n.tag==5,'
                           'B(_)=>false}{observe(i+20);}i=i+1;}observe(9);}', [20, 5, 21, 9]),
    'operand-known-short-circuit': (OPERAND_PRELUDE + 'fn main(){let b=false&&match mkt(true,5){A(n)=>true,B(_)=>false};'
                                    'let d=true||match mkt(true,6){A(n)=>true,B(_)=>false};observe(9);}', [9]),
})
# In-flight operands beside existing storage: a conditionally moved local keeps
# its runtime flag and cleans after the pending argument; a field moved out of
# a local is pending on its own while the rest of the local stays; a return on
# the second round of a loop cleans only that round's pending argument.
VALUE_PROBES.update({
    'inflight-flagged-local': (OPERAND_PRELUDE + 'fn eat(n:Note){}fn g(c:bool)->usize{let x=Note{tag:1};if c{eat(x);}'
                               'sink(Note{tag:2},match mkt(false,3){A(n)=>n,B(_)=>{return 7;}});return 0;}'
                               'fn main(){observe(g(true));observe(g(false));}', [1, 2, 7, 2, 1, 7]),
    'inflight-projected-local': (OPERAND_PRELUDE + 'fn g()->usize{let p=Pair{a:Note{tag:1},b:Note{tag:2}};let k=Note{tag:3};'
                                 'sink(p.a,match mkt(false,4){A(n)=>n,B(_)=>{return 7;}});return 0;}fn main(){observe(g());}',
                                 [1, 3, 2, 7]),
    'inflight-loop-return': (OPERAND_PRELUDE + 'fn g()->usize{let mut i:usize=0;let k=Note{tag:9};while i<3{'
                             'sink(Note{tag:i+1},match mkt(i<1,5){A(n)=>n,B(_)=>{return 7;}});i=i+1;}return 0;}'
                             'fn main(){observe(g());}', [15, 5, 1, 2, 9, 7]),
})
# A match with no normal arm ends its path (B35): nothing after it is planned.
# Covered: after an argument in flight (with an arm local), as a whole let /
# return / assignment, as a Copy operand, after a constructor field in flight,
# inside an arm tail, in a nested block whose if still falls through, and in a
# loop body that never reaches its back edge (no unused head label).
NO_NORMAL_PRELUDE = OPERAND_PRELUDE + 'fn one(a:Note){observe(a.tag);}'
# Also on the in-flight prelude, as lane A described them on #181 (both paths
# each): a later argument that would issue a Ticket never runs, so the ledger
# stays empty; a constructor initialised out of declaration order (c, a, then
# b) cleans its completed fields in reverse completion order and never runs
# the unfinished object's destructor.


def no_normal_inflight_cases():
    base = inflight.fixtures()[0]['source']
    prelude = base[:base.index('fn take(')]
    bindings = {'observe': 'observe', 'issue': 'issue', 'release': 'consume'}
    cases = []
    for c, events, value in (('true', [3, 2, 1], 7), ('false', [4, 2, 1], 8)):
        cases.append((f'no-normal-later-issue-{c}', 'fn take3(a:Note,n:usize,t:Ticket ~Live)->usize{release(t);return n;}'
                      'fn f()->usize{let outer=note(1);return take3(note(2),match choose(' + c + '){A(_)=>{let inner=note(3);'
                      'return 7;},B(_)=>{let other=note(4);return 8;}},issue());}fn main()->usize{return f();}', events, value))
    for c, events, value in (('true', [4, 2, 3, 1], 7), ('false', [5, 2, 3, 1], 8)):
        cases.append((f'no-normal-partial-construct-{c}', 'fn f()->usize{let outer=note(1);let r=R{c:note(3),a:note(2),'
                      'b:match choose(' + c + '){A(_)=>{let x=note(4);return 7;},B(_)=>{let y=note(5);return 8;}}};return 0;}'
                      'fn main()->usize{return f();}', events, value))
    return [dict(id=name, source=prelude + body, bindings=bindings, events=events,
                 expected=dict(status='returned', value=value, issued=[], consumed=[], capabilities_consumed=[], choices_used=0))
            for name, body, events, value in cases]



NO_NORMAL = 'match mkt(c,3){A(n)=>{return n.tag;},B(_)=>{return 5;}}'
NO_NORMAL_MAIN = 'fn main(){observe(g(true));observe(g(false));}'
VALUE_PROBES.update({
    'no-normal-after-inflight': (NO_NORMAL_PRELUDE + 'fn g(c:bool)->usize{let k=Note{tag:1};sink(Note{tag:2},match mkt(c,3){'
                                 'A(n)=>{let j=Note{tag:4};return n.tag;},B(_)=>{return 5;}});observe(8);return 0;}' + NO_NORMAL_MAIN,
                                 [4, 3, 2, 1, 3, 2, 1, 5]),
    'no-normal-whole-let': (NO_NORMAL_PRELUDE + 'fn g(c:bool)->usize{let k=Note{tag:1};let y:Note=' + NO_NORMAL + ';observe(8);return 0;}'
                            + NO_NORMAL_MAIN, [3, 1, 3, 1, 5]),
    'no-normal-whole-return': (NO_NORMAL_PRELUDE + 'fn g(c:bool)->usize{let k=Note{tag:1};return ' + NO_NORMAL + ';}' + NO_NORMAL_MAIN,
                               [3, 1, 3, 1, 5]),
    'no-normal-whole-assign': (NO_NORMAL_PRELUDE + 'fn g(c:bool)->usize{let mut q=Note{tag:1};q=' + NO_NORMAL + ';observe(8);return 0;}'
                               + NO_NORMAL_MAIN, [3, 1, 3, 1, 5]),
    'no-normal-copy-operand': (NO_NORMAL_PRELUDE + 'fn g(c:bool)->usize{let k=Note{tag:1};let s:usize=2+' + NO_NORMAL + ';observe(s);return 0;}'
                               + NO_NORMAL_MAIN, [3, 1, 3, 1, 5]),
    'no-normal-after-inflight-field': (NO_NORMAL_PRELUDE + 'fn g(c:bool)->usize{let k=Note{tag:1};let b=Box{n:Note{tag:2},m:' + NO_NORMAL
                                       + '};observe(8);return 0;}' + NO_NORMAL_MAIN, [3, 2, 1, 3, 2, 1, 5]),
    'no-normal-arm-tail': (NO_NORMAL_PRELUDE + 'fn g(c:bool)->usize{let x=match mkt(true,4){A(n)=>Note{tag:n.tag+match mkt(c,5){'
                           'A(m)=>{return m.tag;},B(_)=>{return 2;}}},B(_)=>Note{tag:3}};observe(x.tag);return 0;}' + NO_NORMAL_MAIN,
                           [5, 4, 5, 4, 2]),
    'no-normal-nested-block': (NO_NORMAL_PRELUDE + 'fn g(c:bool)->usize{let k=Note{tag:1};if c{one(' + NO_NORMAL + ');observe(8);}'
                               'observe(9);return 0;}' + NO_NORMAL_MAIN, [3, 1, 3, 9, 1, 0]),
    'no-normal-loop-body': (NO_NORMAL_PRELUDE + 'fn g(c:bool)->usize{let k=Note{tag:1};let mut i:usize=0;while i<3{'
                            'one(match mkt(i==1,3){A(n)=>{return n.tag;},B(_)=>{return 5+i;}});i=i+1;}return 0;}' + NO_NORMAL_MAIN,
                            [1, 5, 1, 5]),
})
# B36: the same match as an if / while condition and as an && / || / !
# operand. A right operand that never completes leaves only the short-circuit
# edge; a loop passes its head once and never reaches its body.
VALUE_PROBES.update({
    'no-normal-if-condition': (NO_NORMAL_PRELUDE + 'fn g(c:bool)->usize{let k=Note{tag:1};if ' + NO_NORMAL
                               + '{observe(8);}else{observe(9);}observe(7);return 0;}' + NO_NORMAL_MAIN, [3, 1, 3, 1, 5]),
    'no-normal-while-condition': (NO_NORMAL_PRELUDE + 'fn g(c:bool)->usize{let k=Note{tag:1};while ' + NO_NORMAL
                                  + '{observe(8);}observe(7);return 0;}' + NO_NORMAL_MAIN, [3, 1, 3, 1, 5]),
    'no-normal-not-condition': (NO_NORMAL_PRELUDE + 'fn g(c:bool)->usize{let k=Note{tag:1};if !' + NO_NORMAL
                                + '{observe(8);}observe(7);return 0;}' + NO_NORMAL_MAIN, [3, 1, 3, 1, 5]),
    'no-normal-and-left': (NO_NORMAL_PRELUDE + 'fn g(c:bool)->usize{let k=Note{tag:1};if ' + NO_NORMAL
                           + '&&c{observe(8);}observe(7);return 0;}' + NO_NORMAL_MAIN, [3, 1, 3, 1, 5]),
    'no-normal-and-right': (NO_NORMAL_PRELUDE + 'fn g(c:bool)->usize{let k=Note{tag:1};if c&&' + NO_NORMAL
                            + '{observe(8);}observe(7);return 0;}' + NO_NORMAL_MAIN, [3, 1, 3, 7, 1, 0]),
    'no-normal-or-right': (NO_NORMAL_PRELUDE + 'fn g(c:bool)->usize{let k=Note{tag:1};if c||' + NO_NORMAL
                           + '{observe(8);}observe(7);return 0;}' + NO_NORMAL_MAIN, [8, 7, 1, 0, 1, 5]),
    'no-normal-and-value': (NO_NORMAL_PRELUDE + 'fn g(c:bool)->usize{let k=Note{tag:1};let b:bool=c&&' + NO_NORMAL
                            + ';observe(7);if b{observe(8);}return 0;}' + NO_NORMAL_MAIN, [3, 1, 3, 7, 1, 0]),
    'no-normal-not-value': (NO_NORMAL_PRELUDE + 'fn g(c:bool)->usize{let k=Note{tag:1};let b:bool=!' + NO_NORMAL
                            + ';observe(7);return 0;}' + NO_NORMAL_MAIN, [3, 1, 3, 1, 5]),
    'no-normal-loop-or-right': (NO_NORMAL_PRELUDE + 'fn g(c:bool)->usize{let k=Note{tag:1};let mut i:usize=0;'
                                'while i<2||match mkt(c,3){A(n)=>{return n.tag;},B(_)=>{return 5;}}{observe(i);i=i+1;}return 0;}'
                                + NO_NORMAL_MAIN, [0, 1, 3, 1, 3, 0, 1, 1, 5]),
})
# A tag test refines each edge of the condition it is part of, and an operand
# that never completes normally adds no state to an edge (B36): after
# `v.tag==0||m` with such an m only the left operand reaches the true edge, so
# member a is proven there. Covered: || then, && else, ! over ||, while over ||
# and over ! / &&, a refined operand inside && beside a second object, and a
# right operand (c&&m) whose false edge proves member b on else. Each call
# takes the left edge, then m's returning arms A and B.
#
# Stage 0 refines a compound condition only when no operand has effects
# (bootstrap/union.md), so it rejects every compound source here with E3013:
# a pinned reference difference. The prior is instead the Stage 0 run of an
# equivalent nested-if source, which the generated program must equal.
REFINED_MAIN = 'fn main(){observe(g(true,true));observe(g(true,false));observe(g(false,false));}'


def refined(body):
    return NO_NORMAL_PRELUDE + 'fn g(c:bool,d:bool)->usize{' + body + '}' + REFINED_MAIN


REFINED_PROBES = {
    'refined-or-then': (refined('let v=mkt(d,6);if v.tag==0||' + NO_NORMAL + '{observe(v.payload.a.tag);}return 0;'),
                        refined('let v=mkt(d,6);if v.tag==0{observe(v.payload.a.tag);}else{' + NO_NORMAL + ';}return 0;'),
                        [6, 6, 0, 3, 3, 5]),
    'refined-and-else': (refined('let v=mkt(d,6);if v.tag!=0&&' + NO_NORMAL + '{observe(1);}else{observe(v.payload.a.tag);}return 0;'),
                         refined('let v=mkt(d,6);if v.tag!=0{' + NO_NORMAL + ';}else{observe(v.payload.a.tag);}return 0;'),
                         [6, 6, 0, 3, 3, 5]),
    'refined-not-or': (refined('let v=mkt(d,6);if !(v.tag==0||' + NO_NORMAL + '){observe(1);}else{observe(v.payload.a.tag);}return 0;'),
                       refined('let v=mkt(d,6);if v.tag==0{observe(v.payload.a.tag);}else{' + NO_NORMAL + ';}return 0;'),
                       [6, 6, 0, 3, 3, 5]),
    'refined-while-or': (refined('let mut v=mkt(d,6);while v.tag==0||' + NO_NORMAL + '{observe(v.payload.a.tag);v=mkt(false,7);}return 0;'),
                         refined('let mut v=mkt(d,6);while v.tag==0{observe(v.payload.a.tag);v=mkt(false,7);}' + NO_NORMAL + ';return 0;'),
                         [6, 6, 3, 3, 3, 3, 5]),
    'refined-while-not-and': (refined('let mut v=mkt(d,4);while !(v.tag!=0&&' + NO_NORMAL + '){observe(v.payload.a.tag);v=mkt(false,7);}'
                                      'return 0;'),
                              refined('let mut v=mkt(d,4);while v.tag==0{observe(v.payload.a.tag);v=mkt(false,7);}' + NO_NORMAL
                                      + ';return 0;'),
                              [4, 4, 3, 3, 3, 3, 5]),
    'refined-nested-and': (refined('let v=mkt(d,6);let w=mkt(false,8);if (v.tag==0||' + NO_NORMAL + ')&&w.tag==1{'
                                   'observe(v.payload.a.tag+w.payload.b);}return 0;'),
                           refined('let v=mkt(d,6);let w=mkt(false,8);if v.tag==0{if w.tag==1{observe(v.payload.a.tag+w.payload.b);}}'
                                   'else{' + NO_NORMAL + ';}return 0;'),
                           [14, 6, 0, 3, 3, 5]),
    'refined-or-and-both': (refined('let v=mkt(d,6);if v.tag==0||(c&&' + NO_NORMAL + '){observe(v.payload.a.tag);}'
                                    'else{observe(v.payload.b+1);}return 0;'),
                            refined('let v=mkt(d,6);if v.tag==0{observe(v.payload.a.tag);}else{if c{' + NO_NORMAL + ';}'
                                    'else{observe(v.payload.b+1);}}return 0;'),
                            [6, 6, 0, 3, 3, 7, 0]),
}
# The left operand's false edge does not prove member a: both implementations
# reject the read on the true edge.
REFINED_WRONG = ('refined-wrong-member', refined('let v=mkt(d,6);if v.tag==1||' + NO_NORMAL + '{observe(v.payload.a.tag);}return 0;'),
                 'v.payload.a.tag')
# Traps inside value-producing matches, with the events before the Trap; no
# cleanup runs afterwards. A Trap in an arm's tail stops before the result
# reservation (no arm local, binding or outer local is cleaned); a destructor
# Trap while B14 cleans the tail's residue, or while B2 cleans an arm local,
# stops the remaining cleanup; a Trap in an operand match's arm leaves the
# earlier argument in flight uncleaned; a destructor Trap at a loop-condition
# arm's exit stops before the loop body and the function locals.
VALUE_TRAPS = {
    'trap-value-arm-tail': (VALUE_PRELUDE + 'fn main(){let k=Note{tag:1};let x:usize=match mkt(true,2){'
                            'A(n)=>{let j=Note{tag:3};observe(4);n.tag/(n.tag-2)},B(b)=>b};observe(x);}', ['4']),
    'trap-value-b14-residue': (OPERAND_PRELUDE + 'fn main(){let k=Note{tag:1};let x=match mkt(false,5){A(n)=>n,'
                               'B(_)=>{let j=Note{tag:3};BP{a:Note{tag:4},b:Bomb{tag:7}}.a}};observe(9);}', ['7']),
    'trap-value-b2-arm-local': (OPERAND_PRELUDE + 'fn main(){let k=Note{tag:1};let x=match mkt(true,5){'
                                'A(n)=>{let i=Note{tag:3};let j=Bomb{tag:7};n},B(_)=>Note{tag:2}};observe(9);}', ['7']),
    'trap-operand-inflight': (OPERAND_PRELUDE + 'fn main(){sink(Note{tag:1},match mkt(true,2){'
                              'A(n)=>{observe(4);Note{tag:n.tag/(n.tag-2)}},B(_)=>Note{tag:3}});observe(9);}', ['4']),
    'trap-loop-condition-arm-local': (OPERAND_PRELUDE + 'fn main(){let k=Note{tag:1};let mut i:usize=0;while match mkt(true,7){'
                                      'A(n)=>{let b=Bomb{tag:n.tag};i<1},B(_)=>false}{i=i+1;}observe(9);}', ['7']),
}
# A discarded bare union needing cleanup has no active-member witness: the
# emitter reports it at the union Value, outside this unit.
DISCARD_UNION = ('discard-bare-union', NOTE + 'type U = union {a:Note,b:usize};fn main(){U{a:Note{tag:1}};observe(9);}', 'U{a:Note{tag:1}}')
# A tag that selects no case reaches the invariant trap (E4003 at the match
# keyword) before any arm runs.
MATCH_MUTATION = ('match-binding-field', re.compile(r'(if\(cap_v\[[0-9]+\]\.t[0-9]+\.f[0-9]+==UINT8_C\()[0-9]+\)'), r'\g<1>7)', [])
# Tag dispatch is load-bearing: testing the other tag value skips the active
# member's cleanup in tagged-whole-a.
TAG_MUTATION = ('tagged-whole-a', re.compile(r'(if\(\(\*cap_o\)\.f[0-9]+==UINT8_C\()0\)'), r'\g<1>1)', [7])
# Stage 0 distinguishes opaque resource handles from empty records and
# ordinary classes with a destructor. The markers are in the original source.
HANDLE_REFUSALS = (
    ('handle-constructor', 'class H{}fn main()->i32{let a=H{};return 1;}', 'H{};', 'E1003'),
    ('handle-nested', 'class H{}type R={h:H};fn main(){let r=R{h:H{}};}', 'H{}}', 'E1003'),
    ('handle-copy', 'class H{pub copy}fn main(){}', 'H{', 'E0002'),
    ('handle-hidden-copy', 'class H{copy}fn main(){}', 'H{', 'E0002'),
    ('handle-cold', 'class H{}fn f(){let h=H{};}fn main(){}', 'H{};', 'E1003'),
    ('handle-in-generic', 'class H{}fn id<T>(x:T)->T{return x;}fn main(){let h=id::<H>(H{});}', 'H{})', 'E1003'),
    ('handle-in-definition', 'class H{}fn f<T>(x:T)->T{let h=H{};return x;}fn main(){}', 'H{};', 'E1003'),
)
HANDLE_CONTROLS = (
    ('handle-destructor', 'class H{drop(&mut self){}}fn main()->i32{let h=H{};return 1;}', 1),
    ('handle-parameter', 'class H{}fn f(x:H)->H{return x;}fn main()->i32{return 2;}', 2),
    ('empty-record', 'type R={};fn main()->i32{let r=R{};let t=r;return 3;}', 3),
    ('copy-fields', 'class H{pub copy,v:i32}fn main()->i32{let a=H{v:2};let b=a;return a.v+b.v;}', 4),
)
# A union needing cleanup that is not a tagged payload has no active-member
# witness, even when no value of it is created.
UNION_SCOPE = ('bare-union-field', NOTE + 'type U = union {a:Note,b:usize};type S = {u:U};fn main(){observe(7);}')
# The ledger checks a normal exit only; a resource held by the entry result
# is outside this unit.
LEDGER_HELD = ('ledger-held-entry', 'fn main()->Ticket +Zeta{return spend(issue());}')
OWNER_CONTROL = ('import compiler::c11_resource as c;import compiler::resource_plan as plan;'
                 'fn bad(p:plan::Program){let _=c::emit(&p);}fn main(){}')


def require(condition, message):
    if not condition:
        raise verify_c11.C11Failure('outcome_mismatch', message)


def expectations():
    """Expected outcomes of the supported cases, keyed by case ID."""
    execution = {c['id']: c for c in reference.fixtures('execution')}
    expected = {}
    for case_id in SUPPORTED:
        if case_id in execution:
            expected[case_id] = execution[case_id]['expected']
        else:
            expected[case_id] = dict(status='returned', value=None, **EMPTY_LEDGER)
    return expected


def driver_outcome(text):
    value = protocol.decode(text)
    require(type(value) is dict and value.get('status') == 'returned', f'emitter did not return: {text}')
    return value['value']


def accept(recorder, compiler, cc, result):
    result.update(status='incomplete', resource_codegen_verified=False, cases=[], controls=[])
    cases, rejected = cleanup.fixtures()
    expected = expectations()
    ids = {c['id'] for c in cases}
    require(set(SUPPORTED) | set(PENDING) == ids and not set(SUPPORTED) & set(PENDING),
            'cleanup cases must be supported or pending')
    execution = {c['id']: c for c in reference.fixtures('execution')}
    require(any(c['flags'] for c in cases if c['id'] in SUPPORTED), 'no supported case exercises runtime flags')
    root = recorder.directory / 'resource-c11'
    root.mkdir()
    isolated = root / 'standalone'
    isolated.mkdir()
    suffix = '.exe' if os.name == 'nt' else ''
    emitter = root / ('emitter' + suffix)
    recorder.run([compiler, 'build', DRIVER, '-o', emitter, '--cc', cc], kind='native_build_failure')
    copied = isolated / emitter.name
    shutil.copy2(emitter, copied)
    result.update(emitter_sha256=digest(copied), emitter_c_sha256=digest(emitter.with_suffix('.c')))
    native_env = {**os.environ, 'PATH': ''}

    def emit(name, source, modes=('native',), bindings=None):
        folder = root / name
        folder.mkdir()
        payload = folder / 'input.bin'
        grants = None
        if bindings is not None:
            ops = dict(observe=4, issue=1, consume=2, unit=3)
            grants = [(i, ops[bindings[n]]) for i, n in enumerate(cleanup.function_names(source)) if n in bindings]
        payload.write_bytes(cleanup.encode(source, grants))
        (folder / 'input.cappu').write_bytes(source.encode('utf-8'))
        outcomes, targets = [], []
        for mode in modes:
            target = folder / (mode + '.c')
            command = [compiler, 'run', DRIVER] if mode == 'vm' else [copied]
            text = recorder.run([*command, '--input', payload, '--output', target, '--fuel', '500000000'],
                                expected=EMITTER_EXITS, cwd=isolated, env=native_env if mode == 'native' else None)
            outcomes.append(driver_outcome(text))
            targets.append(target)
        require(all(protocol.exact(o, outcomes[0]) for o in outcomes), f'{name}: VM/native emitter outcomes differ')
        if outcomes[0]['stage'] == 0:
            require(all(t.read_bytes() == targets[0].read_bytes() for t in targets), f'{name}: VM/native generated C differs')
        else:
            require(not any(t.exists() for t in targets), f'{name}: failed emitter wrote output')
        return folder, outcomes[0], targets[-1]

    def execute(name, folder, target, source, bindings, reference_input=None):
        binary = folder / ('program' + suffix)
        recorder.run([cc, '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror', target, '-o', binary],
                     kind='generated_c_build_failure')
        standalone = isolated / (name + suffix)
        shutil.copy2(binary, standalone)
        generated = recorder.run([standalone], expected=(0, 3), separate_stderr=True, cwd=isolated, env=native_env,
                                 kind='generated_execution_failure')
        generated_code = recorder.commands[-1]['exit']
        # Raw bytes: a text-mode read would hide CRLF translation by the C runtime.
        generated_err = (recorder.directory / recorder.commands[-1]['stderr_log']).read_bytes().decode('utf-8')
        require('\r' not in generated and '\r' not in generated_err,
                f'{name}: generated program translated LF on stdout / stderr')
        arguments = [a for k, v in bindings.items() for a in ('--bind', f'{k}={v}')]
        ref = recorder.run([compiler, 'run', reference_input or folder / 'input.cappu', *arguments], expected=(0, 3), separate_stderr=True,
                           kind='reference_execution_failure')
        ref_code = recorder.commands[-1]['exit']
        ref_err = (recorder.directory / recorder.commands[-1]['stderr_log']).read_bytes().decode('utf-8')
        return standalone, (generated, generated_err, generated_code), (ref, ref_err, ref_code)

    successful = None
    flagged = []
    for case in cases:
        modes = ('vm', 'native') if case['id'] in VM_CASES else ('native',)
        folder, outcome, target = emit(case['id'], case['source'], modes)
        row = dict(id=case['id'], directory=folder.relative_to(recorder.directory).as_posix(),
                   input_sha256=digest(folder / 'input.bin'))
        if case['id'] in PENDING:
            require(outcome['stage'] == 5 and outcome['code'] == 10,
                    f"{case['id']}: a pending case must be outside this unit: {outcome}")
            row['status'] = 'unsupported'
            result['cases'].append(row)
            continue
        require(outcome['stage'] == 0, f"{case['id']}: emitter failed: {outcome}")
        want = expected[case['id']]
        oracle = dict(id=case['id'], source=case['source'], events=case['events'], expected=want)
        bindings = execution.get(case['id'], {}).get('bindings', {'observe': 'observe'})
        standalone, generated, ref = execute(case['id'], folder, target, case['source'], bindings)
        if want.get('issued'):
            require(generated[0] == ref[0], f"{case['id']}: generated ledger differs from the reference")
        exit_code = 0 if want['status'] == 'returned' else 3
        for stdout, stderr, code in (generated, ref):
            require(code == exit_code, f"{case['id']}: exit {code}, expected {exit_code}")
            reference.check(oracle, stdout, stderr)
        row.update(status='passed', c_sha256=digest(target), binary_sha256=digest(standalone))
        result['cases'].append(row)
        if case['flags']:
            flagged.append((case, oracle, target))
        if successful is None and want['status'] == 'returned':
            successful = standalone
    # Flags are load-bearing. Each mutation must change the observed cleanup in
    # exactly the cases where the prior's control flow makes it visible.
    require({c['id'] for c, _, _ in flagged} == set(FLAG_MUTATIONS['no-clear'][1]) | set(FLAG_MUTATIONS['no-set'][1])
            | set(FLAG_SILENT), 'flag mutation expectations do not cover the flagged cases')
    for case, oracle, target in flagged:
        for kind, (pattern, visible) in FLAG_MUTATIONS.items():
            name = f"{case['id']}-{kind}"
            folder = root / name
            folder.mkdir()
            text = target.read_text(encoding='utf-8')
            mutated = pattern[0].sub(pattern[1], text)
            (folder / 'native.c').write_text(mutated, encoding='utf-8')
            (folder / 'input.cappu').write_text(case['source'], encoding='utf-8')
            _, generated, _ = execute(name, folder, folder / 'native.c', case['source'], {'observe': 'observe'})
            try:
                reference.check(oracle, generated[0], generated[1])
                changed = False
            except protocol.ReferenceFailure:
                changed = True
            require(changed == (case['id'] in visible), f'{name}: mutation visibility {changed}, expected the opposite')
            result['controls'].append(name)
    for case in rejected:
        folder, outcome, _ = emit(case['id'], case['source'])
        require(outcome['stage'] in (3, 4), f"{case['id']}: must be rejected by the frontend: {outcome}")
        result['cases'].append(dict(id=case['id'], status='rejected', input_sha256=digest(folder / 'input.bin')))
    for name, source, marker, code in HANDLE_REFUSALS:
        folder, outcome, _ = emit(name, source, ('vm', 'native'))
        check = recorder.run([compiler, 'check', folder / 'input.cappu'], expected=2 if code == 'E0002' else 1)
        require(re.findall(r'error\[(E[0-9]+)\]', check) == [code], f'{name}: Stage 0 changed: {check}')
        at = position(source.encode(), source.encode().index(marker.encode()))
        require(protocol.exact(outcome, dict(stage=4, code=10, position={'Some': at})),
                f'{name}: expected a handle refusal at {at}, got {outcome}')
        result['controls'].append(name)
    for name, source, value in HANDLE_CONTROLS:
        folder, outcome, target = emit(name, source, ('vm', 'native'))
        require(outcome['stage'] == 0, f'{name}: emitter failed: {outcome}')
        _, generated, ref = execute(name, folder, target, source, {})
        expected_value = dict(status='returned', value=value, **EMPTY_LEDGER)
        for stdout, stderr, code in (generated, ref):
            require(code == 0 and not stderr and protocol.exact(protocol.decode(stdout), expected_value),
                    f'{name}: expected {expected_value}, got {stdout} {stderr}')
        result['controls'].append(name)
    for name, source in (SCALE_PROBE, VOID_PROBE):
        folder, outcome, target = emit(name, source)
        require(outcome['stage'] == 0, f'{name}: emitter failed: {outcome}')
        _, generated, ref = execute(name, folder, target, source, {'observe': 'observe'})
        oracle = dict(id=name, source=source, events=[7], expected=dict(status='returned', value=None, **EMPTY_LEDGER))
        for stdout, stderr, code in (generated, ref):
            require(code == 0, f'{name}: exit {code}')
            reference.check(oracle, stdout, stderr)
        result['controls'].append(name)
    for name, body in LEDGER_PROBES.items():
        source = LEDGER_PRELUDE + body
        folder, outcome, target = emit(name, source, bindings=LEDGER_BINDINGS)
        require(outcome['stage'] == 0, f'{name}: emitter failed: {outcome}')
        bindings = {k: v for k, v in LEDGER_BINDINGS.items() if k in cleanup.function_names(source)}
        _, generated, ref = execute(name, folder, target, source, bindings)
        events = lambda text: re.findall(r'observe\[([0-9]+)\]', text)
        require(ref[2] == 0 and '"issued":[{' in ref[0], f'{name}: reference did not issue resources')
        require(generated[2] == 0 and generated[0] == ref[0] and events(generated[1]) == events(ref[1]),
                f'{name}: generated ledger differs from the reference')
        result['controls'].append(name)
        if name == 'ledger-sorted-partial':
            for kind, (pattern, replacement) in LEDGER_MUTATIONS.items():
                mutant = f'{name}-{kind}'
                folder = root / mutant
                folder.mkdir()
                text, count = pattern.subn(replacement, target.read_text(encoding='utf-8'))
                require(count > 0, f'{mutant}: mutation did not apply')
                (folder / 'native.c').write_text(text, encoding='utf-8')
                (folder / 'input.cappu').write_text(source, encoding='utf-8')
                _, changed, _ = execute(mutant, folder, folder / 'native.c', source, bindings)
                require(changed[2] == 3 and 'error[E4003]' in changed[1] and not changed[0].strip(),
                        f'{mutant}: the ledger must reject the mutated program')
                result['controls'].append(mutant)
    name, body = LEDGER_HELD
    folder, outcome, _ = emit(name, LEDGER_PRELUDE + body, bindings=LEDGER_BINDINGS)
    require(outcome['stage'] == 5 and outcome['code'] == 10 and not any(folder.glob('*.c')),
            f'{name}: a held entry resource must be outside this unit: {outcome}')
    result['controls'].append(name)
    events = lambda text: [int(x) for x in re.findall(r'observe\[([0-9]+)\]', text)]
    for name, (source, prior) in {**TAGGED_PROBES, **MATCH_PROBES, **DISCARD_PROBES, **VALUE_PROBES}.items():
        folder, outcome, target = emit(name, source)
        require(outcome['stage'] == 0, f'{name}: emitter failed: {outcome}')
        _, generated, ref = execute(name, folder, target, source, {'observe': 'observe'})
        require(ref[2] == 0 and events(ref[1]) == prior, f'{name}: reference differs from the prior: {events(ref[1])}')
        require(generated[2] == 0 and events(generated[1]) == prior and generated[0] == ref[0],
                f'{name}: generated cleanup differs from the prior / reference: {events(generated[1])}')
        result['controls'].append(name)
        if name == TAG_MUTATION[0]:
            mutant = name + '-tag-flip'
            folder = root / mutant
            folder.mkdir()
            text, count = TAG_MUTATION[1].subn(TAG_MUTATION[2], target.read_text(encoding='utf-8'))
            require(count == 1, f'{mutant}: mutation did not apply once')
            (folder / 'native.c').write_text(text, encoding='utf-8')
            (folder / 'input.cappu').write_text(source, encoding='utf-8')
            _, changed, _ = execute(mutant, folder, folder / 'native.c', source, {'observe': 'observe'})
            require(changed[2] == 0 and events(changed[1]) == TAG_MUTATION[3], f'{mutant}: tag dispatch mutation not observed')
            result['controls'].append(mutant)
        if name == MATCH_MUTATION[0]:
            mutant = name + '-no-case'
            folder = root / mutant
            folder.mkdir()
            text, count = MATCH_MUTATION[1].subn(MATCH_MUTATION[2], target.read_text(encoding='utf-8'))
            require(count == 2, f'{mutant}: mutation did not apply to both cases')
            (folder / 'native.c').write_text(text, encoding='utf-8')
            (folder / 'input.cappu').write_text(source, encoding='utf-8')
            _, changed, _ = execute(mutant, folder, folder / 'native.c', source, {'observe': 'observe'})
            at = source.index('match mk')
            require(changed[2] == 3 and events(changed[1]) == MATCH_MUTATION[3]
                    and f'input:1:{at + 1}: error[E4003]: invalid or impossible tagged match case' in changed[1],
                    f'{mutant}: the invariant trap was not observed: {changed[1]}')
            result['controls'].append(mutant)
    def stage0_rejects(folder, code):
        recorder.run([compiler, 'run', folder / 'input.cappu', '--bind', 'observe=observe'], expected=(1,),
                     separate_stderr=True, kind='reference_difference_changed')
        text = (recorder.directory / recorder.commands[-1]['stderr_log']).read_bytes().decode('utf-8')
        return f'error[{code}]' in text
    for name, (source, equivalent, prior) in REFINED_PROBES.items():
        folder, outcome, target = emit(name, source)
        require(outcome['stage'] == 0, f'{name}: emitter failed: {outcome}')
        require(stage0_rejects(folder, 'E3013'), f'{name}: Stage 0 no longer rejects the compound condition')
        (folder / 'equivalent.cappu').write_bytes(equivalent.encode('utf-8'))
        _, generated, ref = execute(name, folder, target, source, {'observe': 'observe'}, folder / 'equivalent.cappu')
        require(ref[2] == 0 and events(ref[1]) == prior, f'{name}: equivalent reference differs from the prior: {events(ref[1])}')
        require(generated[2] == 0 and events(generated[1]) == prior and generated[0] == ref[0],
                f'{name}: generated cleanup differs from the prior / equivalent reference: {events(generated[1])}')
        result['controls'].append(name)
    name, source, at = REFINED_WRONG
    folder, outcome, _ = emit(name, source)
    require(outcome['stage'] == 4 and outcome['code'] == 11 and not any(folder.glob('*.c'))
            and outcome['position'] == {'Some': position(source.encode(), source.encode().index(at.encode()))},
            f'{name}: the unproven member read must be rejected at the read: {outcome}')
    require(stage0_rejects(folder, 'E3013'), f'{name}: Stage 0 must reject the unproven member read')
    result['controls'].append(name)
    name, source = UNION_SCOPE
    folder, outcome, _ = emit(name, source)
    require(outcome['stage'] == 5 and outcome['code'] == 10 and not any(folder.glob('*.c')),
            f'{name}: a union outside a tagged payload must be outside this unit: {outcome}')
    result['controls'].append(name)
    name, source, at = DISCARD_UNION
    folder, outcome, _ = emit(name, source)
    require(outcome['stage'] == 5 and outcome['code'] == 10 and not any(folder.glob('*.c'))
            and outcome['position'] == {'Some': position(source.encode(), source.encode().index(at.encode()))},
            f'{name}: a discarded bare union must be outside this unit at its Value: {outcome}')
    result['controls'].append(name)
    for name, source, prior in [*((n, PRELUDE + b, None) for n, b in TRAP_PROBES.items()),
                                *((n, b, e) for n, (b, e) in VALUE_TRAPS.items())]:
        folder, outcome, target = emit(name, source)
        require(outcome['stage'] == 0, f'{name}: emitter failed: {outcome}')
        _, generated, ref = execute(name, folder, target, source, {'observe': 'observe'})
        where = lambda text: re.findall(r':(\d+):(\d+): error\[(E[0-9]+)\]', text)
        events = lambda text: re.findall(r'observe\[([0-9]+)\]', text)
        require(ref[2] == 3 and len(where(ref[1])) == 1, f'{name}: reference did not trap once')
        require(generated[2] == 3 and where(generated[1]) == where(ref[1]) and events(generated[1]) == events(ref[1])
                and not generated[0].strip(), f'{name}: generated Trap differs from the reference')
        require(prior is None or events(ref[1]) == prior, f'{name}: cleanup ran after the Trap: {events(ref[1])}')
        result['controls'].append(name)
    for case in [*inflight.fixtures(), *no_normal_inflight_cases()]:
        modes = ('vm', 'native') if case['id'] in INFLIGHT_VM else ('native',)
        folder, outcome, target = emit(case['id'], case['source'], modes, bindings=case['bindings'])
        row = dict(id=case['id'], directory=folder.relative_to(recorder.directory).as_posix(),
                   input_sha256=digest(folder / 'input.bin'))
        status = case['expected']['status']
        if status in ('rejected', 'unsupported'):
            stage, code, at = INFLIGHT_STATIC[case['id']]
            require(outcome == dict(stage=stage, code=code, position={'Some': position(case['source'].encode(), at)}),
                    f"{case['id']}: in-flight static prior differs: {outcome}")
            row['status'] = status
        else:
            require(outcome['stage'] == 0, f"{case['id']}: emitter failed: {outcome}")
            standalone, generated, ref = execute(case['id'], folder, target, case['source'], case['bindings'])
            exit_code = 0 if status == 'returned' else 3
            for stdout, stderr, code in (generated, ref):
                require(code == exit_code, f"{case['id']}: exit {code}, expected {exit_code}")
                inflight.check(case, stdout, stderr)
            row.update(status='passed', c_sha256=digest(target), binary_sha256=digest(standalone))
        result['cases'].append(row)
    require(set(INFLIGHT_STATIC) == {c['id'] for c in inflight.fixtures() if c['expected']['status'] in ('rejected', 'unsupported')},
            'in-flight static priors do not cover the static cases')
    require(successful is not None, 'missing successful execution control')
    verify_c11.check_resource('resource-fuel', recorder.run([successful, '--fuel', '0'], expected=3, cwd=isolated, env=native_env))
    recorder.run([successful, '--fuel', 'bad'], expected=2, cwd=isolated, env=native_env)
    result['controls'] += ['generated-fuel', 'generated-usage']
    folder = root / 'owner-program'
    folder.mkdir()
    (folder / 'main.cappu').write_text(OWNER_CONTROL, encoding='utf-8')
    manifest = folder / 'cappu.toml'
    manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler=' + json.dumps(COMPILER_MANIFEST.as_posix()) + '\n',
                        encoding='utf-8')
    text = recorder.run([compiler, 'check', manifest], expected=1)
    require('error[E' in text, 'emitting from a Program instead of Cleanup must not type-check')
    result['controls'].append('owner-program')
    result.update(status='passed', resource_codegen_verified=True)


def main(argv=None):
    import verify
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--cappu', required=True, type=Path)
    p.add_argument('--cc')
    p.add_argument('--output', type=Path)
    p.add_argument('--timeout', type=float, default=900)
    args = p.parse_args(argv)
    if args.timeout <= 0:
        p.error('--timeout must be positive')

    def run(ctx):
        compiler = args.cappu.resolve()
        if not compiler.is_file():
            raise verify.Failure('tool_missing', 'stage 0 executable missing', incomplete=True)
        ctx.report.update(compiler_sha256=digest(compiler), resource_c11={})
        accept(ctx.recorder, compiler, ctx.cc, ctx.report['resource_c11'])
    previous = os.environ.get('CC')
    try:
        if args.cc is not None:
            os.environ['CC'] = args.cc
        directory = (args.output or ROOT / 'build/resource-c11' / uuid.uuid4().hex).resolve()
        report = verify.run_gates(directory, args.timeout, gates=(verify.Gate('resource-c11', run, tools=('cc',)),),
                                  complete_acceptance=False)
    finally:
        if previous is None:
            os.environ.pop('CC', None)
        else:
            os.environ['CC'] = previous
    print(f"resource-c11 {report['status']}: {directory / 'report.json'}")
    return 0 if report['status'] == 'passed' else 1


if __name__ == '__main__':
    raise SystemExit(main())
