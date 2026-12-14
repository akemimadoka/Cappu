"""Validate frozen B03 inputs against B02 and the existing stage 0 backends.

This is a seed-only preflight. It never counts as Cappu C11 codegen acceptance.
"""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import struct
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from compiler import verify_lexer
from compiler.verify_protocol import exact, returned, decode as decode_json

FIXTURES = ROOT / "compiler/fixtures/scalar-backend/cases.json"


# Cases appended after the frozen C169-C253 block, keyed by the task that owns
# them. They follow the same per-group checks; B38 adds slice-bound E4006
# Traps and the entry boundary for a reference result (backend code 6).
EXTENSIONS = {"C1120": "B7", "C1121": "B7", "C1195": "B38", "C1196": "B38", "C1197": "B38",
              "C1198": "B38", "C1199": "B38", "C1404": "B38"}


class ReferenceFailure(verify_lexer.LexerFailure):
    pass


def decode(output):
    return decode_json(output, ReferenceFailure)


def fixtures():
    data = decode(FIXTURES.read_text(encoding="utf-8"))
    if (type(data.get("schema")) is not int or data["schema"] != 1 or data.get("component") != "scalar-backend"
            or data.get("implementation_status") not in {"planned", "active"}):
        raise ReferenceFailure("manifest_error", "invalid frozen B03 manifest for seed-only preflight")
    cases = data["cases"]
    frozen = [c for c in cases if "extension" not in c]
    if ([c["id"] for c in cases] != [f"C{i}" for i in range(169, 254)] + list(EXTENSIONS)
            or [c["id"] for c in frozen] != [f"C{i}" for i in range(169, 254)]
            or any(c.get("extension") != EXTENSIONS[c["id"]] for c in cases[len(frozen):])):
        raise ReferenceFailure("manifest_error", "missing or duplicate frozen B03 case")
    groups = {name: sum(c["group"] == name for c in frozen)
              for name in ("N01", "N02", "N03", "entry-boundary")}
    if groups != {"N01": 31, "N02": 22, "N03": 30, "entry-boundary": 2}:
        raise ReferenceFailure("manifest_error", "frozen B03 coverage differs")
    if len({c["name"] for c in cases}) != len(cases):
        raise ReferenceFailure("manifest_error", "duplicate B03 case name")
    original = {c["id"]: c for component in ("binding", "typed") for c in verify_lexer.fixtures(component)}
    for case in cases:
        source = case["source"].encode("utf-8")
        expected = case["expected"]
        if type(case["target_bits"]) is not int or case["target_bits"] != 64:
            raise ReferenceFailure("manifest_error", "B03 preflight requires the frozen 64-bit target")
        if case["group"] == "N01":
            outcome = expected["outcome"]
            if (outcome["status"] != "returned" or set(outcome) != {"status", "value"}
                    or type(outcome["value"]) not in (int, bool, type(None))):
                raise ReferenceFailure("manifest_error", "invalid fixed scalar result")
        elif case["group"] == "N03":
            outcome = expected["outcome"]
            codes = {"E4010", "E4006"} if case.get("extension") == "B38" else {"E4010"}
            if outcome["status"] != "trapped" or outcome["code"] not in codes:
                raise ReferenceFailure("manifest_error", "invalid fixed scalar Trap")
            at = outcome["byte_offset"]
            if type(at) is not int or not 0 <= at < len(source):
                raise ReferenceFailure("manifest_error", "invalid fixed Trap position")
        elif case["group"] == "N02":
            old = original[case["frozen_from"]]
            error = expected["diagnostic"]
            frozen = {"phase": 1 if old["component"] == "binding" else 2,
                      "code": old["expected"]["diagnostic"], "byte_offset": old["expected"]["byte_offset"]}
            if case["source"] != old["source"] or not exact(error, frozen):
                raise ReferenceFailure("manifest_error", "B03 rejection differs from its frozen component oracle")
            seed = expected["seed_diagnostic"]
            if (not re.fullmatch(r"E[0-9]{4}", seed["code"])
                    or any(type(seed[k]) is not int or seed[k] < 1 for k in ("line", "column"))):
                raise ReferenceFailure("manifest_error", "invalid seed static diagnostic")
        elif case["group"] == "entry-boundary":
            error = expected["backend_diagnostic"]
            boundaries = [{"code": 1, "byte_offset": 0}, {"code": 2, "byte_offset": 3}]
            if case.get("extension") == "B38":
                boundaries = [{"code": 6, "byte_offset": 3}]
            if not any(exact(error, boundary) for boundary in boundaries):
                raise ReferenceFailure("manifest_error", "invalid fixed entry boundary")
    return cases


