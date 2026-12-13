"""Rewrite old `struct` / `union` declarations as D065 `type` shape aliases.

    struct A<T> { ... }     ->  type A<T> = { ... };
    union U { ... }         ->  type U = union { ... };

Positions in `.cappu` files come from Stage 0's parser (`__shape-declarations`),
never from text search, so comments, strings and names such as `struct_count`
are untouched. Sources embedded in Rust / Python string literals are found by
a lexical scan and cross-checked against the parser whenever the literal is a
complete program. JSON fixture sources are only reported here: their frozen
expectations carry byte positions in fixture-specific layouts, so they are
migrated together with their verifiers.

Every rewrite comes with an exact old -> new byte offset map (`OffsetMap`).
Already-migrated declarations are not reported again, so re-running is safe.
"""
import argparse
import bisect
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from tools.migrate_match_semicolons import python_literals, rust_literals  # noqa: E402


class Decl:
    """One old declaration: keyword offset, end of name / generics, `}` offset."""

    def __init__(self, union, keyword, head_end, close, terminated):
        self.union, self.keyword, self.head_end = union, keyword, head_end
        self.close, self.terminated = close, terminated

    def key(self):
        return (self.union, self.keyword, self.head_end, self.close, self.terminated)


def locate(cappu, source):
    """Old declarations in `source` per Stage 0, or None if it does not parse."""
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / 'input.cappu'
        path.write_bytes(source.encode('utf-8'))
        run = subprocess.run([str(cappu), '__shape-declarations', str(path)], capture_output=True, text=True)
    if run.returncode != 0:
        return None
    out = []
    for line in run.stdout.split('\n'):
        if line.strip():
            kind, keyword, head_end, close, terminated = line.split()
            out.append(Decl(kind == 'union', int(keyword), int(head_end), int(close), terminated == '1'))
    return out


def edits_for(data, decls, brace=b'}'):
    """Byte edits (offset, old length, new bytes) for `decls` over UTF-8 `data`.

    `brace` is the closing token as written: `}}` inside Rust format strings.
    """
    edits = []
    for d in decls:
        word = b'union' if d.union else b'struct'
        assert data[d.keyword:d.keyword + len(word)] == word, (d.key(), data[d.keyword:d.keyword + 8])
        edits.append((d.keyword, len(word), b'type'))
        # `A {` keeps its space before the brace; `A{` gets one.
        tight = data[d.head_end:d.head_end + 1] == b'{'
        gap = b' = union' if d.union else b' ='
        edits.append((d.head_end, 0, gap + (b' ' if tight else b'')))
        if not d.terminated:
            edits.append((d.close + len(brace), 0, b';'))
    return sorted(edits)


def apply(data, edits):
    out = bytearray(); at = 0
    for offset, length, new in edits:
        out += data[at:offset]; out += new; at = offset + length
    out += data[at:]
    return bytes(out)


class OffsetMap:
    """Old byte offset -> new byte offset for one rewrite.

    An insertion at an offset moves a start-like position there past the new
    bytes and leaves an exclusive end in place, as the D054 tool does. A
    replaced keyword maps its start to the new start and its end to the new end.
    """

    def __init__(self, edits):
        self.edits = edits
        self.points = [offset for offset, _, _ in edits]

    def __call__(self, offset, inclusive=True):
        delta = 0
        for at, length, new in self.edits[:bisect.bisect_right(self.points, offset)]:
            if length == 0:
                if at < offset or (at == offset and inclusive):
                    delta += len(new)
            elif offset >= at + length:
                delta += len(new) - length
            elif offset > at:
                return at + delta + min(offset - at, len(new))
        return offset + delta


def rewrite(source, decls, brace=b'}'):
    data = source.encode('utf-8')
    edits = edits_for(data, decls, brace)
    return apply(data, edits).decode('utf-8'), OffsetMap(edits)


