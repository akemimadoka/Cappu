"""Check resource signature ASTs and their closed semantic entry points."""

import argparse
import copy
import os
from pathlib import Path
import shutil
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from compiler import verify_aggregate_parser as aggregate
from compiler import verify_scalar_reference as protocol
from compiler import verify_c11, verify_aggregate_c11
from compiler.verify_lexer import COMPILER_MANIFEST, LexerFailure, digest, position, QUERY_BUILD

FIXTURES = ROOT / 'compiler/fixtures/resource-cleanup/parser.json'


def read_tree(raw, source, *, expression_roots=None, match_syntax=None):
    require = aggregate.require
    version, old, declarations, fields, initializers, concepts, externals, uses, caps = aggregate.row(raw, 9)
    require(type(version) is int and version == 3, 'wrong resource AST version')
    base = aggregate.read_tree([2, old, declarations, fields, initializers], source,
                               expression_roots=expression_roots, match_syntax=match_syntax)

    def token(t, kind=1):
        k, start, end = aggregate.row(t, 3)
        require(all(type(v) is int for v in t) and k == kind and 0 <= start < end <= len(source), 'invalid resource token')
        return source[start:end].decode('ascii')

    def index(i, limit):
        require(type(i) is int and 0 <= i < limit, 'invalid resource index')

    for table in (concepts, externals, uses, caps):
        require(type(table) is list, 'resource arena is not a list')
    require(bool(concepts or externals or uses), 'resource AST has no resource syntax')
    concept_rows = []
    for raw_concept in concepts:
        linear, keyword, name = aggregate.row(raw_concept, 3)
        require(token(linear) == 'linear' and token(keyword) == 'concept'
                and linear[2] <= keyword[1] and keyword[2] <= name[1], 'invalid concept declaration')
        concept_rows.append(dict(name=token(name), byte_offset=linear[1],
                                 keyword_byte_offset=keyword[1], name_byte_offset=name[1]))
    external_rows, seen = [], set()
    for raw_external in externals:
        keyword, function = aggregate.row(raw_external, 2)
        require(token(keyword) == 'extern', 'invalid extern keyword')
        index(function, len(base['functions']))
        require(function not in seen, 'duplicate external')
        seen.add(function)
        require(not base['functions'][function]['body'] and keyword[2] <= old[0][function][0][1], 'external has a body')
        external_rows.append(dict(name=base['functions'][function]['name'], function=function,
                                  byte_offset=keyword[1], name_byte_offset=old[0][function][0][1]))

    # A modifier must point to one actual type occurrence in this AST owner.
    sites = [f[2] for f in old[0] if f[2] is not None]
    sites += [p[1] for p in old[1]] + [f[1] for f in fields]
    sites += [s[3] for s in old[3] if s[3] is not None]
    used_sites, used_caps, type_rows = set(), set(), []
    for raw_use in uses:
        ty, span = aggregate.row(raw_use, 2)
        spelling = token(ty)
        require(ty in sites and ty[1] not in used_sites, 'missing or duplicate type occurrence')
        used_sites.add(ty[1])
        start, count = aggregate.row(span, 2)
        require(type(start) is int and type(count) is int and count > 0
                and 0 <= start <= start + count <= len(caps), 'invalid capability range')
        modifiers = []
        previous = ty[2]
        for i in range(start, start + count):
            require(i not in used_caps, 'reused capability')
            used_caps.add(i)
            operator, name = aggregate.row(caps[i], 2)
            op = token(operator, 3)
            require(op in {'+', '~'} and previous <= operator[1] and operator[2] <= name[1], 'invalid capability modifier')
            modifiers.append(dict(operator=op, name=token(name), byte_offset=operator[1], name_byte_offset=name[1]))
            previous = name[2]
        type_rows.append(dict(type=spelling, byte_offset=ty[1], capabilities=modifiers))
    require(len(used_caps) == len(caps), 'unreferenced capability')
    return dict(base=base, concepts=concept_rows, externals=external_rows, type_uses=type_rows)


