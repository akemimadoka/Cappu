"""Check the shared evaluation producer and a separately compiled read-only consumer.

This observes ordering and owner boundaries, not generated resource cleanup.
"""
import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from compiler import verify_scalar_reference as protocol
from compiler.verify_lexer import COMPILER_MANIFEST, digest, position, QUERY_BUILD

FIXTURES = ROOT / 'compiler/fixtures/resource-cleanup/evaluation-plan.json'
MATCH_FIXTURES = ROOT / 'compiler/fixtures/variants/match-plan.json'
TABLES = [('actions', 'a', 192), ('boundaries', 'b', 96), ('places', 'p', 32),
          ('functions', 'f', 16), ('locals', 'l', 32),
          ('cases', 'c', 16), ('arms', 'm', 16), ('matches', 'x', 8)]
KEYS = 'abcdefghij'


def require(value, message):
    if not value:
        raise ValueError(message)


def fixtures():
    data = protocol.decode(FIXTURES.read_text(encoding='utf-8'))
    require(type(data.get('schema')) is int and data['schema'] == 1
            and data.get('component') == 'shared-evaluation-plan', 'wrong plan scope')
    rows = data['cases']
    require([c['id'] for c in rows] == [f'plan-{i:02}' for i in range(30)], 'missing plan cases')
    require(len({c['name'] for c in rows}) == len(rows), 'duplicate plan case')
    return rows


def match_fixtures():
    data = protocol.decode(MATCH_FIXTURES.read_text(encoding='utf-8'))
    require(type(data.get('schema')) is int and data['schema'] == 1 and data.get('component') == 'shared-match-plan'
            and data.get('scope') == 'resource-plan-match-actions', 'wrong match plan scope')
    rows = data['cases']
    require([c['id'] for c in rows] == [f'C{i}' for i in range(3600, 3609)], 'missing match plan cases')
    require(len({c['name'] for c in rows}) == len(rows), 'duplicate match plan case')
    return rows


def encode(case):
    header = bytearray([len(case['grants'])])
    for g in case['grants']:
        header += struct.pack('<IB', g['function'], g['operation'])
    require(len(header) <= 321, 'grant transport overflow')
    return bytes(header) + bytes(321 - len(header)) + case['source'].encode('utf-8')


