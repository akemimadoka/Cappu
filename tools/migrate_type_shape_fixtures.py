"""Migrate JSON fixture sources to D065 `type` shapes with declared position maps.

Each fixture file that still contains old `struct` / `union` declarations
needs an entry in SPECS naming every field that holds a source byte position.
The rewrite of each case source comes from Stage 0 (`__shape-declarations`,
via tools/migrate_type_shapes.py), together with an exact old -> new byte
offset map. Only the listed fields are mapped; every other value, including
token, node, link and layout indices, stays as frozen. Files without a spec
are reported and left unchanged. The new expectations are never taken from a
compiler: the specialised F0 gate of each fixture is the check that the
listed fields are complete and correct.

Path syntax: dot-separated keys; `*` matches every object key, `[]` every
list element and `[n]` one index. `[field=v1|v2]` keeps the list elements whose `field` is one of
the values; `[@a/b/field=v1|v2]` keeps index i when element i of the
parallel list at `a/b` (from the case root) has such a `field`, for output
rows whose meaning depends on the query kind. A pattern ending in `:end`
maps an exclusive end, which an insertion exactly at that offset does not
move. `@sha256` recomputes a source hash (UTF-8 bytes of the new source) at
the given path; `@place` maps the offset in a cleanup place string
(`$<offset>...` / `#<offset>...`).
"""
import argparse
import copy
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from tools import migrate_type_shapes as shapes  # noqa: E402

FIXTURES = ROOT / 'compiler/fixtures'

# Token triples [kind, start, end].
TOKEN = ('[1]', '[2]:end')

