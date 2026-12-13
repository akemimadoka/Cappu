"""Pack fixed ASCII templates; this tool never reads a Cappu source program/IR."""

import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "src/c11_text.cappu"


def _byte_string_literal(data):
    out = ['b"']
    for b in data:
        if b == 0x5C:
            out.append(r"\\")
        elif b == 0x22:
            out.append(r'\"')
        elif b == 0x0A:
            out.append(r"\n")
        elif b == 0x0D:
            out.append(r"\r")
        elif b == 0x09:
            out.append(r"\t")
        elif b == 0x00:
            out.append(r"\0")
        elif 0x20 <= b <= 0x7E:
            out.append(chr(b))
        else:
            out.append(f"\\x{b:02X}")
    out.append('"')
    return "".join(out)


def render():
    lines = ["// Generated fixed text; update with compiler/tools/pack_c11_templates.py.",
             "import root::c11_writer as out;", ""]
    pieces = [(name, (ROOT / "templates/c11" / (name + ".c.inc")).read_text(encoding="ascii"))
              for name in ("headers", "scalar_value", "runtime", "scalar_slice")]
    pieces += list(json.loads((ROOT / "templates/c11/tokens.json").read_text(encoding="ascii")).items())
    for name, value in pieces:
        data = value.encode("ascii")
        lines.append(f"pub fn {name}(w: &mut out::Buffer) {{")
        for chunk in data.splitlines(keepends=True):
            lines.append(f"    out::bytes(&mut *w, {_byte_string_literal(chunk)});")
        lines.append("}\n")
    lines.append("pub fn includes(w: &mut out::Buffer) { headers(&mut *w); scalar_value(w); }\n")
    return "\n".join(lines).rstrip() + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    expected = render()
    if args.check:
        if not TARGET.is_file() or TARGET.read_text(encoding="utf-8") != expected:
            parser.error("packed C11 templates are stale")
    else:
        TARGET.write_text(expected, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