def driver():
    fields = ['error:Option<typed::Diagnostic>', 'counts:Row']
    values = ['error:None', 'counts:row(plan::action_count(&p),plan::step_count(&p),r::boundary_count(&p.checked),plan::place_count(&p),r::function_count(&p.checked),r::local_count(&p.checked),plan::path_count(&p),r::match_case_count(&p.checked),r::match_arm_count(&p.checked),r::match_count(&p.checked))']
    empty = ['error:Some(e)', 'counts:zero()']
    limits = []
    counters = {'actions': 'plan::action_count(&p)', 'boundaries': 'r::boundary_count(&p.checked)',
                'places': 'plan::place_count(&p)', 'functions': 'r::function_count(&p.checked)',
                'locals': 'r::local_count(&p.checked)', 'cases': 'r::match_case_count(&p.checked)',
                'arms': 'r::match_arm_count(&p.checked)', 'matches': 'r::match_count(&p.checked)'}
    for name, prefix, cap in TABLES:
        limits.append(counters[name] + '>' + str(cap))
        for i in range(cap):
            fields.append(f'{prefix}{i}:Row')
            values.append(f'{prefix}{i}:q_{prefix}(&p,{i})')
            empty.append(f'{prefix}{i}:zero()')
    limits.append('plan::path_count(&p)>96')
    for i in range(96):
        fields.append(f'z{i}:usize')
        values.append(f'z{i}:q_z(&p,{i})')
        empty.append(f'z{i}:0')
    summary = ['error:None', 'counts:row(plan::action_count(p),plan::step_count(p),r::boundary_count(&p.checked),plan::place_count(p),r::function_count(&p.checked),r::local_count(&p.checked),plan::path_count(p),r::state_count(&p.checked),r::cell_count(&p.checked),valid)'] + empty[2:]
    return '''import compiler::resource_plan as plan;import compiler::resource_flow as r;
import compiler::typed as typed;import compiler::source as text;
struct Row{a:usize,b:usize,c:usize,d:usize,e:usize,f:usize,g:usize,h:usize,i:usize,j:usize}
struct Output{''' + ','.join(fields) + '''}
fn row(a:usize,b:usize,c:usize,d:usize,e:usize,f:usize,g:usize,h:usize,i:usize,j:usize)->Row{return Row{a:a,b:b,c:c,d:d,e:e,f:f,g:g,h:h,i:i,j:j};}
fn zero()->Row{return row(0,0,0,0,0,0,0,0,0,0);}
fn flag(x:bool)->usize{if x{return 1;}return 0;}
fn id(x:Option<usize>)->usize{match x{Some(n)=>{return n+1;},None=>{return 0;},};}
fn q_a(p:&plan::Program,i:usize)->Row{
 if i>=plan::action_count(p){return zero();}let a=plan::action(p,i);
 if a.kind==3{let b=r::anchor(&p.checked,a.index);return row(3,b.kind as usize,a.index,a.function,b.scope,a.byte_offset,id(b.statement),id(b.value),id(b.place),flag(r::boundary(&p.checked,a.index).reachable));}
 if a.kind==2{let n=r::node(&p.checked,a.index);return row(2,0,a.index,a.function,0,a.byte_offset,n.kind as usize,n.start,n.end,id(r::value(&p.checked,a.index).place));}
 let s=plan::instruction(p,a.index);let mut value=row(1,s.op as usize,s.node,s.function,s.label,s.byte_offset,0,0,0,a.index);
 if s.op!=4 && s.op!=6 && s.op!=10 && s.op!=13{let n=r::node(&p.checked,s.node);value.g=n.kind as usize;value.h=n.start;value.i=n.end;}
 return value;
}
fn q_b(p:&plan::Program,i:usize)->Row{
 if i>=r::boundary_count(&p.checked){return zero();}let b=r::anchor(&p.checked,i);
 return row(id(plan::boundary_action(p,i)),b.kind as usize,b.function,b.scope,id(b.statement),id(b.value),id(b.place),b.at,flag(r::boundary(&p.checked,i).reachable),0);
}
fn q_p(p:&plan::Program,i:usize)->Row{
 if i>=plan::place_count(p){return zero();}let x=plan::place(p,i);let mut value=row(x.kind as usize,x.root,x.parent,x.path.start,x.path.count,x.type_id,0,0,0,0);
 match plan::source_place(p,i){Some(s)=>{let real=r::place_info(&p.checked,s);value.g=s+1;value.h=real.kind as usize;value.i=real.root;value.j=r::place_depth(&p.checked,s);},None=>{},};return value;
}
fn q_f(p:&plan::Program,i:usize)->Row{
 if i>=r::function_count(&p.checked){return zero();}let s=plan::function_steps(p,i);let a=plan::function_actions(p,i);let f=r::signature(&p.checked,i);
 return row(s.start,s.count,a.start,a.count,flag(r::external(&p.checked,i)),f.body,f.parameters.start,f.parameters.count,f.name.start,f.name.end);
}
fn q_l(p:&plan::Program,i:usize)->Row{
 if i>=r::local_count(&p.checked){return zero();}let x=r::local(&p.checked,i);let mut value=row(id(plan::local_place(p,i)),x.statement,x.function,x.type_id,0,0,0,0,0,0);
 match plan::local_place(p,i){Some(s)=>{let real=r::place_info(&p.checked,s);value.e=real.kind as usize;value.f=real.root;value.g=id(real.parent);},None=>{},};return value;
}
fn q_c(p:&plan::Program,i:usize)->Row{
 if i>=r::match_case_count(&p.checked){return zero();}let x=r::match_case(&p.checked,i);let t=r::tag_case(&p.checked,x.case_id);
 return row(x.owner,x.case_id,x.arm,t.value,flag(t.negative),flag(x.reachable),t.member,0,0,0);
}
fn q_m(p:&plan::Program,i:usize)->Row{
 if i>=r::match_arm_count(&p.checked){return zero();}let a=r::match_arm(&p.checked,i);
 return row(a.owner,a.scope,id(a.entry),id(a.residual),id(a.binding),id(a.member),0,0,0,0);
}
fn q_x(p:&plan::Program,i:usize)->Row{
 if i>=r::match_count(&p.checked){return zero();}let m=r::match_info(&p.checked,i);
 return row(m.expression,m.operand,m.storage,m.tag,id(m.transfer),id(m.join),0,0,0,0);
}
fn q_z(p:&plan::Program,i:usize)->usize{if i<plan::path_count(p){return plan::path_step(p,i);}return 0;}
fn u32_at(raw:&Vec<u8>,at:usize)->usize{return (vec_get_copy(raw,at) as usize)+(vec_get_copy(raw,at+1) as usize)*256+(vec_get_copy(raw,at+2) as usize)*65536+(vec_get_copy(raw,at+3) as usize)*16777216;}
fn failed(e:typed::Diagnostic)->Output{return Output{''' + ','.join(empty) + '''};}
fn failure(code:u8)->Output{return failed(typed::Diagnostic{phase:255,code:code,position:text::Position{byte_offset:0,line:1,column:1}});}
fn summary(p:&plan::Program)->Output{
 let mut i=0usize;let mut steps=0usize;let mut actions=0usize;let mut valid=1usize;
 while i<r::function_count(&p.checked){let s=plan::function_steps(p,i);let a=plan::function_actions(p,i);
  if s.start!=steps || a.start!=actions{valid=0;}steps=steps+s.count;actions=actions+a.count;i=i+1;}
 if steps!=plan::step_count(p) || actions!=plan::action_count(p){valid=0;}
 return Output{''' + ','.join(summary) + '''};
}
fn main()->Output{
 let mut raw=vec_new::<u8>();let status=io_read_input(&mut raw);if status!=0{return failure(status);}
 if vec_len(&raw)<321 || vec_get_copy(&raw,0)>65{return failure(253);}
 let mut grants=vec_new::<r::Grant>();let mut i=0usize;
 let mut count=vec_get_copy(&raw,0) as usize;if count==65{count=0;}
 while i<count{let g=r::Grant{function:u32_at(&raw,1+i*5),operation:vec_get_copy(&raw,5+i*5)};match vec_try_push(&mut grants,g){None=>{},Some(_)=>{return failure(252);},};i=i+1;}
 let mut bytes=vec_new::<u8>();i=321;while i<vec_len(&raw){match vec_try_push(&mut bytes,vec_get_copy(&raw,i)){None=>{},Some(_)=>{return failure(252);},};i=i+1;}
 match text::from_bytes(bytes){Err(_)=>{return failure(254);},Ok(source)=>{match plan::analyze(source,64,&grants){
  Err(e)=>{return failed(e);},Ok(p)=>{if vec_get_copy(&raw,0)==65{return summary(&p);}if ''' + '||'.join(limits) + '''{return failure(251);}return Output{''' + ','.join(values) + '''};},}}};
}'''


