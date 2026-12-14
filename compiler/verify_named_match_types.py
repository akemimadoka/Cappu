"""Check named match ordinary types, without claiming transfer or user codegen."""
import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from compiler import verify_scalar_reference as protocol
from compiler import verify_variant_parser as union
from compiler import verify_match_result_types as results
from compiler.verify_lexer import COMPILER_MANIFEST, digest, position, QUERY_BUILD

from compiler.verify_query_batch import vm_queries

FIXTURES = ROOT / 'compiler/fixtures/variants/named-match-types.json'
TABLES = dict(matches=5, arms=4, payloads=3, reads=3, locals=2, projections=3)


def require(value, message):
    if not value:
        raise ValueError(message)


def fixtures():
    data = protocol.decode(FIXTURES.read_text(encoding='utf-8'))
    require(type(data.get('schema')) is int and data['schema'] == 1
            and data.get('component') == 'named-match-types' and data.get('scope') == 'ordinary-types-not-ownership',
            'wrong named match type manifest')
    rows = data['cases']
    require([c['id'] for c in rows] == [f'C{i}' for i in [*range(2900, 2937), *range(2940, 2946), 2950, 2951]],
            'missing named match type case')
    for c in rows:
        require(hashlib.sha256(c['source'].encode()).hexdigest() == c['source_sha256'], 'frozen match type Source changed')
    return rows