SPECS = {
    'references/body-types.json': [
        'source_sha256@sha256',
        'expected.diagnostic.byte_offset',
    ],
    'references/call-period.json': [
        'source_sha256@sha256',
    ],
    'references/calls.json': [
        'source_sha256@sha256',
        'expected.at',
    ],
    'references/model.json': [
        'source_sha256@sha256',
    ],
    'references/paths.json': [
        'source_sha256@sha256',
    ],
    'references/signatures.json': [
        'source_sha256@sha256',
        'expected.error.byte_offset',
        'expected.uses.[].at',
        'expected.uses.[].borrow',
        'expected.uses.[].mutable',
        *[f'expected.references.[].[].{part}' for part in TOKEN],
    ],
    'aggregate-layout/binding.json': [
        'expected.byte_offset',
        'expected.bindings.[].byte_offset',
        'expected.targets.[].byte_offset',
        # A local's index is normalised to its `let` statement byte offset.
        'expected.bindings.[kind=local].index',
        'expected.targets.[kind=local].index',
    ],
    'aggregate-layout/c11.json': [
        'diagnostic.byte_offset',
        'expected.byte_offset',
    ],
    'aggregate-layout/cases.json': [
        'expected.byte_offset',
    ],
    'aggregate-layout/ir.json': [],
    'aggregate-layout/moves.json': [
        'expected.error.byte_offset',
    ],
    'aggregate-layout/parser.json': [
        'expected.diagnostic.byte_offset',
    ],
    'aggregate-layout/types.json': [
        'expected.error.byte_offset',
    ],
    'aggregate-layout/typing.json': [
        'expected.error.byte_offset',
    ],
    'typed.json': [
        'expected.byte_offset',
    ],
    'resource-cleanup/binding.json': [
        'expected.error.byte_offset',
        'expected.data.functions.[].byte_offset',
        'expected.data.functions.[].name_end:end',
        'expected.data.parameters.[].[1]',
        'expected.data.parameters.[].[2]:end',
        # [kind, tkind, tstart, tend, left, right, astart, acount, okind, ostart, oend]
        'expected.data.expressions.[].[2]',
        'expected.data.expressions.[].[3]:end',
        'expected.data.expressions.[].[9]',
        'expected.data.expressions.[].[10]:end',
        'expected.data.bindings.[].byte_offset',
        'expected.data.bindings.[].function_byte',
        'expected.data.bindings.[].declared_at',
        'expected.data.order.[]',
        'expected.data.targets.[].byte_offset',
        'expected.data.targets.[].declared_at',
        'expected.data.constructors.[].byte_offset',
        'expected.data.constructors.[].declaration_byte',
        'expected.data.constructors.[].initializers.[].name_byte',
        'expected.data.constructors.[].initializers.[].field_byte',
        'expected.data.constructors.[].initializers.[].value_byte',
    ],
    'resource-cleanup/cases.json': [],
    'resource-cleanup/cell-effects.json': [],
    'resource-cleanup/checked-flow.json': [
        'expected.error.byte_offset',
    ],
    # resource_flow queries: output c is the primitive (kind 1) or exit
    # (kind 4) position.
    'resource-cleanup/checked-flow.json#probes': [
        'expected.error.byte_offset',
        'expected.queries.[@queries/kind=1|4].c',
    ],
    # Items are [place, guard, action]; temporary roots and match inputs are
    # written `$<offset>` / `#<offset>` with a field path.
    'resource-cleanup/cleanup-ir.json': [
        'functions.*.[].[1].[].[0]@place',
        'functions.*.[].[1].[].[1]@place',
        'flags.*.[]@place',
    ],
    'resource-cleanup/cleanup-ir.json#rejected': [],
    'resource-cleanup/contracts.json': [
        'expected.error.byte_offset',
        'expected.data.functions.[].at',
        'expected.data.leaves.[].at',
    ],
    'resource-cleanup/contracts.json#probes': [
        'expected.data.first.at',
        'expected.data.last.at',
        'expected.data.consume_first.at',
        'expected.data.consume_last.at',
        'expected.error.byte_offset',
    ],
    'resource-cleanup/destructor-frontend.json': [
        'expected.at',
    ],
    'resource-cleanup/evaluation-plan.json': [],
    'resource-cleanup/execution.json': [
        'expected.byte_offset',
    ],
    'resource-cleanup/flow.json': [],
    'resource-cleanup/handoff.json': [
        # Kind 7 / 8 find projections by their end byte; 9 / 10 / 17 find a
        # boundary anchor by its start byte (aux is the anchor kind).
        'queries.[kind=7|8].index:end',
        'queries.[kind=8].aux:end',
        'queries.[kind=9|10|17].index',
    ],
    'resource-cleanup/model.json': [
        'expected.error.byte_offset',
        'expected.data.fields.[].name.start',
        'expected.data.fields.[].name.end:end',
        'expected.data.projections.[].name.start',
        'expected.data.projections.[].name.end:end',
    ],
    'resource-cleanup/moves.json': [
        'expected.error.byte_offset',
        'queries.[].at',
    ],
    'resource-cleanup/parser.json': [
        'expected.diagnostic.byte_offset',
        'expected.type_uses.[].byte_offset',
        'expected.type_uses.[].capabilities.[].byte_offset',
        'expected.type_uses.[].capabilities.[].name_byte_offset',
    ],
    'resource-cleanup/signatures.json': [
        'expected.error.byte_offset',
        'expected.data.declarations.[].byte_offset',
        'expected.data.functions.[].byte_offset',
        'expected.data.parameters.[].byte_offset',
        'expected.data.uses.[].byte_offset',
        'expected.data.uses.[].capabilities.[].name_byte',
        'expected.data.uses.[].capabilities.[].operator_byte',
    ],
    'resource-cleanup/storage.json': [
        'expected.error.byte_offset',
        'expected.data.boundaries.[].at',
        'expected.data.scopes.[].item.at',
        'expected.data.values.[].origin',
    ],
    'resource-cleanup/typing.json': [
        'expected.error.byte_offset',
        'expected.data.nodes.[].start',
        'expected.data.nodes.[].end:end',
        'expected.data.origins.[]',
    ],
    # Expectations are resource-cleanup/model.json cases plus `changes`
    # (see DERIVED); these are the fields outside the composed expectation.
    'variants/model.json': [
        'union_name_offset',
        'signature_error.byte_offset',
        'checked_error.byte_offset',
    ],
}

