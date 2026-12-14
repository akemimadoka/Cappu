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

Path syntax: dot-separated keys; `[]` matches every list element and `[n]`
one index. `[field=v1|v2]` keeps the list elements whose `field` is one of
the values; `[@a/b/field=v1|v2]` keeps index i when element i of the
parallel list at `a/b` (from the case root) has such a `field`, for output
rows whose meaning depends on the query kind. A pattern ending in `:end`
maps an exclusive end, which an insertion exactly at that offset does not
move. `@sha256` recomputes a source
hash (UTF-8 bytes of the new source) at the given path.
"""
import argparse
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
}

# Negative cases whose declaration body Stage 0 rejects on purpose. Their
# heads and braces are lexically complete, so the lexical scan supplies the
# same rewrite positions; the F0 gate checks the mapped diagnostic.
LEXICAL = {
    'aggregate-layout/parser.json': {'C373', 'C433', 'C434'},
    'aggregate-layout/types.json': {'C416', 'C417', 'C1250'},
}

# Tables outside `cases` keyed by the id of a case in another fixture file,
# whose positions refer to that case's source: file -> {table: (owner file,
# patterns relative to the entry)}. The owner must be migrated in the same run,
# before the file holding the table.
SIDE_TABLES = {
    'aggregate-layout/ir.json': {'rejections': ('aggregate-layout/cases.json', ['byte_offset'])},
}


def parse_pattern(text):
    kind = 'start'
    if text.endswith('@sha256'):
        kind, text = 'sha256', text[:-len('@sha256')]
    elif text.endswith(':end'):
        kind, text = 'end', text[:-len(':end')]
    parts = []
    for part in text.split('.'):
        m = re.fullmatch(r'\[(\d*)\]', part)
        f = re.fullmatch(r'\[(@?)([\w/]+)=(\w+(?:\|\w+)*)\]', part)
        if m:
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
    for ascii_only in (True, False):
        out = json.dumps(data, indent=2, ensure_ascii=ascii_only)
        for tail in ('\n', ''):
            if out + tail == text:
                return ascii_only, tail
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


def migrate_file(cappu, rel, write, report, state):
    path = FIXTURES / rel
    # Every file this run looks at, including owners with nothing left to
    # rewrite (an already-migrated owner makes its side tables a no-op).
    state.setdefault('seen', set()).add(rel)
    omaps = state.setdefault('omaps', {})
    text = path.read_bytes().decode('utf-8')
    data = json.loads(text)
    style = dump_style(text, data)
    cases = data.get('cases') if isinstance(data, dict) else None
    if not isinstance(cases, list):
        return 0
    candidates = [c for c in cases if isinstance(c, dict) and isinstance(c.get('source'), str)
                  and any(shapes.scan(c['source']))]
    if not candidates and rel not in SIDE_TABLES:
        return 0
    entry = report['files'].setdefault(rel, {'cases': len(candidates), 'migrated': 0, 'sensitive': {}, 'unparsed': []})
    if rel not in SPECS:
        entry['status'] = 'no spec'
        return 0
    if style is None:
        entry['status'] = 'unknown formatting'
        return 0
    patterns = [parse_pattern(p) for p in SPECS[rel]]
    for case in candidates:
        lexical = case.get('id') in LEXICAL.get(rel, ())
        omap = migrate_case(cappu, case, patterns, entry, f"{rel}:{case.get('id')}", lexical)
        if omap is not None:
            omaps[rel, case.get('id')] = omap
            entry['migrated'] += 1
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
    if write and (entry['migrated'] or side):
        ascii_only, tail = style
        path.write_bytes((json.dumps(data, indent=2, ensure_ascii=ascii_only) + tail).encode('utf-8'))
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
    # Owners of side tables first.
    owners = {owner for tables in SIDE_TABLES.values() for owner, _ in tables.values()}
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
