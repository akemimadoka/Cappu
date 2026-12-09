"""Verify pre-arm residual state views; no Action/cleanup execution claims."""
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
from compiler import verify_named_match_moves as moves
from compiler.verify_lexer import COMPILER_MANIFEST, digest, position, QUERY_BUILD

FIXTURES = ROOT / 'compiler/fixtures/variants/named-match-cleanup-views.json'


def require(value, message):
    if not value:
        raise ValueError(message)


def fixtures():
    data = protocol.decode(FIXTURES.read_text(encoding='utf-8'))
    require(data.get('schema') == 1 and type(data['schema']) is int
            and data.get('component') == 'named-match-cleanup-views'
            and data.get('scope') == 'pre-cleanup-state-not-action-execution', 'wrong cleanup view manifest')
    rows = data['cases']
    require([c['id'] for c in rows] == [f'C{i}' for i in range(3180, 3194)], 'missing cleanup view case')
    for c in rows:
        require(hashlib.sha256(c['source'].encode()).hexdigest() == c['source_sha256'], 'changed cleanup view Source')
        validate([1, c['expected']])
    return rows


def driver():
    original = moves.driver()
    prefix = original.split('fn serialize(')[0]
    suffix = 'fn failure(' + original.split('fn failure(', 1)[1]
    return prefix + r'''
fn boolean(w:&mut Writer,v:bool){if v{put(w,116);put(w,114);put(w,117);put(w,101);}else{put(w,102);put(w,97);put(w,108);put(w,115);put(w,101);}}
fn cell_flag(p:&r::Moves,b:usize,cell:usize)->usize{match r::boundary_state(p,b,cell){Some(v)=>{return v as usize;},None=>{return 255;}};}
fn child(p:&r::Moves,cell:usize,field:usize)->usize{let range=r::cell(p,cell).children;let mut i=0usize;while i<range.count{let id=range.start+i;match r::cell(p,id).field{Some(f)=>{if f==field{return id;}},None=>{}};i=i+1;}return r::cell_count(p);}
fn match_union(p:&r::Moves,id:usize)->usize{let mut i=0usize;while i<r::member_root_count(p){let root=r::member_root(p,i);if root.kind==5&&root.index==id{
    let mut j=0usize;while j<root.unions.count{let at=root.unions.start+j;if r::union_info(p,at).path.count==1{return at;}j=j+1;}
}i=i+1;}return r::union_count(p);}
fn pair(w:&mut Writer,a:usize,b:usize){put(w,91);number(w,a);item(w,b);put(w,93);}
fn serialize(p:&r::Moves)->u8{
    if !valid(p){return 251;}let mut w=Writer{bytes:vec_new::<u8>(),failed:false};put(&mut w,91);number(&mut w,1);put(&mut w,44);put(&mut w,91);let mut i=0usize;
    while i<r::match_arm_count(p){let arm=r::match_arm(p,i);let m=r::match_info(p,arm.owner);let e=anchor(arm.entry);let d=anchor(arm.residual);let x=scope_exit(p,arm.scope);let join=anchor(m.join);
        let root=r::place_cell(p,m.storage);let tag=r::place_cell(p,m.tag);let union_id=match_union(p,arm.owner);
        if union_id>=r::union_count(p)||e>=r::boundary_count(p)||d>=r::boundary_count(p)||x>=r::boundary_count(p)||join>=r::boundary_count(p){return 251;}
        let info=r::union_info(p,union_id);let payload=child(p,root,r::union_path_at(p,info.path.start));
        if payload>=r::cell_count(p){return 251;}comma(&mut w,i);put(&mut w,91);number(&mut w,r::match_syntax(p,arm.owner).keyword.start);item(&mut w,r::match_arm_syntax(p,i).pattern.start);
        put(&mut w,44);let mut bound=false;match arm.binding{Some(_)=>{bound=true;},None=>{}};boolean(&mut w,bound);
        put(&mut w,44);reach(&mut w,p,e);put(&mut w,44);reach(&mut w,p,d);put(&mut w,44);reach(&mut w,p,x);put(&mut w,44);reach(&mut w,p,join);
        put(&mut w,44);put(&mut w,91);number(&mut w,cell_flag(p,e,root));item(&mut w,cell_flag(p,d,root));item(&mut w,cell_flag(p,x,root));item(&mut w,cell_flag(p,join,root));put(&mut w,93);
        put(&mut w,44);pair(&mut w,cell_flag(p,e,tag),cell_flag(p,d,tag));
        put(&mut w,44);pair(&mut w,cell_flag(p,e,payload),cell_flag(p,d,payload));
        put(&mut w,44);put(&mut w,91);let fields=r::type_info(p,info.type_id).fields;let mut j=0usize;
        while j<fields.count{let field=fields.start+j;let member=child(p,payload,field);if member>=r::cell_count(p){return 251;}comma(&mut w,j);put(&mut w,91);number(&mut w,r::field(p,field).name.start);
            item(&mut w,cell_flag(p,e,member));item(&mut w,cell_flag(p,d,member));put(&mut w,93);j=j+1;}put(&mut w,93);
        put(&mut w,44);put(&mut w,91);let children=r::cell(p,root).children;j=0;let mut count=0usize;
        while j<children.count{let cell=children.start+j;if cell!=tag&&cell!=payload{match r::cell(p,cell).field{Some(field)=>{comma(&mut w,count);put(&mut w,91);number(&mut w,r::field(p,field).name.start);
            item(&mut w,cell_flag(p,e,cell));item(&mut w,cell_flag(p,d,cell));put(&mut w,93);count=count+1;},None=>{return 251;}};}j=j+1;}put(&mut w,93);
        put(&mut w,44);pair(&mut w,r::selection_at(p,e,union_id) as usize,r::selection_at(p,d,union_id) as usize);
        put(&mut w,44);put(&mut w,91);j=0;while j<fields.count{comma(&mut w,j);put(&mut w,91);number(&mut w,r::field(p,fields.start+j).name.start);
            put(&mut w,44);boolean(&mut w,r::member_possible(p,e,union_id,j));put(&mut w,44);boolean(&mut w,r::member_possible(p,d,union_id,j));put(&mut w,93);j=j+1;}put(&mut w,93);
        let mut at_entry=255usize;let mut at_residual=255usize;let mut at_exit=255usize;
        match arm.binding{Some(place)=>{at_entry=flag(p,e,place);at_residual=flag(p,d,place);at_exit=flag(p,x,place);},None=>{}};
        put(&mut w,44);put(&mut w,91);number(&mut w,at_entry);item(&mut w,at_residual);item(&mut w,at_exit);put(&mut w,93);put(&mut w,93);i=i+1;
    }
    put(&mut w,93);put(&mut w,93);if w.failed{return 252;}return io_write_output(&w.bytes);
}
''' + suffix


