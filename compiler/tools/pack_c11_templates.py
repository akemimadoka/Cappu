"""Pack fixed ASCII templates; this tool never reads a Cappu source program/IR."""

import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "src/c11_text.cappu"


def render():
    lines = ["// Generated fixed text; update with compiler/tools/pack_c11_templates.py.",
             "import root::c11_writer as out;", ""]
    pieces = [(name, (ROOT / "templates/c11" / (name + ".c.inc")).read_text(encoding="ascii"))
              for name in ("headers", "scalar_value", "runtime", "scalar_slice")]
    pieces += list(json.loads((ROOT / "templates/c11/tokens.json").read_text(encoding="ascii")).items())
    for name, value in pieces:
        data = value.encode("ascii")
        lines.append(f"pub fn {name}(w: &mut out::Buffer) {{")
        for at in range(0, len(data), 4):
            chunk = data[at:at + 4]
            lines.append(f"    out::word(&mut *w, {int.from_bytes(chunk, 'little')}u32, {len(chunk)});")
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