# Lexical scan for embedded sources. A declaration head is the keyword at a
# word boundary, a name, optional generic parameters, then `{` (or `{{`).
HEAD = re.compile(r'(?<![A-Za-z0-9_])(struct|union)(\s+)([A-Za-z_][A-Za-z0-9_]*)(\s*<[^<>{};]*>)?(\s*)(\{)')
# In a format string `{{` is a brace and `{name}` a placeholder, which may
# appear in the declared name or generic parameters (`struct S{i} {{ ... }}`).
FORMAT_HEAD = re.compile(r'(?<![A-Za-z0-9_])(struct|union)(\s+)([A-Za-z_](?:[A-Za-z0-9_]|\{[A-Za-z0-9_.:]*\})*)'
                         r'(\s*<(?:[^<>{};]|\{[A-Za-z0-9_.:]*\})*>)?(\s*)(\{\{)')
RUST_FORMAT = re.compile(
    r'\b(?:(?:format|print|println|eprint|eprintln|panic|format_args)!\('
    r'|(?:write|writeln)!\(\s*[^()"]*?,)\s*r?#*$'
)
NAME_BEFORE = re.compile(r'(?:\bfn|\blet|\bmut|\.|::)\s*$')


def scan(fragment, doubled=False):
    """Old declarations in a literal fragment by lexical scan, and unclosed heads.

    `doubled` marks a format string, whose braces are written `{{` / `}}`.
    Returns (decls, brace, unclosed): `brace` is the closing token as written.
    """
    open_b, close_b = ('{{', '}}') if doubled else ('{', '}')
    decls, unclosed = [], []
    for m in (FORMAT_HEAD if doubled else HEAD).finditer(fragment):
        if NAME_BEFORE.search(fragment[:m.start()]):
            continue
        if not doubled and fragment.startswith('{', m.end(6)):
            # `{{` outside a recognised format string: leave it for review.
            unclosed.append(len(fragment[:m.start(1)].encode('utf-8'))); continue
        keyword = len(fragment[:m.start(1)].encode('utf-8'))
        head = m.end(4) if m.group(4) else m.end(3)
        head_end = len(fragment[:head].encode('utf-8'))
        k = m.end(6); depth = 1
        while k < len(fragment) and depth:
            if fragment.startswith(open_b, k):
                depth += 1; k += len(open_b)
            elif fragment.startswith(close_b, k):
                depth -= 1; k += len(close_b)
            elif doubled and fragment[k] == '{':
                # A `{placeholder}`: its closing `}` is not half of a `}}`.
                end = fragment.find('}', k)
                k = end + 1 if end >= 0 else len(fragment)
            else:
                k += 1
        if depth:
            unclosed.append(keyword); continue
        close = len(fragment[:k - len(close_b)].encode('utf-8'))
        j = k
        while j < len(fragment) and fragment[j] in ' \t':
            j += 1
        decls.append(Decl(m.group(1) == 'union', keyword, head_end, close, fragment[j:j + 1] == ';'))
    return decls, close_b.encode(), unclosed


def is_format(text, a, b, rust):
    """Whether the literal text[a:b] is a format string (doubled braces)."""
    if rust:
        return bool(RUST_FORMAT.search(text[max(0, a - 160):a].rstrip('"')))
    quote = a
    while quote > 0 and text[quote - 1] in '\'"':
        quote -= 1
    start = quote
    while start > 0 and text[start - 1].isalpha():
        start -= 1
    prefix = text[start:quote].lower()
    if len(prefix) <= 2 and 'f' in prefix:
        return True
    return text[b:b + 12].lstrip('\'"').startswith('.format(')


