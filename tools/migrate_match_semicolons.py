"""Insert `;` after old-grammar match statements (match becomes an expression).

Positions come from Stage 0's old statement grammar (`__match-statement-ends`),
never from text search, so `pub match` tables, comments and reserved-word
negatives are untouched. Old two-statement forms such as `match x {} -1;`
stay two statements because the `;` goes right after the match's `}`.
"""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def locate(cappu, source):
    """Byte offsets after each match statement, or None if the old grammar rejects it."""
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / 'input.cappu'
        path.write_bytes(source.encode('utf-8'))
        run = subprocess.run([str(cappu), '__match-statement-ends', str(path)], capture_output=True, text=True)
    if run.returncode != 0:
        return None
    # Already-terminated matches are skipped, so re-running after a merge is safe.
    data = source.encode('utf-8')
    return [end for end in map(int, run.stdout.split()) if data[end:end + 1] != b';']


def insert(source, ends):
    data = source.encode('utf-8')
    for end in sorted(ends, reverse=True):
        data = data[:end] + b';' + data[end:]
    return data.decode('utf-8')


def migrate_file(cappu, path, write):
    source = path.read_text(encoding='utf-8')
    ends = locate(cappu, source)
    if ends is None:
        return 'unparsed', 0
    if ends and write:
        path.write_text(insert(source, ends), encoding='utf-8', newline='')
    return 'ok', len(ends)


IDENT = set('abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_')
# Tokens before `match` that make it a name, not a statement.
NAME_BEFORE = ('fn', 'let', 'mut', 'pub', 'class', 'struct', 'union', 'concept', 'linear', 'copy', '.', '::')


def _word_before(text, at):
    j = at - 1
    while j >= 0 and text[j] in ' \t\r\n':
        j -= 1
    if j >= 0 and text[j] == '.':
        return '.'
    if j >= 1 and text[j - 1:j + 1] == '::':
        return '::'
    end = j + 1
    while j >= 0 and text[j] in IDENT:
        j -= 1
    return text[j + 1:end]


def heuristic_ends(text):
    """Offsets after `}` of statement-form matches in a Cappu fragment.

    Returns (ends, skipped) where skipped lists match offsets that look like
    statements but whose closing brace is outside the fragment.
    """
    ends, skipped = [], []
    at = 0
    while True:
        at = text.find('match', at)
        if at < 0:
            return sorted(ends), skipped
        start = at; at += 5
        if (start > 0 and text[start - 1] in IDENT) or (at < len(text) and text[at] in IDENT):
            continue
        if _word_before(text, start) in NAME_BEFORE:
            continue
        k = at
        while k < len(text) and text[k] in ' \t\r\n':
            k += 1
        if k >= len(text) or text[k] in '{=:;,)<>"' + "'":
            continue
        # scrutinee ends at the first `{` outside parentheses / brackets
        depth = 0
        while k < len(text):
            c = text[k]
            if c in '([':
                depth += 1
            elif c in ')]':
                depth -= 1
                if depth < 0:
                    break
            elif c == '{' and depth == 0:
                break
            elif c in ';}"' + "'" and depth == 0:
                break
            k += 1
        if k >= len(text) or text[k] != '{':
            continue
        braces = 0; open_at = k
        while k < len(text):
            if text[k] == '{':
                braces += 1
            elif text[k] == '}':
                braces -= 1
                if braces == 0:
                    break
            k += 1
        if k >= len(text):
            skipped.append(start)
            continue
        if '=>' not in text[open_at:k]:
            continue
        after = k + 1
        n = after
        while n < len(text) and text[n] in ' \t':
            n += 1
        if n < len(text) and text[n] == ';':
            continue
        if _arm_tail(text, after):
            continue
        ends.append(after)


def _arm_tail(text, after):
    """Whether the match ending at `after` is the last item of an arm body `=> { ... }`."""
    n = after
    while n < len(text) and text[n] in ' \t\r\n':
        n += 1
    if n >= len(text) or text[n] != '}':
        return False
    braces = 0; j = n
    while j >= 0:
        if text[j] == '}':
            braces += 1
        elif text[j] == '{':
            braces -= 1
            if braces == 0:
                break
        j -= 1
    j -= 1
    while j >= 0 and text[j] in ' \t\r\n':
        j -= 1
    return j >= 1 and text[j - 1:j + 1] == '=>'


