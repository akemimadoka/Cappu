"""Preflight the frozen A4a behavior with stage 0, without claiming F0/layout validation."""

import argparse
import os
from pathlib import Path
import shutil
import struct
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from compiler import verify_control_reference as reference
from compiler.verify_lexer import LexerFailure, digest, QUERY_BUILD
from compiler.verify_scalar_reference import decode

FIXTURES = ROOT / "compiler/fixtures/aggregate-layout/cases.json"


def fixtures():
    data = decode(FIXTURES.read_text(encoding="utf-8"))
    if (type(data.get("schema")) is not int or data["schema"] != 1
            or data.get("component") != "aggregate-layout" or data.get("implementation_status") != "planned"):
        raise LexerFailure("manifest_error", "invalid frozen A4a manifest")
    cases = data["cases"]
    if [case["id"] for case in cases] != [f"C{i}" for i in range(321, 357)]:
        raise LexerFailure("manifest_error", "missing or duplicate A4a case")
    names = [c.get("name") for c in cases]
    if any(type(name) is not str or not name for name in names) or len(set(names)) != len(names):
        raise LexerFailure("manifest_error", "missing or duplicate A4a name")
    counts = {"returned": 0, "trapped": 0, "rejected": 0}
    for case in cases:
        expected = case["expected"]
        if type(case["target_bits"]) is not int or case["target_bits"] != 64:
            raise LexerFailure("manifest_error", "A4a preflight requires 64 bits")
        if expected["status"] not in counts:
            raise LexerFailure("manifest_error", "unknown A4a outcome")
        counts[expected["status"]] += 1
        if expected["status"] == "rejected":
            valid = set(expected) == {"status", "code"} and expected.get("code") in {
                "E1001", "E1004", "E2001", "E2007", "E2008", "E3001"}
        elif expected["status"] == "trapped":
            valid = (set(expected) == {"status", "code", "byte_offset"} and expected["code"] == "E4010"
                     and type(expected["byte_offset"]) is int
                     and 0 <= expected["byte_offset"] < len(case["source"].encode("utf-8")))
        else:
            valid = set(expected) == {"status", "value"}
        if not valid:
            raise LexerFailure("manifest_error", "invalid frozen A4a semantic outcome")
    if counts != {"returned": 20, "trapped": 2, "rejected": 14}:
        raise LexerFailure("manifest_error", "incomplete A4a frozen coverage")
    return cases


def accept(recorder, compiler, cc, result):
    result.update(mode="seed-only", f0_aggregate_verified=False, layout_metadata_verified=False, cases=[])
    root = recorder.directory / "aggregate-reference"
    root.mkdir()
    isolated = root / "standalone"
    isolated.mkdir()
    suffix = ".exe" if os.name == "nt" else ""
    for case in fixtures():
        folder = root / case["id"]
        folder.mkdir()
        source = folder / "source input.cappu"
        source.write_bytes(case["source"].encode("utf-8"))
        status = case["expected"]["status"]
        record = {"id": case["id"], "status": "incomplete", "expected": status,
                  "directory": folder.relative_to(recorder.directory).as_posix(), "source_sha256": digest(source)}
        result["cases"].append(record)
        target = folder / ("program" + suffix)
        if status == "rejected":
            for command in ([compiler, "check", source], [compiler, "build", source, "-o", target, "--cc", cc, *QUERY_BUILD]):
                reference.check(case, recorder.run(command, expected=1, kind="decision_mismatch"))
            if target.exists() or target.with_suffix(".c").exists():
                raise LexerFailure("artifact_mismatch", "rejected A4a source produced a target")
        else:
            exit_code = 0 if status == "returned" else 3
            reference.check(case, recorder.run([compiler, "run", source], expected=exit_code))
            recorder.run([compiler, "build", source, "-o", target, "--cc", cc, *QUERY_BUILD], kind="native_build_failure")
            binary = isolated / (case["id"] + suffix)
            shutil.copy2(target, binary)
            reference.check(case, recorder.run([binary], expected=exit_code, cwd=isolated,
                                               env={**os.environ, "PATH": ""}, kind="execution_failure"))
            record.update(binary=binary.relative_to(recorder.directory).as_posix(), binary_sha256=digest(binary),
                          c_sha256=digest(target.with_suffix(".c")))
        record["status"] = "passed"


def main(argv=None):
    import verify
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cappu", type=Path, required=True)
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
        ctx.report["compiler_sha256"] = digest(compiler)
        ctx.report["aggregate_manifest_sha256"] = digest(FIXTURES)
        ctx.report["aggregate_reference"] = {}
        accept(ctx.recorder, compiler, ctx.cc, ctx.report["aggregate_reference"])

    previous = os.environ.get("CC")
    try:
        if args.cc is not None:
            os.environ["CC"] = args.cc
        directory = (args.output or ROOT / "build/aggregate-reference" / uuid.uuid4().hex).resolve()
        report = verify.run_gates(directory, args.timeout,
                                 gates=(verify.Gate("aggregate-reference", run, tools=("cc",)),),
                                 complete_acceptance=False)
    except (OSError, ValueError) as error:
        print(f"verification[incomplete]: {error}", file=sys.stderr)
        return 2
    finally:
        if previous is None:
            os.environ.pop("CC", None)
        else:
            os.environ["CC"] = previous
    print(f"Aggregate reference {report['status']} (seed-only, scoped): {directory / 'report.json'}", flush=True)
    return {"passed": 0, "failed": 1, "incomplete": 2}[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
