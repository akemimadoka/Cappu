"""Rewrite old `struct` / `union` declarations as D065 `type` shape aliases.

    struct A<T> { ... }     ->  type A<T> = { ... };
    union U { ... }         ->  type U = union { ... };

Positions in `.cappu` files come from Stage 0's parser (`__shape-declarations`),
never from text search, so comments, strings and names such as `struct_count`
are untouched. Sources embedded in Rust / Python string literals are decoded
(host escapes, format-string braces) and rewritten only at the positions Stage 0
reports for the decoded text; a literal Stage 0 cannot parse, or whose rewrite
does not decode back to the parser rewrite, is reported and left unchanged.
JSON fixture sources are only reported here: their frozen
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


def edits_for(data, decls):
    """Byte edits (offset, old length, new bytes) for `decls` over UTF-8 `data`."""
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
            edits.append((d.close + 1, 0, b';'))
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


def rewrite(source, decls):
    data = source.encode('utf-8')
    edits = edits_for(data, decls)
    return apply(data, edits).decode('utf-8'), OffsetMap(edits)


# Lexical scan, used only to report what the parser could not confirm. A
# declaration head is the keyword at a word boundary, a name, optional generic
# parameters, then `{`; heads inside Cappu comments and literals are skipped.
HEAD = re.compile(r'(?<![A-Za-z0-9_])(struct|union)(\s+)([A-Za-z_][A-Za-z0-9_]*)(\s*<[^<>{};]*>)?(\s*)(\{)')
RUST_FORMAT = re.compile(
    r'\b(?:(?:format|print|println|eprint|eprintln|panic|format_args)!\('
    r'|(?:write|writeln)!\(\s*[^()"]*?,)\s*r?#*$'
)
NAME_BEFORE = re.compile(r'(?:\bfn|\blet|\bmut|\.|::)\s*$')


def cappu_mask(text):
    """Per character: whether it lies in a Cappu comment, string or byte literal."""
    mask = [False] * len(text); i = 0; n = len(text)
    while i < n:
        if text.startswith('//', i):
            j = text.find('\n', i); j = n if j < 0 else j
        elif text.startswith('/*', i):
            j = i + 2; depth = 1
            while j < n and depth:
                if text.startswith('/*', j):
                    depth += 1; j += 2
                elif text.startswith('*/', j):
                    depth -= 1; j += 2
                else:
                    j += 1
        elif text[i] in '"\'' and not (text[i] == "'" and i > 0 and text[i - 1] != 'b'):
            quote = text[i]; j = i + 1
            while j < n and text[j] != quote:
                j += 2 if text[j] == '\\' else 1
            j = min(j + 1, n)
        else:
            i += 1; continue
        for k in range(i, j):
            mask[k] = True
        i = j
    return mask


def scan(fragment):
    """Old declarations in Cappu text by lexical scan, and heads never closed.

    Returns (decls, unclosed). Comments and literals are skipped both when
    looking for heads and when counting braces.
    """
    mask = cappu_mask(fragment)
    decls, unclosed = [], []
    for m in HEAD.finditer(fragment):
        if mask[m.start(1)] or NAME_BEFORE.search(fragment[:m.start()]):
            continue
        keyword = len(fragment[:m.start(1)].encode('utf-8'))
        head = m.end(4) if m.group(4) else m.end(3)
        head_end = len(fragment[:head].encode('utf-8'))
        k = m.end(6); depth = 1
        while k < len(fragment) and depth:
            if not mask[k]:
                depth += {'{': 1, '}': -1}.get(fragment[k], 0)
            k += 1
        if depth:
            unclosed.append(keyword); continue
        close = len(fragment[:k - 1].encode('utf-8'))
        j = k
        while j < len(fragment) and fragment[j] in ' \t':
            j += 1
        decls.append(Decl(m.group(1) == 'union', keyword, head_end, close, fragment[j:j + 1] == ';'))
    return decls, unclosed


def is_format(text, a, b, rust):
    """Whether the literal text[a:b] is a format string (doubled braces)."""
    if rust:
        return bool(RUST_FORMAT.search(text[max(0, a - 160):a].rstrip('"#')))
    prefix = literal_prefix(text, a)
    if 'f' in prefix.lower():
        return True
    return text[b:b + 12].lstrip('\'"').startswith('.format(')


def literal_prefix(text, a):
    """Prefix letters and opening quotes before the contents at text[a], e.g. `rb` + quotes."""
    quote = a
    while quote > 0 and text[quote - 1] in '\'"#':
        quote -= 1
    start = quote
    while start > 0 and text[start - 1].isalpha() and quote - start < 2:
        start -= 1
    return text[start:a]


class Undecodable(ValueError):
    pass


SIMPLE = {'n': '\n', 'r': '\r', 't': '\t', '\\': '\\', "'": "'", '"': '"', '0': '\0'}
PY_SIMPLE = {'\n': '', '\\': '\\', "'": "'", '"': '"', 'a': '\a', 'b': '\b',
             'f': '\f', 'n': '\n', 'r': '\r', 't': '\t', 'v': '\v'}


def decode_host(raw, prefix, rust):
    """Runtime text of a host literal's contents, with `pos[i]` = raw index of char i.

    `pos` has one extra entry, `len(raw)`, so an insertion before the end maps
    too. Raises Undecodable for escapes this tool does not model exactly.
    """
    letters = prefix.lower().rstrip('\'"#')
    if 'r' in letters:
        return raw, list(range(len(raw) + 1))
    out, pos = [], []; i = 0
    while i < len(raw):
        c = raw[i]
        if c != '\\':
            out.append(c); pos.append(i); i += 1; continue
        e = raw[i + 1:i + 2]
        if rust:
            if e in SIMPLE:
                out.append(SIMPLE[e]); pos.append(i); i += 2
            elif e == 'x' and re.fullmatch(r'[0-7][0-9A-Fa-f]', raw[i + 2:i + 4]):
                out.append(chr(int(raw[i + 2:i + 4], 16))); pos.append(i); i += 4
            elif e == 'u' and (m := re.match(r'\{([0-9A-Fa-f_]{1,8})\}', raw[i + 2:])):
                out.append(chr(int(m.group(1).replace('_', ''), 16))); pos.append(i); i += 2 + m.end()
            elif e == '\n':
                i += 2
                while i < len(raw) and raw[i] in ' \t\r\n':
                    i += 1
            else:
                raise Undecodable(f'Rust escape \\{e}')
        else:
            if e in PY_SIMPLE:
                if PY_SIMPLE[e]:
                    out.append(PY_SIMPLE[e]); pos.append(i)
                i += 2
            elif e == 'x' and re.fullmatch(r'[0-9A-Fa-f]{2}', raw[i + 2:i + 4]):
                out.append(chr(int(raw[i + 2:i + 4], 16))); pos.append(i); i += 4
            else:
                # Octal, \N{...}, \u / \U and unknown escapes are not modelled.
                raise Undecodable(f'Python escape \\{e}')
    pos.append(len(raw))
    text = ''.join(out)
    if not rust:
        check_python(raw, prefix, text)
    return text, pos


def check_python(raw, prefix, text):
    """Confirm the decoding against Python itself (format strings without the `f`)."""
    import ast
    letters = ''.join(ch for ch in prefix if ch.isalpha() and ch.lower() != 'f')
    quotes = prefix[len(prefix.rstrip('\'"')):] or '"'
    try:
        value = ast.literal_eval(letters + quotes + raw + quotes)
    except (SyntaxError, ValueError) as error:
        raise Undecodable(f'Python literal: {error}') from None
    if isinstance(value, bytes):
        value = value.decode('latin-1')
    if value != text:
        raise Undecodable('Python literal decodes differently')


def instantiate(template, fill):
    """A format template with `{{`/`}}` undoubled and each `{...}` replaced by `fill`.

    Returns (text, pos): `pos[i]` is the template index char i comes from
    (a placeholder's start for filled chars), plus a final `len(template)`.
    """
    out, pos = [], []; i = 0
    while i < len(template):
        if template.startswith('{{', i) or template.startswith('}}', i):
            out.append(template[i]); pos.append(i); i += 2
        elif template[i] == '{':
            end = template.find('}', i)
            if end < 0:
                raise Undecodable('unterminated placeholder')
            out.extend(fill); pos.extend([i] * len(fill)); i = end + 1
        elif template[i] == '}':
            raise Undecodable('lone } in format string')
        else:
            out.append(template[i]); pos.append(i); i += 1
    pos.append(len(template))
    return ''.join(out), pos


def char_index(text):
    """Byte offset -> char index for UTF-8 `text` (char starts and the end)."""
    index, at = {}, 0
    for i, c in enumerate(text):
        index[at] = i; at += len(c.encode('utf-8'))
    index[at] = len(text)
    return index


def rewrite_literal(parse, raw, prefix, rust, fmt):
    """Rewrite one embedded literal at the positions Stage 0 reports.

    `parse(source)` returns the old declarations Stage 0 finds, or None.
    Returns (new_raw, count) or raises Undecodable. Only parser-confirmed
    declarations are rewritten, and the result must satisfy
    decode(rewritten) == rewrite(decode(original)) for every runtime value of
    the placeholders that this check fills in.
    """
    decoded, hpos = decode_host(raw, prefix, rust)
    for fill in ([''] + ['P'] if fmt else ['']):
        inst, ipos = instantiate(decoded, fill) if fmt else (decoded, list(range(len(decoded) + 1)))
        decls = parse(inst)
        if decls is not None:
            break
    else:
        raise Undecodable('Stage 0 does not parse the literal')
    if not decls:
        return raw, 0
    index = char_index(inst)
    brace = 2 if fmt else 1
    edits = []
    for d in decls:
        word = 'union' if d.union else 'struct'
        k = index[d.keyword]
        if inst[k:k + len(word)] != word or ipos[k + len(word) - 1] != ipos[k] + len(word) - 1:
            raise Undecodable('keyword not written literally')
        tk = ipos[k]
        if hpos[tk + len(word)] != hpos[tk] + len(word):
            raise Undecodable('keyword written with escapes')
        edits.append((hpos[tk], len(word), 'type'))
        h = index[d.head_end]
        gap = (' = union' if d.union else ' =') + (' ' if inst[h:h + 1] == '{' else '')
        edits.append((hpos[ipos[h]], 0, gap))
        if not d.terminated:
            edits.append((hpos[ipos[index[d.close]] + brace], 0, ';'))
    edits.sort()
    out, at = [], 0
    for offset, length, new in edits:
        out.append(raw[at:offset]); out.append(new); at = offset + length
    out.append(raw[at:])
    new_raw = ''.join(out)
    expected, _ = rewrite(inst, decls)
    got, _ = decode_host(new_raw, prefix, rust)
    if fmt:
        got, _ = instantiate(got, fill)
    if got != expected or parse(got) != []:
        raise Undecodable('rewritten literal does not decode to the parser rewrite')
    return new_raw, len(decls)


def migrate_cappu(cappu, write, report):
    names = subprocess.run(['git', 'ls-files', '*.cappu'], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
    for name in names:
        path = ROOT / name
        source = path.read_bytes().decode('utf-8')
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
            path.write_bytes(new.encode('utf-8'))


# The tools themselves, their tests, and the Stage 0 test that compares both forms on purpose.
SKIP = {
    'tools/migrate_type_shapes.py',
    'tools/tests/test_migrate_type_shapes.py',
    'tools/migrate_type_shape_fixtures.py',
    'tools/tests/test_migrate_type_shape_fixtures.py',
    'bootstrap/tests/type_shapes.rs',
}


def migrate_embedded(cappu, write, report, skip):
    def parse(source):
        return locate(cappu, source)

    for pattern, literals in (('*.rs', rust_literals), ('*.py', python_literals)):
        rust = pattern == '*.rs'
        names = subprocess.run(['git', 'ls-files', pattern], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
        for name in names:
            if name in skip:
                continue
            path = ROOT / name
            text = path.read_bytes().decode('utf-8')
            if 'struct' not in text and 'union' not in text:
                continue
            pieces = []
            for a, b in literals(text):
                raw = text[a:b]
                if 'struct' not in raw and 'union' not in raw:
                    continue
                line = text.count('\n', 0, a) + 1
                prefix = literal_prefix(text, a)
                fmt = is_format(text, a, b, rust)
                try:
                    new, count = rewrite_literal(parse, raw, prefix, rust, fmt)
                except Undecodable as error:
                    try:
                        decoded = decode_host(raw, prefix, rust)[0]
                        shown = instantiate(decoded, '')[0] if fmt else decoded
                    except Undecodable:
                        shown = raw
                    decls, unclosed = scan(shown)
                    if decls or unclosed:
                        report['unverified'].append(dict(at=f'{name}:{line}', declarations=len(decls) + len(unclosed),
                                                         reason=str(error)))
                    continue
                if count:
                    report['cross_checked'] += 1
                    pieces.append((a, b, new))
                    report['embedded'][name] = report['embedded'].get(name, 0) + count
            if pieces and write:
                for a, b, new in sorted(pieces, reverse=True):
                    text = text[:a] + new + text[b:]
                path.write_bytes(text.encode('utf-8'))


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
                decls, unclosed = scan(case['source'])
                decls = decls + unclosed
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
    report = dict(cappu={}, embedded={}, fixtures={}, unparsed=[], failed=[], unverified=[], cross_checked=0)
    migrate_cappu(cappu, args.write, report)
    migrate_embedded(cappu, args.write, report, SKIP)
    report_fixtures(cappu, report)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    verb = 'rewritten' if args.write else 'to rewrite'
    print(f".cappu: {sum(report['cappu'].values())} declarations in {len(report['cappu'])} files {verb}; "
          f"{len(report['unparsed'])} files Stage 0 rejects, {len(report['failed'])} failed re-check")
    unverified = report['unverified']
    print(f"embedded: {sum(report['embedded'].values())} declarations in {len(report['embedded'])} files {verb} "
          f"from {report['cross_checked']} parser-confirmed literals; "
          f"{sum(u['declarations'] for u in unverified)} declarations in {len(unverified)} literals "
          f"left for review (not rewritten)")
    print(f"JSON fixtures (not rewritten): {sum(report['fixtures'].values())} cases in {len(report['fixtures'])} files")
    print(f'report: {args.report}')
    return 1 if report['failed'] else 0


if __name__ == '__main__':
    sys.exit(main())
