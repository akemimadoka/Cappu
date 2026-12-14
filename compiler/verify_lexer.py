"""Feed fixed bytes to the Cappu lexer and compare its structured observations."""

import hashlib
import json
import os
from pathlib import Path
import re
import shutil


COMPILER_MANIFEST = Path(__file__).resolve().with_name("cappu.toml")
# Native query drivers (the F0 compiler as a library plus a small driver) are
# built at -O1: their C compiles about three times faster than at Stage 0's
# default -O2. Generated user programs keep their own C compiler flags, and
# Stage 0 reference programs keep the default.
QUERY_BUILD = ("--opt-level", "1")
FIXTURES_DIR = COMPILER_MANIFEST.parent / "fixtures"
REQUIRED = {"lexer": {"C01", "C02", "C03", "C04"}, "parser": {"C05", "C06", "C07", "C08"}}
REQUIRED["parser"].update(f"C{i:02d}" for i in range(79, 87))
REQUIRED["binding"] = {f"C{i:02d}" for i in range(22, 79)}
REQUIRED["typed"] = {f"C{i}" for i in range(87, 134)}
# A2 control-flow front end (parser, binding, B02 boundary).
REQUIRED["parser"].update(f"C{i}" for i in [*range(134, 144), 254, 255, 256])
REQUIRED["parser"].update(f"C{i}" for i in range(379, 399))
REQUIRED["binding"].update(f"C{i}" for i in [*range(144, 155), 257, 258, 259])
REQUIRED["typed"].update(f"C{i}" for i in range(155, 159))
# B7 / L92 byte literals (registered range C1100-C1149).
REQUIRED["lexer"].update(f"C{i}" for i in range(1100, 1112))
REQUIRED["parser"].update({"C1112", "C1113"})
# B38 D058 / L97 byte strings register C1150-C1199.
REQUIRED["lexer"].update(f"C{i}" for i in [*range(1150, 1164), 1166])
REQUIRED["parser"].update(f"C{i}" for i in [1164, *range(1167, 1173)])
REQUIRED["binding"].update(f"C{i}" for i in [1165, 1173, 1174, 1175, 1176])
REQUIRED["typed"].update(f"C{i}" for i in [*range(1177, 1193), *range(1400, 1404)])
REQUIRED["typed"].update(f"C{i}" for i in range(1114, 1120))
DIAGNOSTICS = {
    1: "unterminated_block_comment",
    2: "unexpected_byte",
    3: "token_storage_exhausted",
    4: "invalid_utf8",
    5: "malformed_byte_literal",
    6: "reserved_literal",
    7: "malformed_byte_string",
    255: "fixture_input_allocation_failed",
}


class LexerFailure(ValueError):
    def __init__(self, kind, message):
        self.kind = kind
        super().__init__(message)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def manifest_path(component):
    return FIXTURES_DIR / f"{component}.json"


def all_manifests():
    if not FIXTURES_DIR.is_dir():
        return {}
    return {path.stem: path for path in sorted(FIXTURES_DIR.glob("*.json"))}