# Negative cases whose declaration body Stage 0 rejects on purpose. Their
# heads and braces are lexically complete, so the lexical scan supplies the
# same rewrite positions; the F0 gate checks the mapped diagnostic.
LEXICAL = {
    'aggregate-layout/parser.json': {'C373', 'C433', 'C434'},
    'aggregate-layout/types.json': {'C416', 'C417', 'C1250'},
    'resource-cleanup/destructor-frontend.json': {'D021'},
    'resource-cleanup/model.json': {'C749'},
    'resource-cleanup/parser.json': {'C615'},
    'resource-cleanup/signatures.json': {'C667', 'C677'},
    'resource-cleanup/storage.json': {'C821'},
}

# Tables outside `cases` keyed by the id of a case in another fixture file,
# whose positions refer to that case's source: file -> {table: (owner file,
# patterns relative to the entry)}. The owner must be migrated in the same run,
# before the file holding the table.
SIDE_TABLES = {
    'aggregate-layout/ir.json': {'rejections': ('aggregate-layout/cases.json', ['byte_offset'])},
}

# Files whose case expectation is an owner case's `expected` (by `reference`)
# with `changes` ([{path, value}] applied in order) and which pin the owner
# file's hash: file -> (owner file, hash key). The old composed expectation is
# mapped with the variant's own offset map using the owner's `expected.*`
# patterns; the changes are then rebuilt against the migrated owner case.
DERIVED = {
    'variants/model.json': ('resource-cleanup/model.json', 'reference_sha256'),
}


def parse_pattern(text):
    kind = 'start'
    if text.endswith('@sha256'):
        kind, text = 'sha256', text[:-len('@sha256')]
    elif text.endswith('@place'):
        kind, text = 'place', text[:-len('@place')]
    elif text.endswith(':end'):
        kind, text = 'end', text[:-len(':end')]
    parts = []
    for part in text.split('.'):
        m = re.fullmatch(r'\[(\d*)\]', part)
        f = re.fullmatch(r'\[(@?)([\w/]+)=(\w+(?:\|\w+)*)\]', part)
        if part == '*':
            parts.append(('anykey', None))
        elif m:
            parts.append(('index', int(m.group(1))) if m.group(1) else ('any', None))
        elif f:
            values = {int(v) if v.isdigit() else v for v in f.group(3).split('|')}
            parts.append(('parallel' if f.group(1) else 'filter', (f.group(2).split('/'), values)))
        else:
            parts.append(('key', part))
    return parts, kind


def lookup(node, keys):
    for key in keys:
        if not isinstance(node, dict) or key not in node:
            return None
        node = node[key]
    return node


def visit(node, parts, apply, root=None):
    """Call apply(container, key) for every leaf the path reaches."""
    if root is None:
        root = node
    if not parts:
        return 0
    (mode, key), rest = parts[0], parts[1:]
    if mode == 'key':
        if not isinstance(node, dict) or key not in node:
            return 0
        targets = [key]
    elif mode == 'anykey':
        if not isinstance(node, dict):
            return 0
        targets = list(node)
    elif not isinstance(node, list):
        return 0
    elif mode == 'any':
        targets = range(len(node))
    elif mode == 'filter':
        # `[field=v1|v2]`: list elements whose own `field` is one of the values.
        field, values = key
        targets = [i for i, x in enumerate(node) if lookup(x, field) in values]
    elif mode == 'parallel':
        # `[@a/b/field=v1|v2]`: index i when element i of the list at a/b
        # (from the case root) has `field` in the values; the two lists
        # must have the same length.
        *where, field = key[0]
        other = lookup(root, where)
        if not isinstance(other, list) or len(other) != len(node):
            raise ValueError(f'parallel list {"/".join(where)} does not match')
        targets = [i for i, x in enumerate(other) if lookup(x, [field]) in key[1]]
    else:
        targets = [key] if key < len(node) else []
    count = 0
    for k in targets:
        if rest:
            count += visit(node[k], rest, apply, root)
        else:
            count += apply(node, k)
    return count


