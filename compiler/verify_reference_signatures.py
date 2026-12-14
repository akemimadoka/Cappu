"""Observe F0 reference syntax/signatures; complete storage and borrowing stay closed."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil

from compiler import verify_scalar_reference as protocol
from compiler import verify_c11
from compiler.verify_lexer import COMPILER_MANIFEST, QUERY_BUILD, digest, position

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / 'compiler/fixtures/references/signatures.json'
ZERO = dict(kind=0, index=0, at=0, reference=0, borrow=0, mutable=0,
            caps=0, c0=0, c1=0, consumed=False)


def require(ok, message):
    if not ok:
        raise protocol.ReferenceFailure('reference_signature_mismatch', message)


def fixtures():
    data = protocol.decode(FIXTURES.read_text(encoding='utf-8'))
    require(type(data.get('schema')) is int and data['schema'] == 1
            and data.get('scope') == 'reference-signatures-only', 'wrong reference signature scope')
    cases = data['cases']
    require([c['id'] for c in cases] == [f'C{i}' for i in range(4820, 4832)], 'missing signature cases')
    for c in cases:
        require(hashlib.sha256(c['source'].encode()).hexdigest() == c['source_sha256'], 'frozen source changed')
    return cases


def driver():
    fields = ','.join(k + ':' + ('bool' if k == 'consumed' else 'u8' if k in ('kind', 'reference') else 'usize') for k in ZERO)
    zero = ','.join(k + ':' + ('false' if type(v) is bool else '0') for k, v in ZERO.items())
    return ('import compiler::resource_types as r;import compiler::source as text;'
            'type Use = {' + fields + '};type Data = {count:usize,u0:Use,u1:Use,u2:Use,u3:Use};'
            'type Output = {data:Option<Data>,error:Option<r::Diagnostic>};'
            'fn get(p:&r::Signatures,i:usize)->Use{if i>=r::use_count(p){return Use{' + zero + '};}'
            'let u=r::type_use(p,i);let mut mode=0u8;let mut borrow=0usize;let mut mutable=0usize;'
            'match r::type_reference(p,i){None=>{},Some(t)=>{mode=1;borrow=t.borrow.start;'
            'match t.mutable{None=>{},Some(m)=>{mode=2;mutable=m.start;},};},};'
            'let mut c0=0usize;let mut c1=0usize;let mut consumed=false;'
            'if u.capabilities.count>0{let c=r::capability(p,u.capabilities.start);c0=c.concept_id+1;consumed=c.consumed;}'
            'if u.capabilities.count>1{c1=r::capability(p,u.capabilities.start+1).concept_id+1;}'
            'return Use{kind:u.kind,index:u.index,at:u.name.start,reference:mode,borrow:borrow,mutable:mutable,'
            'caps:u.capabilities.count,c0:c0,c1:c1,consumed:consumed};}'
            'fn failure()->Output{return Output{data:None,error:Some(r::Diagnostic{phase:255,code:255,position:text::Position{byte_offset:0,line:1,column:1}})};}'
            'fn main()->Output{let mut b=vec_new::<u8>();if io_read_input(&mut b)!=0{return failure();}'
            'match text::from_bytes(b){Err(_)=>{return failure();},Ok(s)=>{match r::analyze(s){'
            'Err(e)=>{return Output{data:None,error:Some(e)};},Ok(p)=>{if r::use_count(&p)>4{return failure();}'
            'return Output{data:Some(Data{count:r::use_count(&p),u0:get(&p,0),u1:get(&p,1),u2:get(&p,2),u3:get(&p,3)}),error:None};},}},};}')


def guard_driver():
    return ('import compiler::resource_model as m;import compiler::source as text;'
            'type Output = {phase:u8,code:u8,at:usize};'
            'fn main()->Output{let mut b=vec_new::<u8>();if io_read_input(&mut b)!=0{return Output{phase:255,code:255,at:0};}'
            'match text::from_bytes(b){Err(_)=>{return Output{phase:255,code:254,at:0};},Ok(s)=>{match m::analyze(s){'
            'Err(e)=>{return Output{phase:e.phase,code:e.code,at:e.position.byte_offset};},'
            'Ok(_)=>{return Output{phase:0,code:0,at:0};},}},};}')


def check(case, output):
    error = case['expected'].get('diagnostic')
    if error:
        expected = dict(data={'None': True}, error={'Some': dict(phase=error['phase'], code=error['code'],
                        position=position(case['source'].encode(), error['byte_offset']))})
    else:
        uses = case['expected']['uses']
        expected = dict(data={'Some': dict(count=len(uses), **{f'u{i}': uses[i] if i < len(uses) else ZERO for i in range(4)})},
                        error={'None': True})
    require(protocol.exact(protocol.decode(output), protocol.returned(expected)), f"{case['id']}: wrong reference signature observation")


def check_ast(case, raw):
    # v8 has every v6 arena, even when the source has no match/ownership syntax,
    # and rows [base, borrow, mut|null, open|null, close|null].
    require(type(raw) is list and len(raw) == 22 and type(raw[0]) is int and raw[0] == 8,
            'wrong reference AST version/arenas')
    require(protocol.exact(raw[21], case['expected']['references']), 'wrong reference AST syntax or positions')
    require(all(type(x) is list for x in raw[1:]), 'non-arena in reference AST')
    parameters = raw[1][1]
    for base, *_ in raw[21]:
        require(sum(protocol.exact(p[1], base) for p in parameters) == 1, 'reference not attached to one parameter occurrence')
    if case['id'] == 'C4831':
        require(len(raw[17]) == 1 and len(raw[18]) == 1 and len(raw[19]) == 1,
                'reference syntax lost existing match arenas')


def accept(recorder, compiler, cc, result):
    result.update(status='incomplete', reference_signatures_verified=False,
                  reference_borrowing_verified=False, cases=[])
    root = recorder.directory / 'reference-signatures'
    root.mkdir()
    standalone = root / 'standalone'
    standalone.mkdir()
    programs = {}
    for name, source in [('query', driver()), ('guard', guard_driver()), ('parser', None)]:
        manifest = COMPILER_MANIFEST
        if source is not None:
            folder = root / name
            folder.mkdir()
            (folder / 'main.cappu').write_text(source, encoding='utf-8')
            manifest = folder / 'cappu.toml'
            manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler=' + json.dumps(COMPILER_MANIFEST.as_posix()) + '\n', encoding='utf-8')
        binary = root / (name + '-driver' + ('.exe' if os.name == 'nt' else ''))
        recorder.run([compiler, 'build', manifest, '-o', binary, '--cc', cc, *QUERY_BUILD], kind='native_build_failure')
        copied = standalone / binary.name
        shutil.copy2(binary, copied)
        programs[name] = (manifest, copied)
    for case in fixtures():
        source = root / (case['id'] + '.cappu')
        source.write_bytes(case['source'].encode())
        for mode in ('vm', 'native'):
            def run(name, *args):
                manifest, binary = programs[name]
                command = [compiler, 'run', manifest] if mode == 'vm' else [binary]
                return recorder.run([*command, '--input', source, '--fuel', '50000000', *args],
                                    cwd=standalone, env={**os.environ, 'PATH': ''} if mode == 'native' else None)
            check(case, run('query'))
            refs = case['expected'].get('references', [])
            if refs:
                require(protocol.exact(protocol.decode(run('guard')), protocol.returned(dict(phase=4, code=10, at=refs[0][1][1]))),
                        f"{case['id']}: complete model erased reference or wrong factory boundary")
                target = root / (case['id'] + '-' + mode + '.json')
                output = run('parser', '--output', target)
                verify_c11.check_driver(case['id'], output, 0, 0, None)
                check_ast(case, protocol.decode(target.read_text(encoding='utf-8')))
        result['cases'].append(dict(id=case['id'], status='passed', source_sha256=digest(source)))
    result.update(status='passed', reference_signatures_verified=True)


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
        ctx.report.update(compiler_sha256=digest(compiler), reference_signatures={})
        accept(ctx.recorder, compiler, ctx.cc, ctx.report['reference_signatures'])
    report = verify.run_gates(args.output.resolve(), gates=(verify.Gate('reference-signatures', run, tools=('cc',)),), complete_acceptance=False)
    print('reference-signatures ' + report['status'] + ' (syntax/signatures only)')
    return {'passed': 0, 'failed': 1, 'incomplete': 2}[report['status']]


if __name__ == '__main__':
    raise SystemExit(main())