def _load_manifest(component, path):
    if not path.is_file():
        raise LexerFailure("manifest_error", f"missing fixture manifest for {component}: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise LexerFailure("manifest_error", f"unreadable fixture manifest {path}: {error}") from error
    if (
        not isinstance(data, dict)
        or data.get("schema") != 1
        or data.get("component") != component
        or data.get("status") != "active"
        or not isinstance(data.get("cases"), list)
    ):
        raise LexerFailure("manifest_error", f"the fixed {component} gate requires an active schema-1 manifest")
    return data["cases"]


def fixtures(component="lexer", *, required=None):
    cases = _load_manifest(component, manifest_path(component))
    seen = set()
    for case in cases:
        if not isinstance(case, dict) or "id" not in case or "component" not in case:
            raise LexerFailure("manifest_error", f"malformed F0 fixture in {component}.json")
        name = case["id"]
        if not isinstance(name, str) or not re.fullmatch(r"C[0-9]{2,}", name) or name in seen:
            raise LexerFailure("manifest_error", f"invalid or duplicate F0 fixture {name}")
        if case["component"] != component:
            raise LexerFailure("manifest_error", f"fixture {name} in {component}.json has component {case['component']}")
        seen.add(name)
    for other_component, other_path in all_manifests().items():
        if other_component == component:
            continue
        other_cases = _load_manifest(other_component, other_path)
        for case in other_cases:
            if not isinstance(case, dict) or "id" not in case:
                raise LexerFailure("manifest_error", f"malformed F0 fixture in {other_component}.json")
            name = case["id"]
            if not isinstance(name, str) or not re.fullmatch(r"C[0-9]{2,}", name) or name in seen:
                raise LexerFailure("manifest_error", f"invalid or duplicate F0 fixture {name}")
            seen.add(name)
    mandatory = REQUIRED.get(component, set()) if required is None else set(required)
    missing = mandatory.difference(case["id"] for case in cases)
    if missing:
        raise LexerFailure("manifest_error", f"missing mandatory {component} fixtures: {sorted(missing)}")
    return cases


def driver(source, token_count):
    # Source bytes are the only lexer input. The output record has fixed fields
    # because the Stage 0 entry ABI cannot expose a private vector owner.
    fields = "\n".join(f"    t{i}: Observation," for i in range(token_count))
    initialize = "\n".join(f"                    t{i}: inspect(&input, &tokens, {i})," for i in range(token_count))
    load = "\n".join(
        f"    if !append_byte(&mut bytes, {byte}) {{ return failure(255, Position {{byte_offset:0,line:1,column:1}}); }}"
        for byte in source
    )
    return f"""import compiler::source as text;
import compiler::lexer as lexer;

type Position = {{ byte_offset: usize, line: usize, column: usize }};
type Observation = {{ token: lexer::Token, position: Position, byte: u8, length: usize, digest: usize }};
type Observed = {{
    count: usize,
    eof: Position,
{fields}
}};
type Failure = {{ code: u8, position: Position }};
type Output = {{ observed: Option<Observed>, failure: Option<Failure> }};

fn inspect(input: &text::Source, tokens: &lexer::Tokens, index: usize) -> Observation {{
    let token = lexer::get(tokens, index);
    let mut byte = 0u8;
    if token.kind == 4 {{ byte = lexer::byte_value(input, token); }}
    let mut length = 0usize;
    let mut digest = 0usize;
    if token.kind == 5 {{
        length = lexer::string_length(input, token);
        let mut at = token.start + 2;
        while at + 1 < token.end {{
            let item = lexer::string_item(input, at);
            digest = (digest * 257 + item.value as usize + 1) % 1000000007;
            at = item.next;
        }}
    }}
    return Observation {{ token: token, position: text::position(input, token.start), byte: byte,
                         length: length, digest: digest }};
}}
fn failure(code: u8, at: Position) -> Output {{
    return Output {{ observed: None, failure: Some(Failure {{code:code, position:at}}) }};
}}
fn append_byte(bytes: &mut Vec<u8>, byte: u8) -> bool {{
    match vec_try_push(bytes, byte) {{
        None => {{ return true; }},
        Some(_) => {{ return false; }},
    }};
}}
fn main() -> Output {{
    let mut bytes = vec_new::<u8>();
{load}
    match text::from_bytes(bytes) {{
        Err(at) => {{ return failure(4, at); }},
        Ok(input) => {{
            match lexer::tokenize(&input) {{
                Err(error) => {{ return failure(error.code, error.position); }},
                Ok(tokens) => {{
                    let count = lexer::count(&tokens);
                    let eof = lexer::eof(&tokens);
                    if count < {token_count} {{
                        return failure(254, eof);
                    }}
                    return Output {{
                        observed: Some(Observed {{
                            count: count,
                            eof: eof,
{initialize}
                        }}),
                        failure: None,
                    }};
                }},
            }};
        }},
    }};
}}
"""


BYTE_ESCAPES = {"n": 10, "r": 13, "t": 9, "0": 0, "\\": 92, "'": 39, '"': 34}


def byte_literal_value(spelling):
    """The value of a well-formed `b'c'` spelling (spec 4.1, L92), else None."""
    if not (spelling.startswith("b'") and spelling.endswith("'") and len(spelling) >= 4):
        return None
    body = spelling[2:-1]
    if len(body) == 1 and body not in "'\\" and 0x20 <= ord(body) <= 0x7E:
        return ord(body)
    if len(body) == 2 and body[0] == "\\" and body[1] in BYTE_ESCAPES:
        return BYTE_ESCAPES[body[1]]
    if (len(body) == 4 and body.startswith("\\x")
            and all(c in "0123456789abcdefABCDEF" for c in body[2:])):
        return int(body[2:], 16)
    return None


def byte_string_value(spelling):
    """The decoded bytes of a well-formed `b"..."` spelling (D058), else None."""
    if not (spelling.startswith('b"') and spelling.endswith('"') and len(spelling) >= 3):
        return None
    body, out, at = spelling[2:-1], [], 0
    while at < len(body):
        c = body[at]
        if c == '"' or not 0x20 <= ord(c) <= 0x7E:
            return None
        if c != "\\":
            out.append(ord(c))
            at += 1
        elif body[at + 1:at + 2] in BYTE_ESCAPES:
            out.append(BYTE_ESCAPES[body[at + 1]])
            at += 2
        elif body[at + 1:at + 2] == "x" and len(body) - at >= 4 and all(c in "0123456789abcdefABCDEF" for c in body[at + 2:at + 4]):
            out.append(int(body[at + 2:at + 4], 16))
            at += 4
        else:
            return None
    return bytes(out)


def string_digest(data):
    digest = 0
    for byte in data:
        digest = (digest * 257 + byte + 1) % 1000000007
    return digest


def position(source, offset):
    before = source[:offset].decode("utf-8")
    return {"byte_offset": offset, "line": before.count("\n") + 1,
            "column": len(before.rsplit("\n", 1)[-1]) + 1}


def check_output(case, data, output):
    def require(condition, detail):
        if not condition:
            raise LexerFailure("outcome_mismatch", f"{case['id']}: {detail}. Observed {output!r}")

    expected = case["expected"]
    require(output["status"] == "returned", "lexer driver did not return")
    result = output["value"]
    if "diagnostic" in expected:
        require(result["observed"] == {"None": True} and "Some" in result["failure"],
                "expected a structured diagnostic")
        actual = result["failure"]["Some"]
        require(DIAGNOSTICS.get(actual["code"]) == expected["diagnostic"],
                "diagnostic kind differs from the fixed fixture")
        require(actual["position"] == position(data, expected["byte_offset"])
                and all(actual["position"][key] == expected[key] for key in ("line", "column")),
                "diagnostic position differs from the fixed fixture")
        return

    require(result["failure"] == {"None": True} and "Some" in result["observed"],
            "expected a token stream")
    actual = result["observed"]["Some"]
    tokens = expected["tokens"]
    require(actual["count"] == len(tokens), "wrong token count")
    eof = expected["eof_byte_offset"]
    require(eof == len(data) and actual["eof"] == position(data, eof), "wrong EOF position")
    positions = []
    previous_end = 0
    for index, spelling in enumerate(tokens):
        entry = actual[f"t{index}"]
        token = entry["token"]
        start, end = token["start"], token["end"]
        require(previous_end <= start < end <= len(data), "invalid or overlapping token span")
        require(data[start:end] == spelling.encode("utf-8"), "wrong token spelling")
        first = spelling[0]
        kind = 3
        value = byte_literal_value(spelling)
        decoded = byte_string_value(spelling)
        if value is not None:
            kind = 4
        elif decoded is not None:
            kind = 5
        elif first.isascii() and (first.isalpha() or first == "_"):
            kind = 1
        elif first.isascii() and first.isdigit():
            kind = 2
        require(token["kind"] == kind, "wrong token kind")
        observed_byte = entry.get("byte")
        require(type(observed_byte) is int, "byte literal value is not an integer")
        require(observed_byte == (value if value is not None else 0), "wrong byte literal value")
        require(type(entry.get("length")) is int and type(entry.get("digest")) is int,
                "byte string observations are not integers")
        require((entry["length"], entry["digest"]) == ((len(decoded), string_digest(decoded)) if decoded is not None else (0, 0)),
                "wrong decoded byte string")
        require(entry["position"] == position(data, start), "wrong token position")
        positions.append({"text": spelling, **entry["position"]})
        previous_end = end
    for fixed in expected.get("positions", []):
        require(fixed in positions, "missing fixed token position")


def accept(recorder, binary, cc):
    return accept_component(recorder, binary, cc, "lexer",
                            lambda case, source: driver(source, len(case["expected"].get("tokens", []))),
                            check_output)


def build_all(recorder, specs):
    """Run independent native builds, concurrently when the recorder supports it."""
    run_many = getattr(recorder, "run_many", None)
    if run_many is not None:
        return run_many(specs)
    return [recorder.run(command, **options) for command, options in specs]


def accept_component(recorder, binary, cc, component, make_driver, check, *, required=None):
    cases = fixtures(component, required=required)
    recorder.run([binary, "check", COMPILER_MANIFEST], kind="decision_mismatch")
    # Prepare every case first, build the independent native consumers in
    # parallel, then run and compare each case in manifest order.
    prepared = []
    for case in cases:
        directory = recorder.directory / (f"f0-{component}-" + case["id"])
        directory.mkdir()
        source = case["source"].encode("utf-8") if "source" in case else bytes(case["source_bytes"])
        (directory / "input.bin").write_bytes(source)
        if "bootstrap_accepts" in case or "bootstrap_decision" in case:
            if "bootstrap_accepts" in case and "bootstrap_decision" in case:
                raise LexerFailure("manifest_error", "ambiguous bootstrap control decision")
            if "bootstrap_accepts" in case and not isinstance(case["bootstrap_accepts"], bool):
                raise LexerFailure("manifest_error", "bootstrap_accepts must be a boolean")
            decision = case.get("bootstrap_decision", "accepted" if case.get("bootstrap_accepts") else "invalid")
            if not isinstance(decision, str) or decision not in {"accepted", "invalid", "unsupported"}:
                raise LexerFailure("manifest_error", "invalid bootstrap control decision")
            control = directory / "source.cappu"
            control.write_bytes(source)
            recorder.run([binary, "check", control], expected={"accepted": 0, "invalid": 1, "unsupported": 2}[decision],
                         kind="decision_mismatch")
        (directory / "main.cappu").write_text(make_driver(case, source), encoding="utf-8", newline="\n")
        manifest = directory / "cappu.toml"
        manifest.write_text(
            '[modules]\nmain = "main.cappu"\n[dependencies]\ncompiler = '
            + json.dumps(COMPILER_MANIFEST.as_posix(), ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        binary_name = f"{component}-fixture" + (".exe" if os.name == "nt" else "")
        artifact = directory / binary_name
        prepared.append((case, directory, source, manifest, binary_name, artifact))
    build_all(recorder, [([binary, "build", manifest, "-o", artifact, "--cc", cc, *QUERY_BUILD],
                          {"kind": "native_build_failure"})
                         for _, _, _, manifest, _, artifact in prepared])
    records = []
    for case, directory, source, manifest, binary_name, artifact in prepared:
        if not artifact.is_file() or not artifact.with_suffix(".c").is_file():
            raise LexerFailure("artifact_failure", f"{case['id']}: missing {component} native artifacts")
        isolated = directory / "standalone"
        isolated.mkdir()
        copied = isolated / binary_name
        shutil.copy2(artifact, copied)
        options = ["--heap-budget", str(case["heap_budget"])] if "heap_budget" in case else []
        if "fuel" in case:
            options += ["--fuel", str(case["fuel"])]
        interpreted = json.loads(recorder.run([binary, "run", manifest, *options],
                                               kind="execution_failure"))
        native = json.loads(recorder.run([copied, *options], cwd=isolated,
                                          env={**os.environ, "PATH": ""}, kind="execution_failure"))
        check(case, source, interpreted)
        check(case, source, native)
        if native != interpreted:
            raise LexerFailure("outcome_mismatch", f"{case['id']}: {component} backends disagree")
        records.append({
            "id": case["id"], "status": "passed", "input_sha256": digest(directory / "input.bin"),
            "binary_sha256": digest(copied), "c_sha256": digest(artifact.with_suffix(".c")),
            "directory": directory.name, "outcome": native["value"],
        })
    return records