def int_leaves(node, path=()):
    if isinstance(node, dict):
        for k, v in node.items():
            yield from int_leaves(v, path + (k,))
    elif isinstance(node, list):
        for v in node:
            yield from int_leaves(v, path + ('[]',))
    elif isinstance(node, int) and not isinstance(node, bool):
        yield path, node


def dump_style(text, data):
    for indent in (2, 1):
        for ascii_only in (True, False):
            out = json.dumps(data, indent=indent, ensure_ascii=ascii_only)
            for tail in ('\n', ''):
                if out + tail == text:
                    return indent, ascii_only, tail
    return None


def migrate_case(cappu, case, patterns, report, where, lexical=False):
    source = case['source']
    decls = shapes.locate(cappu, source)
    if decls is None and lexical:
        decls, unclosed = shapes.scan(source)
        if unclosed:
            raise ValueError(f'{where}: listed for lexical rewrite but has an unclosed head')
        report.setdefault('lexical', []).append(where)
    if decls is None:
        report['unparsed'].append(where)
        return None
    if not decls:
        return None
    new_source, omap = shapes.rewrite(source, decls)
    # Integer leaves that a position map would change, before mapping: used
    # to list unmapped sensitive fields for review.
    mapped = set()

    def leaf_id(container, key):
        return id(container), key

    for parts, kind in patterns:
        def apply(container, key, kind=kind):
            value = container[key]
            if kind == 'place':
                # Cleanup places: `$<offset>` / `#<offset>` (temporary root /
                # match keyword) with a field path; named places stay.
                if value is None:
                    return 0
                if not isinstance(value, str):
                    raise ValueError(f'{where}: place field holds {value!r}')
                m = re.fullmatch(r'([$#])(\d+)(.*)', value, re.S)
                if m:
                    container[key] = f'{m.group(1)}{omap(int(m.group(2)))}{m.group(3)}'
                return 1
            if kind == 'sha256':
                if not isinstance(value, str):
                    raise ValueError(f'{where}: hash field is not a string')
                container[key] = hashlib.sha256(new_source.encode('utf-8')).hexdigest()
                return 1
            if value is None:
                return 0
            if not isinstance(value, int) or isinstance(value, bool):
                raise ValueError(f'{where}: position field holds {value!r}')
            mapped.add(leaf_id(container, key))
            container[key] = omap(value, inclusive=(kind == 'start'))
            return 1
        visit(case, parts, apply)

    def audit(node, path=()):
        if isinstance(node, dict):
            items = node.items()
        elif isinstance(node, list):
            items = enumerate(node)
        else:
            return
        for k, v in items:
            p = path + ((k if isinstance(node, dict) else '[]'),)
            if isinstance(v, int) and not isinstance(v, bool):
                if leaf_id(node, k) not in mapped and omap(v) != v:
                    report['sensitive'].setdefault('.'.join(map(str, p)), 0)
                    report['sensitive']['.'.join(map(str, p))] += 1
            elif p != ('source',):
                audit(v, p)

    audit(case)
    case['source'] = new_source
    return omap


def map_entry(entry, patterns, omap, where):
    """Map the position fields of one side-table entry with its owner's map."""
    for parts, kind in patterns:
        if kind not in ('start', 'end'):
            raise ValueError(f'{where}: side tables map positions only')
        def apply_kind(container, key, kind=kind):
            value = container[key]
            if value is None:
                return 0
            if not isinstance(value, int) or isinstance(value, bool):
                raise ValueError(f'{where}: position field holds {value!r}')
            container[key] = omap(value, inclusive=(kind == 'start'))
            return 1
        visit(entry, parts, apply_kind)


