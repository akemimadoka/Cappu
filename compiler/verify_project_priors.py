"""A6 input priors, checked with Stage 0 only. No F0 project acceptance claim."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import struct

from compiler import verify_interface_stage0 as j1
from compiler import verify_scalar_reference as protocol
from compiler.verify_interface import build_bundle
from compiler.verify_lexer import digest

FIXTURES = Path(__file__).parent / 'fixtures/project-priors/cases.json'
NAMES = ('plain', 'borrow', 'ticket', 'privacy', 'badprivate', 'wrongorigin', 'conflict', 'leak', 'selfmove')
API = 'root::api'


def require(condition, message):
    if not condition:
        raise protocol.ReferenceFailure('project_prior_mismatch', message)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def fixtures():
    doc = protocol.decode(FIXTURES.read_text(encoding='utf-8'))
    require(doc['schema'] == 1 and doc['scope'] == 'stage0-project-priors', 'wrong project prior scope')
    cases = doc['cases']
    require([(c['id'], c['name']) for c in cases] ==
            [(f'A6-{i:02d}', name) for i, name in enumerate(NAMES, 1)], 'incomplete A6 input matrix')
    for case in cases:
        sources = (doc['manifest'], doc['providers'][case['provider']], case['main'], case['single'])
        require(sha('\0'.join(sources).encode()) == case['inputs_sha256'], f"{case['id']}: changed inputs")
    return doc


def expected_result(value, tickets, project):
    # Check names exactly, including the qualification that changes at the module boundary.
    prefix = 'api::' if project else ''
    live = prefix + 'Live'
    issued = [dict(id=i, type=prefix + 'Ticket', capabilities=[live]) for i in (0, 1)] if tickets else []
    consumed = [1, 0] if tickets else []
    return dict(status='returned', value=value, issued=issued, consumed=consumed,
                capabilities_consumed=[dict(resource=i, capability=live) for i in consumed],
                choices_used=0)


def check_rejection(recorder, command, expected):
    output = recorder.run(command, expected=1, separate_stderr=True, kind='decision_mismatch')
    log = recorder.directory / recorder.commands[-1]['stderr_log']
    first = log.read_text(encoding='utf-8').splitlines()
    name, line, column, code = expected.split(':')
    location, _, detail = (first[0] if first else '').partition(': error[')
    position = location.replace('\\', '/').split('/')[-1]
    require(not output and position == f'{name}:{line}:{column}' and detail.startswith(code + ']:'),
            f'expected {expected}, observed {first[:1]}')


def run_form(recorder, compiler, cc, folder, files, case, project):
    kind = 'project' if project else 'single'
    root = folder / kind
    root.mkdir()
    for name, data in files.items():
        (root / name).write_bytes(data)
    entry = root / ('cappu.toml' if project else 'single.cappu')
    outcome = case[kind + '_outcome']
    tickets = case['provider'] == 'ticket'
    prefix = 'api::' if project else ''
    flags = ['--bind', prefix + 'issue_raw=issue', '--bind', prefix + 'release_raw=consume'] if tickets else []
    exe = root / ('program.exe' if os.name == 'nt' else 'program')
    source = exe.with_suffix('.c')
    check = [compiler, 'check', entry]
    build = [compiler, 'build', entry, '-o', exe, '--cc', cc, *flags]
    if isinstance(outcome, str):
        check_rejection(recorder, check, outcome)
        check_rejection(recorder, build, outcome)
        require(not source.exists() and not exe.exists(), 'rejection published artifacts')
        source.write_bytes(b'previous C\n')
        exe.write_bytes(b'previous binary\n')
        check_rejection(recorder, build, outcome)
        require(source.read_bytes() == b'previous C\n' and exe.read_bytes() == b'previous binary\n',
                'rejection replaced a previous artifact')
        return dict(diagnostic=outcome, previous_artifacts_preserved=True)
    expected = expected_result(outcome, tickets, project)
    recorder.run(check, kind='decision_mismatch')
    vm = recorder.run([compiler, 'run', entry, *flags], separate_stderr=True, kind='execution_failure')
    protocol.require_equal(case, protocol.decode(vm), expected, 'vm_mismatch')
    recorder.run(build, kind='native_build_failure')
    require(exe.is_file() and source.is_file(), 'no native program or C output')
    standalone = root / 'standalone'
    standalone.mkdir()
    copied = standalone / exe.name
    shutil.copy2(exe, copied)
    output = recorder.run([copied], cwd=standalone, env={**os.environ, 'PATH': ''},
                          separate_stderr=True, kind='native_execution_failure')
    protocol.require_equal(case, protocol.decode(output), expected, 'native_mismatch')
    return dict(observed=protocol.decode(output), c_sha256=digest(source), binary_sha256=digest(copied))


def check_api(provider, rows):
    exports = {r['name']: r for r in rows}
    require(len(rows) == len(exports), 'duplicate public name')
    if provider == 'borrow':
        first = exports['first']
        require(protocol.exact(first['borrows'], [dict(kind='shared', param=0,
                                                        source_path=[dict(i=0, k='field')])]),
                'first must borrow the x field')
    elif provider == 'privacy':
        require(exports['Box']['fields'][0]['visibility'] == 'priv', 'private field published')
    elif provider == 'ticket':
        require(set(exports) == {'Ticket', 'Live', 'issue', 'relay', 'release'}, 'wrong public protocol')
        require(exports['Live']['linear'] is True, 'lost linearity')
        require(protocol.exact(exports['relay']['ownership'],
                               [dict(input_param=0, input_path=[], consumed=[], dest=dict(kind='return', path=[]))]),
                'relay must return the same ticket')
        require(protocol.exact(exports['release']['ownership'],
                               [dict(input_param=0, input_path=[], consumed=['root::api::Live'], dest=None)]),
                'release must consume Live')
    else:
        require(set(exports) == {'Pair', 'make', 'total'}, 'wrong public record API')


def interfaces(recorder, compiler, root, files, case):
    # This isolated directory receives bundles only, never project source paths.
    root.mkdir()
    provider = case['provider']
    ctx = dict(package='root', module=API, spec='0.4.35', deps=[],
               target=dict(abi='c11-v1', endian='little', layout='c11-v1', ptr_bits=64),
               graph_digest=sha(b'root::main -> root::api\n'), manifest_sha256=sha(files['cappu.toml']),
               tool_fingerprint='stage0-b6@' + digest(compiler), trust_binding='linear-cap-v1' if provider == 'ticket' else 'none-v1')
    outcome = case['project_outcome']

    def invoke(name, bundle, category=None):
        code = 1 if category else 0
        payload = j1._run(recorder, compiler, root, name, bundle, code)
        if category:
            j1._expect_error(payload, category, name)
        else:
            require(payload['status'] == 'ok', f'{name}: missing successful interface result')
        return payload

    def roundtrip(name, context, source, result):
        raw = result['cappui'].encode()
        require(result['source_sha256'] == sha(source) and result['interface_sha256'] == sha(raw),
                f'{name}: wrong source or interface digest')
        args = dict(cappui=raw, check=result['check'])
        back = invoke(name + '-check', build_bundle('check', dict(context, source_sha256=sha(source)), **args))
        require(back['canonical_cappui'] == result['cappui'] and back['interface_sha256'] == sha(raw),
                f'{name}: round trip changed interface')
        return [protocol.decode(line) for line in result['cappui'].splitlines()]

    api, main = files['api.cappu'], files['main.cappu']
    emit = build_bundle('emit', ctx, source=api)
    if provider == 'wrongorigin':
        refused = invoke('api', emit, 'semantic_mismatch')
        _, line, column, code = outcome.split(':')
        require(refused['message'].startswith(f'{line}:{column}: {code}:'),
                'wrong borrowed field must reject the provider')
        return dict(rejected='api', code='E1012', inner=code)
    public = invoke('api', emit)
    rows = roundtrip('api', ctx, api, public)
    require(rows[0]['module'] == API and rows[0]['format'] == 2 and not rows[0]['deps'], 'wrong provider header')
    check_api(provider, rows[1:])
    stale = dict(ctx, source_sha256=sha(api + b'// changed\n'))
    invoke('stale', build_bundle('check', stale, cappui=public['cappui'], check=public['check']),
           'provenance_mismatch')
    client = dict(ctx, module='root::main', trust_binding='none-v1')
    block = public['cappui'].encode()
    invoke('wrong-dependency', j1._dep_bundle(client, main, API, block, 'digest'), 'semantic_mismatch')
    bundle = j1._dep_bundle(client, main, API, block, 'normal')
    summary = dict(provider_sha256=sha(block), stale_check='E1013', wrong_dependency='E1012')
    if isinstance(outcome, str):
        refused = invoke('client', bundle, 'semantic_mismatch')
        _, line, column, code = outcome.split(':')
        require(refused['message'].startswith(f'{line}:{column}: {code}:'),
                f'{case["id"]}: wrong consumer diagnostic')
        return dict(summary, rejected='main', code='E1012', inner=code)
    consumer = invoke('client', bundle)
    deps = [dict(module=API, sha256=sha(block))]
    header = roundtrip('client', dict(client, deps=deps), main, consumer)[0]
    require(header['module'] == client['module'] and header['deps'] == deps, 'consumer lost dependency')
    return dict(summary, client_sha256=consumer['interface_sha256'])


def accept(recorder, compiler, cc, result):
    doc = fixtures()
    result.update(status='incomplete', mode=doc['scope'], f0_projects_verified=False,
                  fixtures_sha256=digest(FIXTURES), cases=[])
    for case in doc['cases']:
        folder = recorder.directory / case['id']
        folder.mkdir()
        files = {'cappu.toml': doc['manifest'].encode(),
                 'api.cappu': doc['providers'][case['provider']].encode(), 'main.cappu': case['main'].encode()}
        row = dict(id=case['id'], inputs_sha256=case['inputs_sha256'], status='incomplete')
        result['cases'].append(row)
        row['interfaces'] = interfaces(recorder, compiler, folder / 'j1', files, case)
        row['project'] = run_form(recorder, compiler, cc, folder, files, case, True)
        single = {'single.cappu': case['single'].encode()}
        row['single'] = run_form(recorder, compiler, cc, folder, single, case, False)
        row['status'] = 'passed'
    result['status'] = 'passed'


def main(argv=None):
    import verify
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cappu', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args(argv)

    def run(ctx):
        compiler = args.cappu.resolve()
        if not compiler.is_file():
            raise verify.Failure('tool_missing', 'Stage 0 missing', incomplete=True)
        if struct.calcsize('P') != 8:
            raise verify.Failure('unsupported_target', '64-bit host required', incomplete=True)
        ctx.report.update(compiler_sha256=digest(compiler), project_priors={})
        accept(ctx.recorder, compiler, ctx.cc, ctx.report['project_priors'])

    report = verify.run_gates(args.output.resolve(), gates=(verify.Gate('project-priors', run, tools=('cc',)),),
                              complete_acceptance=False)
    print('A6 Stage 0 project priors:', report['status'])
    return int(report['status'] != 'passed')


if __name__ == '__main__':
    raise SystemExit(main())