def validate(case, value):
    require(value['error'] == {'None': True}, f"{case['id']}: expected checked plan: {value['error']}")
    counts = value['counts']
    require(set(counts) == set(KEYS) and all(type(x) is int and x >= 0 for x in counts.values()), 'invalid plan counters')
    require(counts['e'] == len(case['functions']), 'function identities changed')
    sizes = dict(actions=counts['a'], boundaries=counts['c'], places=counts['d'], functions=counts['e'], locals=counts['f'],
                 cases=counts['h'], arms=counts['i'], matches=counts['j'])
    tables = {}
    zero = dict.fromkeys(KEYS, 0)
    expected_keys = {'error', 'counts'}
    for name, prefix, cap in TABLES:
        require(sizes[name] <= cap, 'plan consumer capacity exceeded')
        tables[name] = []
        for i in range(cap):
            key = f'{prefix}{i}'; expected_keys.add(key); row = value[key]
            require(set(row) == set(KEYS) and all(type(x) is int and x >= 0 for x in row.values()), 'invalid observation row')
            if i < sizes[name]:
                tables[name].append(row)
            else:
                require(row == zero, 'nonzero observation padding')
    paths = []
    require(counts['g'] <= 96, 'path capacity exceeded')
    for i in range(96):
        key = f'z{i}'; expected_keys.add(key); x = value[key]
        require(type(x) is int and x >= 0, 'invalid field ID')
        if i < counts['g']:
            paths.append(x)
        else:
            require(x == 0, 'nonzero path padding')
    require(set(value) == expected_keys, 'unexpected plan observation field')
    source = case['source'].encode('utf-8')
    events = [[] for _ in case['functions']]
    seen_steps = []; seen_boundaries = {}; step_start = action_start = 0
    for f, function in enumerate(tables['functions']):
        require((function['a'], function['c']) == (step_start, action_start), 'noncontiguous function ranges')
        if function['e']:
            require(function['b'] == function['d'] == 0, 'external declaration emitted body')
        group = tables['actions'][action_start:action_start + function['d']]
        require(len(group) == function['d'], 'action range escapes owner')
        labels = {a['e'] for a in group if a['a'] == 1 and a['b'] == 4}
        case_tests = []
        previous = None
        for offset, a in enumerate(group):
            require(a['d'] == f and a['f'] <= len(source), 'action owner or Source position changed')
            # Match case tests (op 13) carry an evaluation_input case ID, not a Node.
            noded = a['a'] == 2 or (a['a'] == 1 and a['b'] != 13)
            if noded:
                require(a['h'] <= a['i'] <= len(source), 'node Source range escaped owner')
            text = source[a['h']:a['i']].decode('utf-8') if noded else ''
            # A call node is anchored at its opening parenthesis, rather than
            # at the separately bound callee identifier. Keep that byte range
            # intact and render the preceding identifier for the fixed oracle.
            if noded and a['g'] == 4:
                require(text == '(', 'call lost its opening-parenthesis anchor')
                callee = re.search(rb'[A-Za-z_][A-Za-z_0-9]*$', source[:a['h']].rstrip())
                require(callee is not None, 'call has no source callee')
                text = callee.group().decode('ascii')
            if a['a'] == 1:
                require(a['j'] == len(seen_steps), 'step view differs from action filtering')
                seen_steps.append(a)
                op = a['b']
                if op == 1:
                    token = f"E{a['g']}:{text}"
                    require(a['f'] == a['h'], 'evaluation lost original byte position')
                elif op in {2, 3, 4, 8, 9, 10, 13}:
                    token = {2:'A',3:'O',4:'L',8:'S',9:'F',10:'J',13:'C'}[op] + str(a['e'])
                    if op == 13:
                        # node is an Input.cases entry (= Checked match_case index).
                        require(a['c'] < sizes['cases'], 'case test names an absent case entry')
                        tested = tables['cases'][a['c']]
                        require(tested['f'] == 1, 'case test names an unreachable case')
                        token += '=' + ('-' if tested['e'] else '') + str(tested['d'])
                        case_tests.append((offset, a['c'], a['e']))
                    if op in {2,3,9,10,13}:
                        require(a['e'] in labels, 'branch targets absent Core label')
                    if op == 8:
                        require(a['e'] < sizes['locals'] and tables['locals'][a['e']]['c'] == f, 'store targets foreign local')
                else:
                    require(op in {5,6,7,11,12,14}, 'unknown Core opcode')
                    token = {5:'R',6:'V',7:'D',11:'P:'+text,12:'W',14:'X'}[op]
                    if op in {11,12}:
                        require(a['e'] < sizes['places'], 'projection targets absent Place')
                    if op == 5:
                        require(previous is not None and previous['a'] == 3 and previous['b'] == 3, 'return terminator precedes cleanup boundary')
                events[f].append(token)
            elif a['a'] == 2:
                require(previous is not None and previous['a'] == 1, 'return reservation precedes evaluation')
                events[f].append('T:' + text)
                require(offset+1 < len(group) and group[offset+1]['a'] == 3 and group[offset+1]['b'] == 3
                        and group[offset+1]['h'] == a['c']+1, 'return value not reserved before its exact boundary')
            else:
                require(a['a'] == 3 and a['c'] < sizes['boundaries'], 'unknown action or boundary')
                require(a['c'] not in seen_boundaries, 'duplicate static Boundary action')
                seen_boundaries[a['c']] = action_start + offset
                b = tables['boundaries'][a['c']]
                actual = (a['b'],a['d'],a['e'],a['f'],a['g'],a['h'],a['i'],a['j'])
                expected = (b['b'],b['c'],b['d'],b['h'],b['e'],b['f'],b['g'],b['i'])
                require(actual == expected, 'Boundary action detached from Checked owner')
                events[f].append('B' + str(a['b']))
            previous = a
        check_cases(group, case_tests, tables)
        require(sum(a['a'] == 1 for a in group) == function['b'], 'wrong function step count')
        step_start += function['b']; action_start += function['d']
    require(step_start == counts['b'] and action_start == counts['a'], 'unowned plan tail')
    require(events == case['functions'], f"{case['id']}: action order differs: {events!r}")
    for i, b in enumerate(tables['boundaries']):
        require(b['i'] in {0,1} and b['h'] <= len(source), 'invalid checked Boundary')
        require(b['a'] == seen_boundaries.get(i, -1)+1, 'Boundary mapping differs from action stream')
        if b['i']:
            require(b['a'] != 0, 'reachable Boundary has no planned location')
    full_paths = []
    for i, p in enumerate(tables['places']):
        require(p['c'] <= i and p['d']+p['e'] <= len(paths), 'invalid projection chain')
        require(p['g'] > 0 and (p['a'],p['b']) == (p['h'],p['i']), 'projection lost real root identity')
        prefix = full_paths[p['c']-1] if p['c'] else []
        full_paths.append(prefix + paths[p['d']:p['d']+p['e']])
        require(len(full_paths[-1]) == p['j'], 'relative projection paths changed real depth')
    observed_places = [[p['a'],p['b'],full_paths[i]] for i,p in enumerate(tables['places'])]
    require(observed_places == case['places'], 'projection identities or field order differ')
    for i, local in enumerate(tables['locals']):
        require(local['a'] > 0 and (local['e'],local['f'],local['g']) == (2,i,0), 'local lost Checked root')
    return tables