def driver():
    # Emit dynamically sized tables, including identities above the old observer
    # caps. Bytes come from read-only owner queries, not from host AST rebuilding.
    return r'''import compiler::resource_typed as r;
import compiler::source as text;
class Writer{bytes:Vec<u8>,failed:bool}
fn put(w:&mut Writer,b:u8){if !w.failed{match vec_try_push(&mut w.bytes,b){Some(_)=>{w.failed=true;},None=>{}};}}
fn comma(w:&mut Writer,i:usize){if i!=0{put(w,44);}}
fn number(w:&mut Writer,n:usize){let mut d=1usize;while n/d>=10{d=d*10;}while d!=0&&!w.failed{put(&mut *w,((n/d)%10) as u8+48);d=d/10;}}
fn item(w:&mut Writer,n:usize){put(&mut *w,44);number(w,n);}
fn truth(w:&mut Writer,b:bool){if b{put(&mut *w,116);put(&mut *w,114);put(&mut *w,117);put(w,101);}else{put(&mut *w,102);put(&mut *w,97);put(&mut *w,108);put(&mut *w,115);put(w,101);}}
fn binding(p:&r::BodyTypes,i:usize)->usize{let a=r::payload(p,i).arm;match r::match_arm_syntax(p,a).binding{Some(t)=>{return t.start;},None=>{return 0;}};}
fn serialize(p:&r::BodyTypes)->u8{
    let mut w=Writer{bytes:vec_new::<u8>(),failed:false};put(&mut w,91);number(&mut w,1);put(&mut w,44);put(&mut w,91);
    let mut i=0usize;
    while i<r::match_count(p){comma(&mut w,i);let m=r::match_info(p,i);let s=r::match_syntax(p,i);let t=r::tagged(p,m.relation);
        if m.expression!=s.expression{return 251;}let n=r::node(p,m.expression);
        if n.kind!=14||n.index!=i||n.left!=s.value{return 251;}
        put(&mut w,91);number(&mut w,s.keyword.start);item(&mut w,r::origin(p,s.value));item(&mut w,m.type_id);
        item(&mut w,r::field(p,t.tag).name.start);item(&mut w,r::field(p,t.payload).name.start);put(&mut w,93);i=i+1;}
    put(&mut w,93);put(&mut w,44);put(&mut w,91);i=0;
    while i<r::match_arm_count(p){comma(&mut w,i);let a=r::match_arm(p,i);let s=r::match_arm_syntax(p,i);let mut member=0usize;let mut bound=0usize;
        match a.case_id{Some(c)=>{member=r::field(p,r::tag_case(p,c).member).name.start;},None=>{}};
        match a.payload{Some(b)=>{bound=binding(p,b);},None=>{}};
        put(&mut w,91);number(&mut w,s.pattern.start);item(&mut w,member);item(&mut w,bound);put(&mut w,44);truth(&mut w,a.reachable);put(&mut w,93);i=i+1;}
    put(&mut w,93);put(&mut w,44);put(&mut w,91);i=0;
    while i<r::payload_count(p){comma(&mut w,i);let b=r::payload(p,i);put(&mut w,91);number(&mut w,binding(p,i));
        item(&mut w,r::function(p,b.function).name.start);item(&mut w,b.type_id);put(&mut w,93);i=i+1;}
    put(&mut w,93);put(&mut w,44);put(&mut w,91);i=0;let mut count=0usize;
    while i<r::node_count(p){let n=r::node(p,i);if n.kind==15{comma(&mut w,count);put(&mut w,91);number(&mut w,n.start);
        item(&mut w,binding(p,n.index));item(&mut w,n.type_id);put(&mut w,93);count=count+1;}i=i+1;}
    put(&mut w,93);put(&mut w,44);put(&mut w,91);i=0;
    while i<r::local_count(p){comma(&mut w,i);let l=r::local(p,i);put(&mut w,91);number(&mut w,r::statement(p,l.statement).byte_offset);
        item(&mut w,l.type_id);put(&mut w,93);i=i+1;}
    put(&mut w,93);put(&mut w,44);put(&mut w,91);i=0;
    while i<r::projection_count(p){comma(&mut w,i);let q=r::projection(p,i);put(&mut w,91);number(&mut w,r::node(p,q.node).start);
        item(&mut w,q.type_id);put(&mut w,44);put(&mut w,91);let mut j=0usize;
        while j<q.path.count{comma(&mut w,j);number(&mut w,r::field(p,r::path_step(p,q.path.start+j)).name.start);j=j+1;}
        put(&mut w,93);put(&mut w,93);i=i+1;}
    put(&mut w,93);put(&mut w,93);if w.failed{return 252;}return io_write_output(&w.bytes);
}
fn failure(code:u8)->r::Diagnostic{return r::Diagnostic{phase:255,code:code,position:text::Position{byte_offset:0,line:1,column:1}};}
fn main()->r::Diagnostic{let mut bytes=vec_new::<u8>();let status=io_read_input(&mut bytes);if status!=0{return failure(status);}
    match text::from_bytes(bytes){Err(_)=>{return failure(254);},Ok(s)=>{match r::analyze(s,64){Err(e)=>{return e;},Ok(p)=>{
        let written=serialize(&p);if written!=0{return failure(written);}return r::Diagnostic{phase:0,code:0,position:text::Position{byte_offset:0,line:1,column:1}};
    }};}};}
'''


def normalize(raw):
    require(type(raw) is list and len(raw) == 7 and type(raw[0]) is int and raw[0] == 1, 'wrong match type table version')
    data = {}
    for (key, width), rows in zip(TABLES.items(), raw[1:]):
        require(type(rows) is list, 'wrong match type table')
        for row in rows:
            require(type(row) is list and len(row) == width, 'wrong match type row')
            for i, value in enumerate(row):
                if key == 'arms' and i == 3:
                    require(type(value) is bool, 'nonboolean arm reachability')
                elif key == 'projections' and i == 2:
                    require(type(value) is list and all(type(x) is int and x >= 0 for x in value), 'wrong real projection path')
                else:
                    require(type(value) is int and value >= 0, 'noninteger match type identity')
        require(len({r[0] for r in rows}) == len(rows), 'duplicate source identity in match type table')
        data[key] = sorted(rows, key=lambda r: r[0])
    return data


def check(case, output, target):
    expected = case['expected']; error = expected.get('error')
    e = error or dict(phase=0, code=0, byte_offset=0)
    value = dict(phase=e['phase'], code=e['code'], position=position(case['source'].encode(), e['byte_offset']))
    require(protocol.exact(protocol.decode(output), protocol.returned(value)), case['id'] + ' wrong ordinary match type diagnostic')
    require(target.exists() == (not error), 'wrong match type output presence')
    if not error:
        raw = protocol.decode(target.read_text(encoding='utf-8'))
        require(protocol.exact(normalize(raw), expected['data']), case['id'] + ' differs from frozen member/type/binding oracle')
        return raw
    return None


