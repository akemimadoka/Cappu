"""Verify explicit F0 reference type identities; body/borrow factories remain closed."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil

from compiler import verify_scalar_reference as protocol
from compiler.verify_lexer import COMPILER_MANIFEST, QUERY_BUILD, digest, position
from compiler.verify_resource_model import TYPE

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / 'compiler/fixtures/references/model.json'
ZERO = dict(id=0, ty=TYPE, referent_base=0, referent_kind=0, required=0, c0=0, c1=0)


def require(ok, message):
    if not ok:
        raise protocol.ReferenceFailure('reference_model_mismatch', message)


def fixtures():
    data = protocol.decode(FIXTURES.read_text(encoding='utf-8'))
    require(type(data.get('schema')) is int and data['schema'] == 1
            and data.get('scope') == 'reference-type-identities-only', 'wrong reference model scope')
    cases = data['cases']
    require([c['id'] for c in cases] == [f'C{i}' for i in range(4840, 4852)], 'missing reference model cases')
    for c in cases:
        require(hashlib.sha256(c['source'].encode()).hexdigest() == c['source_sha256'], 'frozen source changed')
    return cases


def driver(explicit=False):
    read = 'return m::analyze_reference_types(s);'
    if explicit:
        read = ('match b::analyze(s){Err(e)=>{return result::err::<m::Types,m::Diagnostic>(m::Diagnostic{phase:e.phase,code:e.code,position:e.position});},'
                'Ok(p)=>{return m::resolve_reference_types(p);},};')
    return ('import compiler::resource_model as m;import compiler::resource_bind as b;import compiler::source as text;import std::result as result;'
            'type Use = {id:usize,ty:m::Type,referent_base:usize,referent_kind:u8,required:usize,c0:usize,c1:usize};'
            'type Data = {types:usize,count:usize,u0:Use,u1:Use,u2:Use,u3:Use};'
            'type Output = {data:Option<Data>,error:Option<m::Diagnostic>};'
            'fn read(s:text::Source)->result::Result<m::Types,m::Diagnostic>{' + read + '}'
            'fn get(p:&m::Types,i:usize)->Use{if i>=m::parameter_count(p){return Use{id:0,ty:m::Type{kind:0,declaration:0,base:0,'
            'fields:parser::Range{start:0,count:0},projections:parser::Range{start:0,count:0},capabilities:parser::Range{start:0,count:0},'
            'copyable:false,discardable:false,opaque:false},referent_base:0,referent_kind:0,required:0,c0:0,c1:0};}'
            'let id=m::parameter(p,i).type_id;let ty=m::type_info(p,id);let mut target=id;'
            'if ty.kind==4 || ty.kind==5{target=ty.base;}let t=m::type_info(p,target);'
            'let mut c0=0usize;let mut c1=0usize;'
            'if t.capabilities.count>0{c0=m::capability(p,t.capabilities.start)+1;}'
            'if t.capabilities.count>1{c1=m::capability(p,t.capabilities.start+1)+1;}'
            'return Use{id:id,ty:ty,referent_base:t.base,referent_kind:t.kind,required:t.capabilities.count,c0:c0,c1:c1};}'
            'fn failure()->Output{return Output{data:None,error:Some(m::Diagnostic{phase:255,code:255,position:text::Position{byte_offset:0,line:1,column:1}})};}'
            'fn main()->Output{let mut v=vec_new::<u8>();if io_read_input(&mut v)!=0{return failure();}'
            'match text::from_bytes(v){Err(_)=>{return failure();},Ok(s)=>{match read(s){Err(e)=>{return Output{data:None,error:Some(e)};},'
            'Ok(p)=>{if m::parameter_count(&p)>4{return failure();}return Output{data:Some(Data{types:m::type_count(&p),count:m::parameter_count(&p),'
            'u0:get(&p,0),u1:get(&p,1),u2:get(&p,2),u3:get(&p,3)}),error:None};},}},};}') .replace(
                'import std::result as result;', 'import std::result as result;import compiler::parser as parser;')


def guard_driver():
    return ('import compiler::resource_model as m;import compiler::resource_typed as t;import compiler::resource_contracts as c;import compiler::source as text;'
            'type Marker = {phase:u8,code:u8,at:usize};type Output = {ordinary:Marker,body:Marker,contracts:Marker};'
            'fn marker(phase:u8,code:u8,at:usize)->Marker{return Marker{phase:phase,code:code,at:at};}'
            'fn guard(v:&Vec<u8>,which:u8)->Marker{let mut b=vec_new::<u8>();let mut i=0usize;while i<vec_len(v){'
            'match vec_try_push(&mut b,vec_get_copy(v,i)){None=>{},Some(_)=>{return marker(255,255,0);},};i=i+1;}'
            'match text::from_bytes(b){Err(_)=>{return marker(255,254,0);},Ok(s)=>{'
            'if which==0{match m::analyze(s){Err(e)=>{return marker(e.phase,e.code,e.position.byte_offset);},Ok(_)=>{return marker(0,0,0);},};}'
            'match m::analyze_reference_types(s){Err(e)=>{return marker(e.phase,e.code,e.position.byte_offset);},Ok(p)=>{'
            'if which==1{match t::check(p,64){Err(e)=>{return marker(e.phase,e.code,e.position.byte_offset);},Ok(_)=>{return marker(0,0,0);},};}'
            'match c::resolve(p,64){Err(e)=>{return marker(e.phase,e.code,e.position.byte_offset);},Ok(_)=>{return marker(0,0,0);},};'
            '},};},};}'
            'fn main()->Output{let mut v=vec_new::<u8>();let _=io_read_input(&mut v);'
            'return Output{ordinary:guard(&v,0),body:guard(&v,1),contracts:guard(&v,2)};}')


def check(case, output):
    error = case['expected'].get('diagnostic')
    if error:
        expected = dict(data={'None': True}, error={'Some': dict(phase=error['phase'], code=error['code'],
                        position=position(case['source'].encode(), error['byte_offset']))})
    else:
        uses = case['expected']['parameters']
        data = dict(types=case['expected']['types'], count=len(uses),
                    **{f'u{i}': uses[i] if i < len(uses) else ZERO for i in range(4)})
        expected = dict(data={'Some': data}, error={'None': True})
    require(protocol.exact(protocol.decode(output), protocol.returned(expected)), f"{case['id']}: wrong reference identity")


def check_guards(case, output):
    at = case['source'].encode().find(b'&')
    ordinary = dict(phase=4, code=10, at=at)
    body = dict(phase=5, code=10, at=at)
    require(at >= 0 and protocol.exact(protocol.decode(output), protocol.returned(dict(ordinary=ordinary, body=body, contracts=body))),
            f"{case['id']}: explicit model upgraded to an unchecked body or wrong ordinary boundary")


def accept(recorder, compiler, cc, result, *, directory='reference-model'):
    result.update(status='incomplete', reference_type_identities_verified=False, reference_borrowing_verified=False, cases=[])
    root = recorder.directory / directory
    root.mkdir()
    standalone = root / 'standalone'
    standalone.mkdir()
    programs = {}
    for name, source in [('direct', driver()), ('explicit', driver(True)), ('guard', guard_driver())]:
        folder = root / name
        folder.mkdir()
        (folder / 'main.cappu').write_text(source, encoding='utf-8')
        manifest = folder / 'cappu.toml'
        manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler=' + json.dumps(COMPILER_MANIFEST.as_posix())
                            + '\nstd=' + json.dumps((ROOT / 'stdlib/cappu.toml').as_posix()) + '\n', encoding='utf-8')
        binary = folder / ('query.exe' if os.name == 'nt' else 'query')
        recorder.run([compiler, 'build', manifest, '-o', binary, '--cc', cc, *QUERY_BUILD], kind='native_build_failure')
        copied = standalone / (name + binary.suffix)
        shutil.copy2(binary, copied)
        programs[name] = (manifest, copied)
    for case in fixtures():
        source = root / (case['id'] + '.cappu')
        source.write_bytes(case['source'].encode())
        row = dict(id=case['id'], status='incomplete', source_sha256=digest(source))
        result['cases'].append(row)
        for mode in ('vm', 'native'):
            for name, (manifest, binary) in programs.items():
                if name == 'guard' and ('diagnostic' in case['expected'] or '&' not in case['source']):
                    continue
                command = [compiler, 'run', manifest] if mode == 'vm' else [binary]
                output = recorder.run([*command, '--input', source, '--fuel', '50000000'], cwd=standalone,
                                      env={**os.environ, 'PATH': ''} if mode == 'native' else None)
                (check_guards if name == 'guard' else check)(case, output)
        row['status'] = 'passed'
    result.update(status='passed', reference_type_identities_verified=True)


def main(argv=None):
    import verify
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--cappu', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    args = p.parse_args(argv)

    def run(ctx):
        compiler = args.cappu.resolve()
        if not compiler.is_file():
            raise verify.Failure('tool_missing', 'Stage 0 missing', incomplete=True)
        ctx.report.update(compiler_sha256=digest(compiler), reference_model={})
        accept(ctx.recorder, compiler, ctx.cc, ctx.report['reference_model'])
    report = verify.run_gates(args.output.resolve(), gates=(verify.Gate('reference-model', run, tools=('cc',)),), complete_acceptance=False)
    print('reference-model ' + report['status'] + ' (type identities only)')
    return {'passed': 0, 'failed': 1, 'incomplete': 2}[report['status']]


if __name__ == '__main__':
    raise SystemExit(main())