def apply_changes(expected, changes):
    """The verifier's composition: each change replaces the value at its path."""
    expected = copy.deepcopy(expected)
    for change in changes:
        path = change['path']
        if not path:
            expected = copy.deepcopy(change['value'])
            continue
        target = expected
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = copy.deepcopy(change['value'])
    return expected


def lookup_path(node, path):
    for key in path:
        node = node[key]
    return node


def leaf_changes(base, target, path=()):
    """Changes turning `base` into `target`, as deep as both agree on shape."""
    if type(base) is type(target) and isinstance(base, dict) and base.keys() == target.keys():
        return [c for k in base for c in leaf_changes(base[k], target[k], path + (k,))]
    if type(base) is type(target) and isinstance(base, list) and len(base) == len(target):
        return [c for i in range(len(base)) for c in leaf_changes(base[i], target[i], path + (i,))]
    return [] if base == target else [{'path': list(path), 'value': copy.deepcopy(target)}]


def rebuild_changes(case, before, after, omap, patterns, where):
    """New `changes` for one derived case: map its old composed expectation
    with its own offset map, keep each old change path (value re-read from the
    mapped expectation) and add leaf changes for what the migrated reference
    still differs in."""
    composed = {'expected': apply_changes(before, case['changes'])}
    for parts, kind in patterns:
        if parts[0] != ('key', 'expected'):
            continue
        def apply(container, key, kind=kind):
            if container[key] is None:
                return 0
            container[key] = omap(container[key], inclusive=(kind == 'start'))
            return 1
        visit(composed, parts, apply)
    goal = composed['expected']
    changes = [{'path': c['path'], 'value': copy.deepcopy(lookup_path(goal, c['path']))} for c in case['changes']]
    changes += leaf_changes(apply_changes(after, changes), goal)
    if apply_changes(after, changes) != goal:
        raise ValueError(f'{where}: rebuilt changes do not reproduce the mapped expectation')
    return changes