def rust_literals(text):
    """(start, end) of the contents of Rust string literals, skipping comments and chars."""
    out = []; i = 0; n = len(text)
    while i < n:
        c = text[i]
        if text.startswith('//', i):
            i = text.find('\n', i); i = n if i < 0 else i
        elif text.startswith('/*', i):
            i = text.find('*/', i + 2); i = n if i < 0 else i + 2
        elif c == 'r' and (i == 0 or text[i - 1] not in IDENT) and i + 1 < n and text[i + 1] in '#"':
            j = i + 1; hashes = 0
            while j < n and text[j] == '#':
                hashes += 1; j += 1
            if j < n and text[j] == '"':
                close = '"' + '#' * hashes
                end = text.find(close, j + 1)
                out.append((j + 1, end)); i = end + len(close)
            else:
                i += 1
        elif c == '"':
            j = i + 1
            while j < n and text[j] != '"':
                j += 2 if text[j] == '\\' else 1
            out.append((i + 1, j)); i = j + 1
        elif c == "'" and i + 2 < n and (text[i + 2] == "'" or (text[i + 1] == '\\' and "'" in text[i + 2:i + 6])):
            i = text.find("'", i + 2) + 1
        else:
            i += 1
    return out


def python_literals(text):
    import io, tokenize
    out = []
    lines = text.splitlines(keepends=True)
    starts = [0]
    for line in lines:
        starts.append(starts[-1] + len(line))
    fstart = getattr(tokenize, 'FSTRING_START', None)
    fend = getattr(tokenize, 'FSTRING_END', None)
    pending = []
    for tok in tokenize.generate_tokens(io.StringIO(text).readline):
        # Python 3.12+ splits f-strings into START / MIDDLE / END tokens.
        if fstart is not None and tok.type == fstart:
            pending.append(tok)
            continue
        if fend is not None and tok.type == fend:
            first = pending.pop()
            if not pending:
                a = starts[first.start[0] - 1] + first.end[1]
                b = starts[tok.start[0] - 1] + tok.start[1]
                out.append((a, b))
            continue
        if pending:
            continue
        if tok.type == tokenize.STRING:
            a = starts[tok.start[0] - 1] + tok.start[1]; b = starts[tok.end[0] - 1] + tok.end[1]
            body = text[a:b]; q = 0
            while body[q] not in '\'"':
                q += 1
            quote = body[q:q + 3] if body[q:q + 3] in ('"""', "\'\'\'") else body[q]
            out.append((a + q + len(quote), b - len(quote)))
    return out


def migrate_embedded(cappu, path, literals, write, report):
    text = path.read_text(encoding='utf-8')
    inserts = []
    for a, b in literals(text):
        fragment = text[a:b]
        if 'match' not in fragment:
            continue
        ends, skipped = heuristic_ends(fragment)
        for s in skipped:
            report['skipped'].append(f'{path.relative_to(ROOT)}:{text.count(chr(10), 0, a + s) + 1}')
        if ends and '\\' not in fragment:
            exact = locate(cappu, fragment)
            if exact is not None:
                report['cross_checked'] += 1
                if exact != ends:
                    report['mismatch'].append(f'{path.relative_to(ROOT)}:{text.count(chr(10), 0, a) + 1}')
                    continue
        inserts.extend(a + e for e in ends)
    if inserts and write:
        for at in sorted(inserts, reverse=True):
            text = text[:at] + ';' + text[at:]
        path.write_text(text, encoding='utf-8', newline='')
    return len(inserts)

# JSON fixtures: only byte positions move. Index ranges ({start, count}),
# counts and values stay; token records carry both start and end.
POINT_KEYS = {'at', 'byte_offset'}


def point_key(key):
    return key in POINT_KEYS or key.endswith('_at') or key.endswith('_byte_offset')


def moved(offset, ends, inclusive):
    # A `;` goes in at each end. Starts at an end move past it; an exclusive
    # end equal to it still closes the `}` before the new byte.
    return offset + sum(1 for e in ends if (e <= offset if inclusive else e < offset))


def shift(value, ends, log, path):
    if isinstance(value, dict):
        out = {}
        token = 'start' in value and 'end' in value and 'count' not in value
        for key, item in value.items():
            here = path + [key]
            if isinstance(item, int) and not isinstance(item, bool) and (point_key(key) or (token and key in ('start', 'end'))):
                new = moved(item, ends, key != 'end')
                if new != item:
                    log.append(dict(path='/'.join(map(str, here)), old=item, new=new))
                out[key] = new
            else:
                out[key] = shift(item, ends, log, here)
        return out
    if isinstance(value, list):
        # Per-format tuples hold bare positions next to ids and counts; only
        # values at or past an insertion can be positions there, and the
        # gates compare every such tuple against F0 exactly.
        out = []
        for i, item in enumerate(value):
            if isinstance(item, int) and not isinstance(item, bool):
                new = moved(item, ends, True)
                if new != item:
                    log.append(dict(path='/'.join(map(str, path + [i])), old=item, new=new))
                out.append(new)
            else:
                out.append(shift(item, ends, log, path + [i]))
        return out
    return value