def require_equal(case, actual, expected, kind):
    if not exact(actual, expected):
        raise ReferenceFailure(kind, f"{case['id']}: expected {expected!r}, observed {actual!r}")


def check_query(case, output):
    expected = case["expected"]
    if case["group"] == "N02":
        error = expected["diagnostic"]
        value = {"data": {"None": True}, "error": {"Some": {
            "phase": error["phase"], "code": error["code"],
            "position": verify_lexer.position(case["source"].encode("utf-8"), error["byte_offset"])}}}
    else:
        error = expected.get("backend_diagnostic", {"code": 0, "byte_offset": 0})
        value = {"data": {"Some": {"entry_code": error["code"], "entry_byte": error["byte_offset"]}},
                 "error": {"None": True}}
    require_equal(case, decode(output), returned(value), "query_mismatch")


def check_diagnostic(case, output, expected):
    locations = re.findall(r":(\d+):(\d+): error\[(E[0-9]+)\]:", output)
    codes = re.findall(r"error\[(E[0-9]+)\]", output)
    if locations != [(str(expected["line"]), str(expected["column"]), expected["code"])] or codes != [expected["code"]]:
        raise ReferenceFailure("reference_mismatch", f"{case['id']}: wrong diagnostic: {output}")


def check_outcome(case, output):
    expected = case["expected"]["outcome"]
    if expected["status"] == "returned":
        require_equal(case, decode(output), returned(expected["value"]), "reference_mismatch")
    else:
        position = verify_lexer.position(case["source"].encode("utf-8"), expected["byte_offset"])
        check_diagnostic(case, output, {**position, "code": expected["code"]})


def driver():
    return """import compiler::source as text;
import compiler::typed as typed;
type Data = { entry_code:u8,entry_byte:usize };
type Output = { data:Option<Data>,error:Option<typed::Diagnostic> };
fn entry(p:&typed::Program)->Data {
    let mut i=0usize;
    while i<typed::function_count(p) {
        let f=typed::function(p,i);let t=f.name;
        if t.end-t.start==4 && typed::source_byte(p,t.start)==109
            && typed::source_byte(p,t.start+1)==97 && typed::source_byte(p,t.start+2)==105
            && typed::source_byte(p,t.start+3)==110 {
            if f.parameters.count!=0 { return Data{entry_code:2,entry_byte:t.start}; }
            if f.result_type==7 || f.result_type==8 { return Data{entry_code:6,entry_byte:t.start}; }
            return Data{entry_code:0,entry_byte:0};
        }
        i=i+1;
    }
    return Data{entry_code:1,entry_byte:0};
}
fn failed(code:u8,at:text::Position)->Output {
    return Output{data:None,error:Some(typed::Diagnostic{phase:0,code:code,position:at})};
}
fn main()->Output {
    let mut bytes=vec_new::<u8>();let status=io_read_input(&mut bytes);
    if status!=0 { return failed(status,text::Position{byte_offset:0,line:1,column:1}); }
    match text::from_bytes(bytes) {
        Err(at)=>{ return failed(254,at); },
        Ok(source)=>{ match typed::analyze(source,64) {
            Err(e)=>{ return Output{data:None,error:Some(e)}; },
            Ok(p)=>{ return Output{data:Some(entry(&p)),error:None}; },
        }; },
    };
}
"""