def fixtures():
    data = protocol.decode(FIXTURES.read_text(encoding='utf-8'))
    if (type(data.get('schema')) is not int or data['schema'] != 1 or data.get('component') != 'resource-parser'
            or [c['id'] for c in data['cases']] != [f'C{i}' for i in range(596, 618)]
            or len({c['name'] for c in data['cases']}) != 22
            or sum('diagnostic' in c['expected'] for c in data['cases']) != 11):
        raise LexerFailure('manifest_error', 'invalid resource parser fixtures')
    return data['cases']


def check_tree(raw, source, expected):
    aggregate.require(protocol.exact(read_tree(raw, source), expected), 'resource AST differs from frozen tree')


def negative_controls(raw, source, expected):
    mutations = []
    bad = copy.deepcopy(raw); bad[8].pop(); mutations.append(bad)
    bad = copy.deepcopy(raw); bad[7].append(copy.deepcopy(bad[7][0])); mutations.append(bad)
    bad = copy.deepcopy(raw); bad[8][0][0] = copy.deepcopy(bad[8][0][1]); mutations.append(bad)
    bad = copy.deepcopy(raw); bad[6][0][1] = len(raw[1][0]); mutations.append(bad)
    bad = copy.deepcopy(raw); bad[7][0][1] = copy.deepcopy(bad[7][1][1]); mutations.append(bad)
    bad = copy.deepcopy(raw); bad[8][0][1] = copy.deepcopy(bad[8][1][1]); mutations.append(bad)
    bad = copy.deepcopy(raw); bad[5][0][2] = copy.deepcopy(bad[8][0][1]); mutations.append(bad)
    bad = copy.deepcopy(raw)
    old_name = bad[1][0][0][0]
    spelling = source[old_name[1]:old_name[2]]
    call_name = next(e[3] for e in bad[1][4] if e[1] == 2 and source[e[3][1]:e[3][2]] == spelling)
    bad[1][0][0][0] = copy.deepcopy(call_name); mutations.append(bad)
    for bad in mutations:
        try:
            check_tree(bad, source, expected)
        except ValueError:
            continue
        raise LexerFailure('negative_control_failure', 'corrupt resource AST passed')
    return len(mutations)