def validate(raw):
    require(type(raw) is list and len(raw) == 2 and type(raw[0]) is int and raw[0] == 1
            and type(raw[1]) is list, 'wrong cleanup view format')
    for row in raw[1]:
        require(type(row) is list and len(row) == 15, 'wrong cleanup view row')
        require(all(type(row[i]) is int and row[i] >= 0 for i in (0, 1)), 'wrong cleanup view identity')
        require(all(type(row[i]) is bool for i in range(2, 7)), 'wrong cleanup view reachability')
        for at, size in [(7, 4), (8, 2), (9, 2), (12, 2), (14, 3)]:
            require(type(row[at]) is list and len(row[at]) == size, 'wrong state column')
            require(all(type(v) is int and v in (0, 1, 2, 255) for v in row[at]), 'wrong state value')
        for at in (10, 11, 13):
            require(type(row[at]) is list, 'wrong path table')
            for path in row[at]:
                require(type(path) is list and len(path) == 3 and type(path[0]) is int and path[0] >= 0,
                        'wrong field identity')
                kind = bool if at == 13 else int
                require(all(type(v) is kind for v in path[1:]), 'wrong path state type')
                if at != 13:
                    require(all(v in (0, 1, 2) for v in path[1:]), 'wrong path state')
            require(len({p[0] for p in row[at]}) == len(row[at]), 'duplicate field identity')
    require(len({row[1] for row in raw[1]}) == len(raw[1]), 'duplicate arm identity')
    return raw[1]


def controls(c, raw):
    changes = []
    for at, value in [(0, 0), (1, 0), (2, True), (3, False), (4, False), (5, False), (6, False),
                      (7, [1, 1, 0, 0]), (8, [0, 0]), (9, [0, 0]), (10, []), (11, []),
                      (12, [0, 0]), (13, []), (14, [2, 2, 2]), (3, 1)]:
        bad = copy.deepcopy(raw); bad[1][0][at] = value
        changes.append((f'wrong-{at}-{type(value).__name__}', bad))
    for at in (10, 11, 13):
        bad = copy.deepcopy(raw); bad[1][0][at].reverse(); changes.append((f'reordered-fields-{at}', bad))
        bad = copy.deepcopy(raw); bad[1][0][at].append(copy.deepcopy(bad[1][0][at][0]))
        changes.append((f'duplicate-field-{at}', bad))
    bad = copy.deepcopy(raw); bad[1].pop(); changes.append(('missing-arm', bad))
    bad = copy.deepcopy(raw); bad[1].append(copy.deepcopy(bad[1][0])); changes.append(('duplicate-arm', bad))
    for name, bad in changes:
        try:
            require(protocol.exact(validate(bad), c['expected']), 'corrupted cleanup view')
        except (ValueError, TypeError, IndexError, KeyError):
            continue
        raise ValueError('accepted corrupted cleanup view: ' + name)
    return [name for name, _ in changes]