def accept(recorder, compiler, cc):
    cases = fixtures()
    root = recorder.directory / "scalar-reference"
    root.mkdir()
    (root / "main.cappu").write_text(driver(), encoding="utf-8", newline="\n")
    manifest = root / "cappu.toml"
    manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler='
                        + json.dumps(verify_lexer.COMPILER_MANIFEST.as_posix()) + "\n", encoding="utf-8")
    suffix = ".exe" if os.name == "nt" else ""
    binary = root / ("query" + suffix)
    recorder.run([compiler, "build", manifest, "-o", binary, "--cc", cc, *verify_lexer.QUERY_BUILD], kind="native_build_failure")
    isolated = root / "standalone"
    isolated.mkdir()
    copied = isolated / binary.name
    shutil.copy2(binary, copied)
    records = []
    for case in cases:
        folder = root / case["id"]
        folder.mkdir()
        source = folder / "source input.cappu"
        source.write_bytes(case["source"].encode("utf-8"))
        options = ["--input", source, "--fuel", "50000000"]
        vm = recorder.run([compiler, "run", manifest, *options], kind="execution_failure")
        native = recorder.run([copied, *options], cwd=isolated,
                              env={**os.environ, "PATH": ""}, kind="execution_failure")
        check_query(case, vm)
        check_query(case, native)
        record = {"id": case["id"], "group": case["group"], "status": "passed",
                  "source_sha256": verify_lexer.digest(source),
                  "directory": folder.relative_to(recorder.directory).as_posix()}
        if case["group"] == "N02":
            output = recorder.run([compiler, "check", source], expected=1, kind="decision_mismatch")
            check_diagnostic(case, output, case["expected"]["seed_diagnostic"])
        elif case["group"] == "entry-boundary":
            recorder.run([compiler, "check", source], kind="decision_mismatch")
        else:
            status = 0 if case["group"] == "N01" else 3
            check_outcome(case, recorder.run([compiler, "run", source], expected=status))
            target = folder / ("seed-program" + suffix)
            recorder.run([compiler, "build", source, "-o", target, "--cc", cc], kind="native_build_failure")
            standalone = isolated / (case["id"] + suffix)
            shutil.copy2(target, standalone)
            check_outcome(case, recorder.run([standalone], expected=status, cwd=isolated,
                                            env={**os.environ, "PATH": ""}, kind="execution_failure"))
            record.update(binary=standalone.relative_to(recorder.directory).as_posix(),
                          binary_sha256=verify_lexer.digest(standalone),
                          c_sha256=verify_lexer.digest(target.with_suffix(".c")))
        records.append(record)
    return {"mode": "seed-only", "cappu_c11_producer_verified": False,
            "query_binary": copied.relative_to(recorder.directory).as_posix(),
            "query_binary_sha256": verify_lexer.digest(copied),
            "query_c_sha256": verify_lexer.digest(binary.with_suffix(".c")), "cases": records}


def main(argv=None):
    import verify
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cappu", required=True, type=Path)
    parser.add_argument("--cc")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--timeout", type=float, default=600)
    args = parser.parse_args(argv)
    if args.timeout <= 0:
        parser.error("--timeout must be positive")
    def run(ctx):
        binary = args.cappu.resolve()
        if not binary.is_file():
            raise verify.Failure("tool_missing", "stage 0 executable is missing", incomplete=True)
        if struct.calcsize("P") != 8:
            raise verify.Failure("unsupported_target", "preflight requires a 64-bit host", incomplete=True)
        ctx.report["compiler_sha256"] = verify_lexer.digest(binary)
        ctx.report["scalar_manifest_sha256"] = verify_lexer.digest(FIXTURES)
        ctx.report["scalar_reference"] = accept(ctx.recorder, binary, ctx.cc)
    gate = verify.Gate("scalar-reference", run, tools=("cc",))
    directory = (args.output or ROOT / "build/scalar-reference" / uuid.uuid4().hex).resolve()
    previous = os.environ.get("CC")
    try:
        if args.cc is not None:
            os.environ["CC"] = args.cc
        report = verify.run_gates(directory, args.timeout, gates=(gate,), complete_acceptance=False)
    except (OSError, ValueError) as error:
        print(f"verification[incomplete]: {error}", file=sys.stderr)
        return 2
    finally:
        if previous is None:
            os.environ.pop("CC", None)
        else:
            os.environ["CC"] = previous
    print(f"Scalar reference {report['status']} (seed-only, scoped): {directory / 'report.json'}", flush=True)
    return {"passed": 0, "failed": 1, "incomplete": 2}[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