def migrate_file(cappu, rel, write, report, state):
    path = FIXTURES / rel
    # Every file this run looks at, including owners with nothing left to
    # rewrite (an already-migrated owner makes its side tables a no-op), and
    # its current bytes (derived files pin their owner's hash).
    state.setdefault('seen', set()).add(rel)
    raw = path.read_bytes()
    state.setdefault('text', {})[rel] = raw
    text = raw.decode('utf-8')
    data = json.loads(text)
    style = dump_style(text, data)
    cases = data.get('cases') if isinstance(data, dict) else None
    if not isinstance(cases, list):
        return 0
    # `cases` uses the spec of `rel`; another top-level list of cases with
    # sources (probes, rejected, ...) uses the spec of `rel#list`.
    lists = {}
    for key, value in data.items():
        if isinstance(value, list) and (key == 'cases' or any(
                isinstance(c, dict) and isinstance(c.get('source'), str) for c in value)):
            found = [c for c in value if isinstance(c, dict) and isinstance(c.get('source'), str)
                     and any(shapes.scan(c['source']))]
            if found:
                lists[rel if key == 'cases' else f'{rel}#{key}'] = found
    candidates = lists.get(rel, [])
    if not lists and rel not in SIDE_TABLES and rel not in {owner for owner, _ in DERIVED.values()}:
        return 0
    entry = report['files'].setdefault(rel, {'cases': sum(map(len, lists.values())), 'migrated': 0,
                                             'sensitive': {}, 'unparsed': []})
    missing = [name for name in [rel, *lists] if name not in SPECS]
    if missing:
        entry['status'] = 'no spec: ' + ', '.join(missing)
        return 0
    if style is None:
        entry['status'] = 'unknown formatting'
        return 0
    omaps = state.setdefault('omaps', {})
    before = {c.get('id'): copy.deepcopy(c.get('expected')) for c in cases if isinstance(c, dict)}
    for name, found in lists.items():
        patterns = [parse_pattern(p) for p in SPECS[name]]
        for case in found:
            lexical = case.get('id') in LEXICAL.get(name, ())
            omap = migrate_case(cappu, case, patterns, entry, f"{name}:{case.get('id')}", lexical)
            if omap is not None:
                omaps[name, case.get('id')] = omap
                entry['migrated'] += 1
    state.setdefault('expected', {})[rel] = (before, {c.get('id'): c.get('expected') for c in cases if isinstance(c, dict)})
    if rel in DERIVED:
        owner, hash_key = DERIVED[rel]
        if owner not in state['seen']:
            raise ValueError(f'{rel}: derived from {owner}, which must be migrated in the same run, before it')
        if candidates and owner not in state.get('expected', {}):
            raise ValueError(f'{rel}: {owner} is already migrated; migrate both from their old forms together')
        old, new = state.get('expected', {}).get(owner, ({}, {}))
        owner_patterns = [parse_pattern(p) for p in SPECS[owner]]
        for case in candidates:
            if (rel, case.get('id')) in omaps:
                case['changes'] = rebuild_changes(case, old[case['reference']], new[case['reference']],
                                                  omaps[rel, case['id']], owner_patterns, f"{rel}:{case['id']}")
        data[hash_key] = hashlib.sha256(state['text'][owner]).hexdigest()
    side = 0
    for table, (owner, owner_patterns) in SIDE_TABLES.get(rel, {}).items():
        if owner not in state['seen']:
            raise ValueError(f'{rel}: side table {table} needs {owner} in the same run, before it')
        parsed = [parse_pattern(p) for p in owner_patterns]
        for key, row in data[table].items():
            if (owner, key) in omaps:
                map_entry(row, parsed, omaps[owner, key], f'{rel}:{table}.{key}')
                side += 1
    if side:
        entry['side'] = side
    entry['status'] = 'migrated' if not entry['unparsed'] else 'partial'
    indent, ascii_only, tail = style
    out = (json.dumps(data, indent=indent, ensure_ascii=ascii_only) + tail).encode('utf-8')
    state.setdefault('text', {})[rel] = out
    if write and (entry['migrated'] or side):
        path.write_bytes(out)
    return entry['migrated']


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--cappu', type=Path, required=True, help='Stage 0 providing __shape-declarations')
    parser.add_argument('--write', action='store_true', help='rewrite fixture files (default: report only)')
    parser.add_argument('--only', action='append', default=[], help='fixture path (relative to compiler/fixtures)')
    parser.add_argument('--report', type=Path)
    args = parser.parse_args(argv)
    report = {'files': {}}
    names = args.only or sorted(str(p.relative_to(FIXTURES)).replace('\\', '/') for p in FIXTURES.rglob('*.json'))
    # Owners of side tables and derived files first.
    owners = {owner for tables in SIDE_TABLES.values() for owner, _ in tables.values()}
    owners |= {owner for owner, _ in DERIVED.values()}
    names = sorted(names, key=lambda rel: rel not in owners)
    total, state = 0, {}
    for rel in names:
        total += migrate_file(args.cappu.resolve(), rel, args.write, report, state)
    for rel, entry in report['files'].items():
        line = f"{rel}: {entry.get('status')} {entry['migrated']}/{entry['cases']}"
        if entry['unparsed']:
            line += f" unparsed={len(entry['unparsed'])}"
        if entry.get('lexical'):
            line += f" lexical={len(entry['lexical'])}"
        if entry.get('side'):
            line += f" side={entry['side']}"
        if entry['sensitive']:
            line += ' unmapped-sensitive=' + ','.join(f'{k}({v})' for k, v in sorted(entry['sensitive'].items()))
        print(line)
    print(f'{total} cases migrated' + ('' if args.write else ' (report only)'))
    if args.report:
        args.report.write_text(json.dumps(report, indent=2), encoding='utf-8')
    return 0


if __name__ == '__main__':
    sys.exit(main())