def check_cases(group, case_tests, tables):
    # Each case test belongs to the match whose op 14 follows it, jumps to the
    # label whose arm entry (B11) is that case's arm, and the tests of one match
    # cover exactly its reachable cases, each once.
    label_at = {a['e']: i for i, a in enumerate(group) if a['a'] == 1 and a['b'] == 4}
    seen = {}
    for offset, entry, label in case_tests:
        case = tables['cases'][entry]
        trap = next((i for i in range(offset + 1, len(group)) if group[i]['a'] == 1 and group[i]['b'] == 14), None)
        require(trap is not None and all(group[i]['a'] == 1 and group[i]['b'] == 13 for i in range(offset + 1, trap)),
                'case test is not followed by its match trap')
        require(case['a'] < len(tables['matches']) and tables['matches'][case['a']]['a'] == group[trap]['c'],
                'case test belongs to another match')
        require(case['c'] < len(tables['arms']) and tables['arms'][case['c']]['a'] == case['a'], 'case arm belongs to another match')
        start = label_at.get(label)
        require(start is not None and start + 1 < len(group), 'case jumps to an absent arm label')
        entry_action = group[start + 1]
        require(entry_action['a'] == 3 and entry_action['b'] == 11 and entry_action['c'] + 1 == tables['arms'][case['c']]['c'],
                'case jumps to another arm')
        require(entry not in seen, 'case tested twice')
        seen[entry] = case['a']
    for i, case in enumerate(tables['cases']):
        if case['f'] and tables['matches'][case['a']]['e'] and any(
                a['a'] == 3 and a['c'] + 1 == tables['matches'][case['a']]['e'] for a in group):
            require(i in seen, 'reachable case has no test')