def accept(recorder, compiler, cc, result):
    result.update(status='incomplete', residual_views_verified=False, action_execution_verified=False,
                  cleanup_execution_verified=False, capability_flow_verified=False, cases=[], controls=[])
    root = recorder.directory / 'named-match-cleanup-views'; root.mkdir()
    project = root / 'query'; project.mkdir(); isolated = root / 'standalone'; isolated.mkdir()
    (project / 'main.cappu').write_text(driver(), encoding='utf-8', newline='\n')
    manifest = project / 'cappu.toml'
    manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler=' + json.dumps(COMPILER_MANIFEST.as_posix()) + '\n', encoding='utf-8')
    binary = project / ('query.exe' if os.name == 'nt' else 'query')
    recorder.run([compiler, 'build', manifest, '-o', binary, '--cc', cc, *QUERY_BUILD])
    copied = isolated / binary.name; shutil.copy2(binary, copied)
    result.update(c_sha256=digest(binary.with_suffix('.c')), binary_sha256=digest(copied), manifest_sha256=digest(FIXTURES))
    for c in fixtures():
        folder = root / c['id']; folder.mkdir(); source = folder / 'source.cappu'; source.write_bytes(c['source'].encode())
        seen = []
        for mode, command in [('vm', [compiler, 'run', manifest]), ('native', [copied])]:
            target = folder / (mode + '.json')
            out = recorder.run([*command, '--input', source, '--output', target, '--fuel', str(c['fuel'])], cwd=isolated,
                               env={**os.environ, 'PATH': ''} if mode == 'native' else None)
            expected = dict(phase=0, code=0, position=position(c['source'].encode(), 0))
            require(protocol.exact(protocol.decode(out), protocol.returned(expected)), c['id'] + ' wrong diagnostic')
            require(target.is_file(), c['id'] + ' missing cleanup view')
            raw = protocol.decode(target.read_text(encoding='utf-8'))
            require(protocol.exact(validate(raw), c['expected']), c['id'] + ' differs from frozen residual view')
            if mode == 'native' and c['id'] == 'C3180':
                result['controls'] = controls(c, raw)
            seen.append((protocol.decode(out), raw))
        require(protocol.exact(seen[0], seen[1]), 'VM/native cleanup views differ')
        result['cases'].append(dict(id=c['id'], source_sha256=digest(source), output_sha256=digest(folder / 'native.json')))
    result.update(status='passed', residual_views_verified=True)


def main(argv=None):
    import verify
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--cappu', required=True, type=Path); p.add_argument('--cc')
    p.add_argument('--output', type=Path); p.add_argument('--timeout', type=float, default=900)
    args = p.parse_args(argv)
    if args.timeout <= 0:
        p.error('--timeout must be positive')
    def run(ctx):
        tool = args.cappu.resolve()
        if not tool.is_file():
            raise verify.Failure('tool_missing', 'Stage 0 missing', incomplete=True)
        ctx.report.update(compiler_sha256=digest(tool), named_match_cleanup_views={})
        accept(ctx.recorder, tool, ctx.cc, ctx.report['named_match_cleanup_views'])
    previous = os.environ.get('CC')
    try:
        if args.cc:
            os.environ['CC'] = args.cc
        report = verify.run_gates((args.output or ROOT / 'build/named-match-cleanup-views' / uuid.uuid4().hex).resolve(),
            args.timeout, gates=(verify.Gate('named-match-cleanup-views', run, tools=('cc',)),), complete_acceptance=False)
    finally:
        if previous is None:
            os.environ.pop('CC', None)
        else:
            os.environ['CC'] = previous
    print('Match cleanup views', report['status'], '(Action/cleanup execution pending)')
    return {'passed': 0, 'failed': 1, 'incomplete': 2}[report['status']]


if __name__ == '__main__':
    raise SystemExit(main())