def controls(case, raw):
    changes = []
    for name, index, cell, value in [('receiver-type', 1, 2, 0), ('operand-origin', 1, 1, 0),
            ('tag-field', 1, 3, 0), ('payload-field', 1, 4, 0), ('selected-member', 2, 1, 0),
            ('binding-identity', 2, 2, 0), ('first-cover', 2, 3, False),
            ('payload-type', 3, 2, 2), ('payload-function', 3, 1, 0), ('read-source', 4, 0, 0),
            ('read-binding', 4, 1, 0), ('read-type', 4, 2, 2), ('boolean-integer', 4, 2, True)]:
        bad = copy.deepcopy(raw); bad[index][0][cell] = value; changes.append((name, bad))
    for index in range(1, 5):
        bad = copy.deepcopy(raw); bad[index].pop(); changes.append(('missing-table-row-' + str(index), bad))
        bad = copy.deepcopy(raw); bad[index].append(copy.deepcopy(bad[index][0])); changes.append(('duplicate-table-row-' + str(index), bad))
    for name, bad in changes:
        try:
            require(protocol.exact(normalize(bad), case['expected']['data']), 'mutated ordinary match semantics')
        except (ValueError, KeyError, IndexError, TypeError):
            continue
        raise ValueError('accepted corrupted match type output ' + name)
    return [name for name, _ in changes]