def check(case, raw):
    decoded = protocol.decode(raw)
    require(protocol.exact(decoded, protocol.returned(decoded.get('value'))), 'invalid plan result protocol')
    return validate(case, decoded['value'])


def empty_value(error, counts=None):
    zero=dict.fromkeys(KEYS,0)
    value=dict(error=error,counts=counts if counts is not None else zero.copy())
    for _,prefix,cap in TABLES:
        value.update({f'{prefix}{i}':zero.copy() for i in range(cap)})
    value.update({f'z{i}':0 for i in range(96)})
    return value


def upstream_rejections():
    from compiler import verify_resource_flow as flow, verify_resource_handoff as handoff
    return [c for c in flow.fixtures()+handoff.fixtures() if 'error' in c['expected']]


def owner_controls(recorder, compiler, cc, root, manifest):
    cases = []
    for module, owner in [('resource_storage','Prepared'),('resource_contracts','Contracts'),('resource_moves','Moves')]:
        cases.append((owner, f'import compiler::{module} as other;fn bad(p:other::{owner}){{let _=plan::lower(p);}}', 'E2001'))
    cases += [
        ('replace-checked', 'fn bad(p:&mut plan::Program,q:r::Checked){p.checked=q;}', 'E1012'),
        ('move-checked', 'fn bad(p:plan::Program){let _=plan::lower(p.checked);}', 'E1012'),
        ('mutably-borrow-checked', 'fn touch(p:&mut r::Checked){}fn bad(p:&mut plan::Program){touch(&mut p.checked);}', 'E1012'),
        ('private-plan', 'import compiler::evaluation_plan as ep;fn bad(){let _=ep::Plan{steps:vec_new::<usize>()};}', 'E1012'),
        ('private-input', 'import compiler::evaluation_input as ep;fn bad(){let _=ep::Input{nodes:vec_new::<usize>()};}', 'E1012'),
        ('legacy-backend', 'import compiler::c11_aggregate as c;fn bad(p:&plan::Program){let _=c::emit(p);}', 'E2001'),
        ('private-program', 'fn bad(p:r::Checked){let _=plan::Program{checked:p};}', 'E1012'),
    ]
    for name, body, code in cases:
        folder = root/name; folder.mkdir()
        (folder/'main.cappu').write_text('import compiler::resource_plan as plan;import compiler::resource_flow as r;'+body+'fn main(){}', encoding='utf-8')
        m = folder/'cappu.toml';m.write_bytes(manifest.read_bytes());target=folder/'forbidden.exe'
        for command in ([compiler,'check',m],[compiler,'build',m,'-o',target,'--cc',cc, *QUERY_BUILD]):
            out=recorder.run(command,expected=1)
            require('error['+code+']' in out and not target.exists() and not target.with_suffix('.c').exists(), name+': invalid owner produced output')
    return [name for name,_,_ in cases]