def migrate_json(cappu, write, report_path):
    names = subprocess.run(['git', 'ls-files', 'compiler/fixtures'], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
    insertions = []; unparsed = []
    for name in sorted(n for n in names if n.endswith('.json')):
        path = ROOT / name
        text = path.read_text(encoding='utf-8')
        if 'match' not in text:
            continue
        data = json.loads(text)
        cases = data.get('cases') if isinstance(data, dict) else data
        if not isinstance(cases, list):
            continue
        changed = False
        for index, case in enumerate(cases):
            if not (isinstance(case, dict) and isinstance(case.get('source'), str) and 'match' in case['source']):
                continue
            ends = locate(cappu, case['source'])
            cid = case.get('id', index)
            if ends is None:
                unparsed.append(dict(file=name, case=cid)); continue
            if not ends:
                continue
            log = []
            rest = shift({k: v for k, v in case.items() if k != 'source'}, ends, log, [])
            rest['source'] = insert(case['source'], ends)
            # A frozen digest of the old source follows the rewritten source.
            if rest.get('source_sha256') == hashlib.sha256(case['source'].encode()).hexdigest():
                rest['source_sha256'] = hashlib.sha256(rest['source'].encode()).hexdigest()
                log.append(dict(path='source_sha256', old=case['source_sha256'], new=rest['source_sha256']))
            cases[index] = {k: rest[k] for k in case}
            insertions.append(dict(file=name, case=cid, ends=ends, shifted=log)); changed = True
        if changed and write:
            nl = chr(10)
            indent = 1 if nl + ' "' in text[:200] else (2 if nl + '  "' in text[:200] else None)
            path.write_text(json.dumps(data, ensure_ascii=False, indent=indent) + (nl if text.endswith(nl) else ''),
                            encoding='utf-8', newline=nl)
    report = dict(statements=sum(len(i['ends']) for i in insertions), cases=len(insertions),
                  shifted_fields=sum(len(i['shifted']) for i in insertions),
                  files=sorted({i['file'] for i in insertions}), unparsed=unparsed, insertions=insertions)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding='utf-8')
    print(f"JSON: {report['statements']} match statements in {report['cases']} cases / {len(report['files'])} files, "
          f"{report['shifted_fields']} position fields shifted; {len(unparsed)} sources left to review by hand (old grammar rejects)")
    print(f'insertion list and shift log: {report_path}')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cappu', type=Path, required=True)
    parser.add_argument('--write', action='store_true')
    parser.add_argument('--json', action='store_true', help='migrate compiler/fixtures JSON case sources instead')
    parser.add_argument('--report', type=Path, default=ROOT / 'build/match-migration/json.json')
    args = parser.parse_args(argv)
    if args.json:
        migrate_json(args.cappu.resolve(), args.write, args.report)
        return 0
    files = subprocess.run(['git', 'ls-files', '*.cappu'], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
    total = 0; unparsed = []
    for name in files:
        status, count = migrate_file(args.cappu.resolve(), ROOT / name, args.write)
        total += count
        if status == 'unparsed':
            unparsed.append(name)
    print(f'{len(files)} .cappu files, {total} match statements' + (' rewritten' if args.write else ''))
    for name in unparsed:
        print('  old grammar rejects (review by hand):', name)
    report = dict(skipped=[], mismatch=[], cross_checked=0)
    for pattern, literals in (('*.rs', rust_literals), ('*.py', python_literals)):
        names = subprocess.run(['git', 'ls-files', pattern], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
        count = 0; touched = 0
        for name in names:
            if name in ('tools/migrate_match_semicolons.py', 'bootstrap/tests/match_statements.rs'):
                continue
            n = migrate_embedded(args.cappu.resolve(), ROOT / name, literals, args.write, report)
            count += n; touched += bool(n)
        print(f'{pattern}: {count} embedded match statements in {touched} files')
    print(f"cross-checked complete literals against the old parser: {report['cross_checked']}")
    for item in report['mismatch']:
        print('  heuristic disagrees with old parser (left unchanged):', item)
    for item in report['skipped']:
        print('  closing brace outside literal (review by hand):', item)
    return 1 if report['mismatch'] else 0


if __name__ == '__main__':
    sys.exit(main())