def accept(recorder, compiler, cc, result):
    result.update(status='incomplete', ordinary_match_types_verified=False, ownership_verified=False,
                  user_codegen_verified=False, cases=[], guards=[], controls=[])
    root = recorder.directory / 'named-match-types'; root.mkdir(); isolated = root / 'standalone'; isolated.mkdir()
    suffix = '.exe' if os.name == 'nt' else ''
    def build(name, code):
        project = root / name; project.mkdir(); (project / 'main.cappu').write_text(code, encoding='utf-8', newline='\n')
        manifest = project / 'cappu.toml'
        manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler=' + json.dumps(COMPILER_MANIFEST.as_posix()) + '\n', encoding='utf-8')
        binary = project / (name + suffix); recorder.run([compiler, 'build', manifest, '-o', binary, '--cc', cc, *QUERY_BUILD])
        copied = isolated / binary.name; shutil.copy2(binary, copied)
        result[name] = dict(c_sha256=digest(binary.with_suffix('.c')), binary_sha256=digest(copied))
        return manifest, copied
    manifest, binary = build('types', driver()); rows = fixtures()
    for c in rows:
        folder = root / c['id']; folder.mkdir(); (folder / 'source.cappu').write_bytes(c['source'].encode())
    vm = vm_queries(recorder, compiler, manifest, isolated, [
        ['--input', root / c['id'] / 'source.cappu', '--output', root / c['id'] / 'vm.json', '--fuel', str(c['fuel'])]
        for c in rows
    ])
    for c, vm_output in zip(rows, vm):
        folder = root / c['id']; source = folder / 'source.cappu'; seen = []
        for mode, cmd in [('vm', [compiler, 'run', manifest]), ('native', [binary])]:
            target = folder / (mode + '.json')
            out = vm_output if mode == 'vm' else recorder.run(
                [*cmd, '--input', source, '--output', target, '--fuel', str(c['fuel'])], cwd=isolated,
                env={**os.environ, 'PATH': ''})
            raw = check(c, out, target); seen.append((protocol.decode(out), raw))
            if raw and c['id'] == 'C2900' and mode == 'native':
                result['controls'].extend(controls(c, raw))
        require(protocol.exact(seen[0], seen[1]), 'VM/native match types differ')
        result['cases'].append(dict(id=c['id'], source_sha256=digest(source), output_sha256=digest(folder / 'native.json') if raw else None))
    guard_code = ('import compiler::resource_storage as storage;' + union.guard_driver()).replace(
        'checked:Diagnostic }', 'checked:Diagnostic,prepared:Diagnostic }').replace(
        'checked:checked(&bytes)}', 'checked:checked(&bytes),prepared:prepared(&bytes)}')
    guard_code += '''fn prepared(bytes:&Vec<u8>)->Diagnostic{
        match source(bytes){Some(s)=>{match storage::analyze(s,64){
            Err(e)=>{return Diagnostic{phase:e.phase,code:e.code,at:e.position.byte_offset};},
            Ok(_)=>{return Diagnostic{phase:0,code:0,at:0};}};},None=>{return Diagnostic{phase:255,code:255,at:0};}};}'''
    guard_manifest, guard = build('guard', guard_code)
    guard_cases = [c for c in rows if 'data' in c['expected']]
    guard_vm = vm_queries(recorder, compiler, guard_manifest, isolated, [
        ['--input', root / c['id'] / 'source.cappu', '--fuel', str(c['fuel'])] for c in guard_cases
    ])
    for c, vm_output in zip(guard_cases, guard_vm):
        source = root / c['id'] / 'source.cappu'; b = c['source'].encode()
        expected = dict(ordinary=dict(phase=1, code=10, at=c.get('ordinary_guard_at', b.index(b'invariant'))),
                        signature=c.get('signature_guard', dict(phase=0, code=0, at=0)),
                        checked=c.get('checked_guard', dict(phase=0, code=0, at=0)),
                        prepared=c.get('prepared_guard', dict(phase=0, code=0, at=0)))
        if c['id'] == 'C2916':
            expected['checked'] = dict(phase=8, code=1, at=b.index(b'match ', b.index(b'match ') + 1) + 6)
        # The first token after "pub match" is a brace, so this is the first
        # executable match rather than the table declaration.
        for mode, cmd in [('vm', [compiler, 'run', guard_manifest]), ('native', [guard])]:
            out = vm_output if mode == 'vm' else recorder.run(
                [*cmd, '--input', source, '--fuel', str(c['fuel'])], cwd=isolated, env={**os.environ, 'PATH': ''})
            require(protocol.exact(protocol.decode(out), protocol.returned(expected)), c['id'] + ' escaped the ownership boundary')
        result['guards'].append(c['id'])
    result['result_types'] = {}
    results.accept(recorder, compiler, cc, result['result_types'])
    result.update(status='passed', ordinary_match_types_verified=True)


def main(argv=None):
    import verify
    p = argparse.ArgumentParser(description=__doc__); p.add_argument('--cappu', required=True, type=Path)
    p.add_argument('--cc'); p.add_argument('--output', type=Path); p.add_argument('--timeout', type=float, default=600)
    args = p.parse_args(argv)
    if args.timeout <= 0:
        p.error('--timeout must be positive')
    def run(ctx):
        tool = args.cappu.resolve()
        if not tool.is_file():
            raise verify.Failure('tool_missing', 'Stage 0 missing', incomplete=True)
        ctx.report.update(compiler_sha256=digest(tool), match_types_manifest_sha256=digest(FIXTURES), named_match_types={})
        accept(ctx.recorder, tool, ctx.cc, ctx.report['named_match_types'])
    previous = os.environ.get('CC')
    try:
        if args.cc:
            os.environ['CC'] = args.cc
        report = verify.run_gates((args.output or ROOT / 'build/named-match-types' / uuid.uuid4().hex).resolve(), args.timeout,
            gates=(verify.Gate('named-match-types', run, tools=('cc',)),), complete_acceptance=False)
    finally:
        if previous is None:
            os.environ.pop('CC', None)
        else:
            os.environ['CC'] = previous
    print('Named match types', report['status'], '(ordinary types only, ownership pending)')
    return {'passed': 0, 'failed': 1, 'incomplete': 2}[report['status']]


if __name__ == '__main__':
    raise SystemExit(main())