def vm_queries(recorder, compiler, manifest, standalone, queries):
    """Run independent, immutable query inputs against one checked program.

    The query protocol has no stderr output. Reject it explicitly now that the
    transport separates streams, so a valid stdout result cannot hide errors.
    Native queries and their PATH isolation remain separate observations.
    """
    start = len(recorder.commands)
    outputs = recorder.run_batch(compiler, manifest, [
        (['--input', path, '--fuel', str(fuel)], {'separate_stderr': True})
        for path, fuel in queries
    ], cwd=standalone)
    records = [r for r in recorder.commands[start:] if not r.get('batch_transport')]
    require(len(outputs) == len(queries) == len(records), 'missing VM query observation')
    for record in records:
        stderr = recorder.directory / record['stderr_log']
        require(not stderr.read_bytes(), 'unexpected VM query stderr: ' + str(stderr))
    return outputs


def accept(recorder, compiler, cc, result):
    result.update(status='incomplete',plan_consumer_verified=False,cleanup_verified=False,
                  user_resource_codegen_verified=False,compiler_sha256=digest(compiler),
                  manifest_sha256=digest(FIXTURES),match_manifest_sha256=digest(MATCH_FIXTURES),cases=[],controls=[],rejections=[],scale=[])
    root=recorder.directory/'evaluation-plan';root.mkdir();project=root/'consumer';project.mkdir()
    (project/'main.cappu').write_text(driver(),encoding='utf-8',newline='\n')
    manifest=project/'cappu.toml'
    manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler='+json.dumps(COMPILER_MANIFEST.as_posix())+'\n',encoding='utf-8')
    target=project/'query.exe';recorder.run([compiler,'build',manifest,'-o',target,'--cc',cc, *QUERY_BUILD])
    standalone=root/'standalone';standalone.mkdir();copied=standalone/target.name;shutil.copy2(target,copied)
    result['consumer']=dict(binary_sha256=digest(copied),c_sha256=digest(target.with_suffix('.c')))
    prepared = []
    for case in [*fixtures(),*match_fixtures()]:
        folder=root/case['id'];folder.mkdir();path=folder/'input.bin';path.write_bytes(encode(case))
        source=folder/'source.cappu';source.write_bytes(case['source'].encode('utf-8'))
        recorder.run([compiler,'check',source],kind='decision_mismatch')
        prepared.append((case, folder, path))
    vm_outputs = vm_queries(recorder, compiler, manifest, standalone, [(path, 50000000) for _, _, path in prepared])
    for (case, folder, path), vm_raw in zip(prepared, vm_outputs):
        outputs=[]
        for mode,command in [('vm',[compiler,'run',manifest]),('native',[copied])]:
            raw=vm_raw if mode=='vm' else recorder.run([*command,'--input',path,'--fuel','50000000'],cwd=standalone,
                                                       env={**os.environ,'PATH':''})
            (folder/(mode+'.json')).write_text(raw,encoding='utf-8',newline='\n');check(case,raw);outputs.append(protocol.decode(raw))
        require(protocol.exact(*outputs),'VM/native plan differs')
        value=outputs[1]['value']
        # Each control must be rejected by the same semantic checker used above.
        tests=[i for i in range(value['counts']['a']) if value[f'a{i}']['a']==1 and value[f'a{i}']['b']==13]
        mutations=['drop-action','swap-first-two','bad-position','bad-boundary-map','bool-counter']
        if tests:mutations+=['retarget-case','other-case','case-out-of-range']
        for mutation in mutations:
            bad=copy.deepcopy(value)
            if mutation=='drop-action':bad['counts']['a']-=1
            elif mutation=='swap-first-two':
                bad['a0'],bad['a1']=bad['a1'],bad['a0']
            elif mutation=='bad-position':bad['a0']['f']=len(case['source'].encode())+1
            elif mutation=='bad-boundary-map':
                mapped=next(i for i in range(value['counts']['c']) if value[f'b{i}']['a'])
                bad[f'b{mapped}']['a']=0
            elif mutation=='retarget-case':
                # Send the first case test to a label that is not its arm.
                row=bad[f'a{tests[0]}'];labels=sorted({value[f'a{i}']['e'] for i in range(value['counts']['a'])
                    if value[f'a{i}']['a']==1 and value[f'a{i}']['b']==4} - {row['e']});row['e']=labels[0]
            elif mutation=='other-case':
                row=bad[f'a{tests[0]}'];row['c']=next(i for i in range(value['counts']['h']) if i!=row['c'])
            elif mutation=='case-out-of-range':bad[f'a{tests[0]}']['c']=999999
            else:bad['counts']['a']=True
            try:validate(case,bad)
            except (ValueError,IndexError,KeyError):result['controls'].append(case['id']+'-'+mutation)
            else:raise ValueError('accepted '+mutation)
        result['cases'].append(dict(id=case['id'],status='passed',input_sha256=digest(path),output_sha256=digest(folder/'native.json')))
    result['owner_controls']=owner_controls(recorder,compiler,cc,root,manifest)
    prepared = []
    for case in upstream_rejections():
        folder=root/('rejected-'+case['id']);folder.mkdir();path=folder/'input.bin';path.write_bytes(encode(case))
        prepared.append((case, folder, path))
    vm_outputs = vm_queries(recorder, compiler, manifest, standalone, [(path, 50000000) for _, _, path in prepared])
    for (case, folder, path), vm_raw in zip(prepared, vm_outputs):
        e=case['expected']['error'];expected=protocol.returned(empty_value({'Some':dict(phase=e['phase'],code=e['code'],position=position(case['source'].encode(),e['byte_offset']))}))
        for mode,command in [('vm',[compiler,'run',manifest]),('native',[copied])]:
            raw=vm_raw if mode=='vm' else recorder.run([*command,'--input',path,'--fuel','50000000'],cwd=standalone,
                                                       env={**os.environ,'PATH':''})
            (folder/(mode+'.json')).write_text(raw,encoding='utf-8',newline='\n')
            require(protocol.exact(protocol.decode(raw),expected),'upstream diagnostic changed: '+case['id'])
        result['rejections'].append(dict(id=case['id'],status='passed',input_sha256=digest(path)))
    from compiler import verify_resource_handoff as handoff
    prepared = []
    for case,count in zip(handoff.scale_cases(),(1,120,300)):
        folder=root/('scale-'+str(count));folder.mkdir();path=folder/'input.bin'
        # Reserved transport value 65 asks for a bounded summary without grants.
        encoded=bytearray(encode(case));encoded[0]=65;path.write_bytes(encoded)
        prepared.append((case, count, folder, path))
    vm_outputs = vm_queries(recorder, compiler, manifest, standalone, [(path, case['fuel']) for case, _, _, path in prepared])
    for (case, count, folder, path), vm_raw in zip(prepared, vm_outputs):
        expected=protocol.returned(empty_value({'None':True},dict(zip(KEYS,(24*count,14*count,10*count,0,count,4*count,0,130*count,13*count,1)))))
        for mode,command in [('vm',[compiler,'run',manifest]),('native',[copied])]:
            raw=vm_raw if mode=='vm' else recorder.run([*command,'--input',path,'--fuel',str(case['fuel'])],cwd=standalone,
                                                       env={**os.environ,'PATH':''})
            (folder/(mode+'.json')).write_text(raw,encoding='utf-8',newline='\n')
            require(protocol.exact(protocol.decode(raw),expected),'plan scale counts or ranges changed')
        result['scale'].append(dict(functions=count,status='passed',source_sha256=hashlib.sha256(case['source'].encode()).hexdigest(),input_sha256=digest(path)))
    result.update(status='passed',plan_consumer_verified=True)


