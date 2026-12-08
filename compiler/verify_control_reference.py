"""Check frozen A3 semantics with stage 0; this does not verify F0 codegen."""

import argparse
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
from compiler import verify_scalar_reference as reference

FIXTURES = ROOT / "compiler/fixtures/control-flow/cases.json"


def fixtures():
    data = reference.decode(FIXTURES.read_text(encoding="utf-8"))
    if (type(data.get("schema")) is not int or data["schema"] != 1
            or data.get("component") != "control-flow"
            or data.get("implementation_status") not in {"planned", "active"}):
        raise reference.ReferenceFailure("manifest_error", "invalid A3 reference manifest")
    cases = data["cases"]
    if [c["id"] for c in cases] != [f"C{i}" for i in range(260, 314)]:
        raise reference.ReferenceFailure("manifest_error", "missing or duplicate A3 case")
    if len({c["name"] for c in cases}) != len(cases):
        raise reference.ReferenceFailure("manifest_error", "duplicate A3 name")
    totals = {status: 0 for status in ("returned", "trapped", "rejected", "resource")}
    for case in cases:
        e = case["expected"]
        source = case["source"].encode("utf-8")
        if type(case["target_bits"]) is not int or case["target_bits"] != 64:
            raise reference.ReferenceFailure("manifest_error", "A3 reference requires 64 bits")
        if e["status"] not in totals:
            raise reference.ReferenceFailure("manifest_error", "unknown A3 expected status")
        totals[e["status"]] += 1
        if e["status"] == "returned":
            valid = set(e) == {"status", "value"} and type(e["value"]) in (int, bool, type(None))
        elif e["status"] == "trapped":
            valid = (set(e) == {"status", "code", "byte_offset"} and e["code"] == "E4010"
                     and type(e["byte_offset"]) is int and 0 <= e["byte_offset"] < len(source))
        else:
            valid = (set(e) == {"status", "code"}
                     and e["code"] == ("E2001" if e["status"] == "rejected" else "E4004"))
        if not valid:
            raise reference.ReferenceFailure("manifest_error", "invalid frozen A3 oracle")
    if totals != {"returned": 34, "trapped": 8, "rejected": 10, "resource": 2}:
        raise reference.ReferenceFailure("manifest_error", "incomplete frozen A3 coverage")
    return cases


def check(case, output):
    expected = case["expected"]
    if expected["status"] in {"returned", "trapped"}:
        reference.check_outcome({**case, "expected": {"outcome": expected}}, output)
    else:
        # A resource limit cannot stand in for a static type rejection, and a
        # hidden second diagnostic cannot make either observation pass.
        if re.findall(r"error\[(E[0-9]+)\]", output) != [expected["code"]] or '"status"' in output:
            raise reference.ReferenceFailure("reference_mismatch", f"{case['id']}: {output}")


def accept(recorder, compiler, cc, result):
    cases = fixtures()
    result.update(mode="seed-only", f0_control_flow_verified=False, cases=[])
    root = recorder.directory / "control-reference"
    root.mkdir()
    isolated = root / "standalone"
    isolated.mkdir()
    suffix = ".exe" if os.name == "nt" else ""
    for case in cases:
        folder = root / case["id"]
        folder.mkdir()
        source = folder / "source input.cappu"
        source.write_bytes(case["source"].encode("utf-8"))
        status = case["expected"]["status"]
        record = {"id": case["id"], "status": "incomplete", "expected": status,
                  "source_sha256": reference.verify_lexer.digest(source),
                  "directory": folder.relative_to(recorder.directory).as_posix()}
        result["cases"].append(record)
        binary = folder / ("seed-program" + suffix)
        if status == "rejected":
            check(case, recorder.run([compiler, "check", source], expected=1, kind="decision_mismatch"))
            check(case, recorder.run([compiler, "build", source, "-o", binary, "--cc", cc, *verify_lexer.QUERY_BUILD],
                                     expected=1, kind="decision_mismatch"))
            if binary.exists() or binary.with_suffix(".c").exists():
                raise reference.ReferenceFailure("artifact_mismatch", "rejected A3 source produced a target")
        else:
            options = ["--fuel", "50"] if status == "resource" else []
            exit_code = 0 if status == "returned" else 3
            check(case, recorder.run([compiler, "run", source, *options], expected=exit_code))
            recorder.run([compiler, "build", source, "-o", binary, "--cc", cc, *verify_lexer.QUERY_BUILD], kind="native_build_failure")
            copied = isolated / (case["id"] + suffix)
            shutil.copy2(binary, copied)
            check(case, recorder.run([copied, *options], expected=exit_code, cwd=isolated,
                                     env={**os.environ, "PATH": ""}, kind="execution_failure"))
            record.update(binary=copied.relative_to(recorder.directory).as_posix(),
                          binary_sha256=reference.verify_lexer.digest(copied),
                          c_sha256=reference.verify_lexer.digest(binary.with_suffix(".c")))
        record["status"] = "passed"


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
        compiler = args.cappu.resolve()
        if not compiler.is_file():
            raise verify.Failure("tool_missing", "stage 0 executable is missing", incomplete=True)
        if struct.calcsize("P") != 8:
            raise verify.Failure("unsupported_target", "preflight requires a 64-bit host", incomplete=True)
        ctx.report["compiler_sha256"] = reference.verify_lexer.digest(compiler)
        ctx.report["control_manifest_sha256"] = reference.verify_lexer.digest(FIXTURES)
        ctx.report["control_reference"] = {}
        accept(ctx.recorder, compiler, ctx.cc, ctx.report["control_reference"])

    gate = verify.Gate("control-reference", run, tools=("cc",))
    directory = (args.output or ROOT / "build/control-reference" / uuid.uuid4().hex).resolve()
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
    print(f"Control reference {report['status']} (seed-only, scoped): {directory / 'report.json'}", flush=True)
    return {"passed": 0, "failed": 1, "incomplete": 2}[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