def migrate_cappu(cappu, write, report):
    names = subprocess.run(['git', 'ls-files', '*.cappu'], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
    for name in names:
        path = ROOT / name
        source = path.read_text(encoding='utf-8')
        decls = locate(cappu, source)
        if decls is None:
            report['unparsed'].append(name); continue
        if not decls:
            continue
        new, _ = rewrite(source, decls)
        after = locate(cappu, new)
        if after is None or after:
            report['failed'].append(name); continue
        report['cappu'][name] = len(decls)
        if write:
            path.write_text(new, encoding='utf-8', newline='')


# The tool itself, its tests, and the Stage 0 test that compares both forms on purpose.
SKIP = {
    'tools/migrate_type_shapes.py',
    'tools/tests/test_migrate_type_shapes.py',
    'bootstrap/tests/type_shapes.rs',
}


def migrate_embedded(cappu, write, report, skip):
    for pattern, literals in (('*.rs', rust_literals), ('*.py', python_literals)):
        names = subprocess.run(['git', 'ls-files', pattern], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
        for name in names:
            if name in skip:
                continue
            path = ROOT / name
            text = path.read_text(encoding='utf-8')
            if 'struct' not in text and 'union' not in text:
                continue
            pieces = []
            for a, b in literals(text):
                fragment = text[a:b]
                decls, brace, unclosed = scan(fragment, is_format(text, a, b, pattern == '*.rs'))
                line = text.count('\n', 0, a) + 1
                for _ in unclosed:
                    report['unclosed'].append(f'{name}:{line}')
                if not decls:
                    continue
                if brace == b'}' and '\\' not in fragment:
                    exact = locate(cappu, fragment)
                    if exact is not None:
                        report['cross_checked'] += 1
                        if [d.key() for d in exact] != [d.key() for d in decls]:
                            report['mismatch'].append(f'{name}:{line}'); continue
                new, _ = rewrite(fragment, decls, brace)
                pieces.append((a, b, new))
                report['embedded'][name] = report['embedded'].get(name, 0) + len(decls)
            if pieces and write:
                for a, b, new in sorted(pieces, reverse=True):
                    text = text[:a] + new + text[b:]
                path.write_text(text, encoding='utf-8', newline='')


def report_fixtures(cappu, report):
    names = subprocess.run(['git', 'ls-files', '*.json'], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
    for name in names:
        try:
            data = json.loads((ROOT / name).read_text(encoding='utf-8'))
        except ValueError:
            continue
        cases = data.get('cases') if isinstance(data, dict) else data
        if not isinstance(cases, list):
            continue
        count = 0
        for case in cases:
            if isinstance(case, dict) and isinstance(case.get('source'), str):
                decls, _, _ = scan(case['source'])
                count += bool(decls)
        if count:
            report['fixtures'][name] = count


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--cappu', type=Path, required=True, help='Stage 0 providing __shape-declarations')
    parser.add_argument('--write', action='store_true', help='rewrite files (default: report only)')
    parser.add_argument('--report', type=Path, default=ROOT / 'build/type-shape-migration/report.json')
    args = parser.parse_args(argv)
    cappu = args.cappu.resolve()
    report = dict(cappu={}, embedded={}, fixtures={}, unparsed=[], failed=[], mismatch=[], unclosed=[], cross_checked=0)
    migrate_cappu(cappu, args.write, report)
    migrate_embedded(cappu, args.write, report, SKIP)
    report_fixtures(cappu, report)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    verb = 'rewritten' if args.write else 'to rewrite'
    print(f".cappu: {sum(report['cappu'].values())} declarations in {len(report['cappu'])} files {verb}; "
          f"{len(report['unparsed'])} files Stage 0 rejects, {len(report['failed'])} failed re-check")
    print(f"embedded: {sum(report['embedded'].values())} declarations in {len(report['embedded'])} files {verb}; "
          f"{report['cross_checked']} literals cross-checked, {len(report['mismatch'])} mismatches, "
          f"{len(report['unclosed'])} heads closed outside their literal")
    print(f"JSON fixtures (not rewritten): {sum(report['fixtures'].values())} cases in {len(report['fixtures'])} files")
    print(f'report: {args.report}')
    return 1 if report['failed'] or report['mismatch'] else 0


if __name__ == '__main__':
    sys.exit(main())