def main(argv=None):
    import verify
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--cappu',type=Path,required=True)
    parser.add_argument('--cc');parser.add_argument('--output',type=Path);parser.add_argument('--timeout',type=float,default=600)
    args=parser.parse_args(argv)
    if args.timeout<=0:parser.error('--timeout must be positive')
    def run(ctx):
        compiler=args.cappu.resolve()
        if not compiler.is_file():raise verify.Failure('tool_missing','Stage 0 executable missing',incomplete=True)
        ctx.report['evaluation_plan']={};accept(ctx.recorder,compiler,ctx.cc,ctx.report['evaluation_plan'])
    previous=os.environ.get('CC')
    try:
        if args.cc:os.environ['CC']=args.cc
        report=verify.run_gates((args.output or ROOT/'build/evaluation-plan'/uuid.uuid4().hex).resolve(),args.timeout,
                               gates=(verify.Gate('evaluation-plan',run,tools=('cc',)),),complete_acceptance=False)
    finally:
        if previous is None:os.environ.pop('CC',None)
        else:os.environ['CC']=previous
    print('Evaluation plan',report['status'],'(producer/consumer, not cleanup execution)',flush=True)
    return {'passed':0,'failed':1,'incomplete':2}[report['status']]


if __name__=='__main__':
    raise SystemExit(main())