def accept(recorder, compiler, cc, result):
    result.update(status='incomplete', f0_resource_semantics_verified=False, cases=[])
    root = recorder.directory / 'resource-parser'
    root.mkdir()
    isolated = root / 'standalone'
    isolated.mkdir()
    suffix = '.exe' if os.name == 'nt' else ''
    binary = root / ('parser' + suffix)
    recorder.run([compiler, 'build', COMPILER_MANIFEST, '-o', binary, '--cc', cc, *QUERY_BUILD], kind='native_build_failure')
    copied = isolated / binary.name
    shutil.copy2(binary, copied)
    result.update(binary_sha256=digest(copied), c_sha256=digest(binary.with_suffix('.c')))
    cases = fixtures()
    for case in cases:
        folder = root / case['id']
        folder.mkdir()
        source = folder / 'input.cappu'
        source.write_bytes(case['source'].encode('utf-8'))
        row = dict(id=case['id'], status='incomplete', source_sha256=digest(source),
                   directory=folder.relative_to(recorder.directory).as_posix())
        result['cases'].append(row)
        error = case['expected'].get('diagnostic')
        outputs = []
        for mode in ('vm', 'native'):
            target = folder / (mode + '.json')
            command = [compiler, 'run', COMPILER_MANIFEST] if mode == 'vm' else [copied]
            actual = recorder.run([*command, '--input', source, '--output', target, '--fuel', '50000000'],
                                  expected=13 if error else 0, cwd=isolated,
                                  env={**os.environ, 'PATH': ''} if mode == 'native' else None)
            verify_c11.check_driver(case['id'], actual, 3 if error else 0, error['code'] if error else 0,
                                    position(source.read_bytes(), error['byte_offset']) if error else None)
            aggregate.require(target.exists() == (error is None), 'wrong AST presence')
            if not error:
                raw = protocol.decode(target.read_text(encoding='utf-8'))
                check_tree(raw, source.read_bytes(), case['expected'])
                outputs.append(target.read_bytes())
                if case['id'] == 'C598' and mode == 'native':
                    result['negative_controls'] = negative_controls(raw, source.read_bytes(), case['expected'])
        if not error:
            aggregate.require(outputs[0] == outputs[1], 'VM/native AST bytes differ')
            row['output_sha256'] = digest(folder / 'native.json')
        row['status'] = 'passed'
    result['semantic_guards'] = []
    result['semantic_guard_emitters'] = []
    for name, driver in [('scalar', verify_c11.DRIVER), ('aggregate', verify_aggregate_c11.DRIVER)]:
        emitter = root / (name + suffix)
        recorder.run([compiler, 'build', driver, '-o', emitter, '--cc', cc, *QUERY_BUILD], kind='native_build_failure')
        copied_emitter = isolated / emitter.name
        shutil.copy2(emitter, copied_emitter)
        result['semantic_guard_emitters'].append(dict(name=name,
            binary=copied_emitter.relative_to(recorder.directory).as_posix(), binary_sha256=digest(copied_emitter),
            c_sha256=digest(emitter.with_suffix('.c'))))
        for case in [c for c in cases if c['id'] in {'C598', 'C602', 'C603', 'C604'}]:
            expected = case['expected']
            at = min([c['byte_offset'] for c in expected['concepts']] + [e['byte_offset'] for e in expected['externals']]
                     + [m['byte_offset'] for use in expected['type_uses'] for m in use['capabilities']])
            source = root / case['id'] / 'input.cappu'
            for mode in ('vm', 'native'):
                target = root / (case['id'] + '-' + name + '-' + mode + '.c')
                command = [compiler, 'run', driver] if mode == 'vm' else [copied_emitter]
                actual = recorder.run([*command, '--input', source, '--output', target, '--fuel', '50000000'], expected=13,
                                      cwd=isolated, env={**os.environ, 'PATH': ''} if mode == 'native' else None)
                verify_c11.check_driver(case['id'], actual, 3, 74, position(source.read_bytes(), at))
                aggregate.require(not target.exists(), 'resource syntax produced unchecked C')
            result['semantic_guards'].append(name + '-' + case['id'])
    # Finite declaration syntax has its own roots and cannot disappear into a
    # declaration owner whose tag relation has not yet been checked.
    from compiler import verify_tagged_parser
    result['tagged_parser'] = {}
    verify_tagged_parser.accept(recorder, compiler, cc, result['tagged_parser'])
    from compiler import verify_named_match_parser
    result['named_match_parser'] = {}
    verify_named_match_parser.accept(recorder, compiler, cc, result['named_match_parser'])
    result['status'] = 'passed'


def main(argv=None):
    import verify
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cappu', required=True, type=Path)
    parser.add_argument('--cc')
    parser.add_argument('--output', type=Path)
    parser.add_argument('--timeout', type=float, default=600)
    args = parser.parse_args(argv)
    if args.timeout <= 0:
        parser.error('--timeout must be positive')
    def run(ctx):
        compiler = args.cappu.resolve()
        if not compiler.is_file():
            raise verify.Failure('tool_missing', 'stage 0 executable missing', incomplete=True)
        ctx.report.update(compiler_sha256=digest(compiler), resource_parser_manifest_sha256=digest(FIXTURES), resource_parser={})
        accept(ctx.recorder, compiler, ctx.cc, ctx.report['resource_parser'])
    previous = os.environ.get('CC')
    try:
        if args.cc is not None:
            os.environ['CC'] = args.cc
        directory = (args.output or ROOT / 'build/resource-parser' / uuid.uuid4().hex).resolve()
        report = verify.run_gates(directory, args.timeout, gates=(verify.Gate('resource-parser', run, tools=('cc',)),), complete_acceptance=False)
    except (OSError, ValueError) as error:
        print(f'verification[incomplete]: {error}', file=sys.stderr)
        return 2
    finally:
        if previous is None:
            os.environ.pop('CC', None)
        else:
            os.environ['CC'] = previous
    print(f"Resource parser {report['status']} (scoped): {directory / 'report.json'}", flush=True)
    return {'passed': 0, 'failed': 1, 'incomplete': 2}[report['status']]


if __name__ == '__main__':
    raise SystemExit(main())
