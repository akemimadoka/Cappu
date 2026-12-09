"""Validate actual Cappu control-flow IR and the C programs it produces."""

import argparse
import copy
import json
import os
from pathlib import Path
import shutil
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from compiler import verify_c11, verify_control_ir as ir, verify_control_reference as reference
from compiler import verify_scalar_reference as protocol
from compiler.verify_lexer import COMPILER_MANIFEST, LexerFailure, digest, position, QUERY_BUILD

FIXTURES = reference.FIXTURES
DIAGNOSTICS = FIXTURES.with_name("diagnostics.json")
REGRESSIONS = FIXTURES.with_name("regressions.json")


def regressions():
    data = protocol.decode(REGRESSIONS.read_text(encoding="utf-8"))
    if (type(data.get("schema")) is not int or data["schema"] != 1
            or data.get("component") != "control-flow-regressions"):
        raise LexerFailure("manifest_error", "invalid A3 regression manifest")
    cases = data["cases"]
    if [c["id"] for c in cases] != [f"C{i}" for i in range(314, 321)]:
        raise LexerFailure("manifest_error", "missing or duplicate A3 regression")
    for case in cases:
        e = case["expected"]
        source = case["source"].encode("utf-8")
        valid = type(case["target_bits"]) is int and case["target_bits"] == 64
        if e["status"] == "rejected":
            d = case["diagnostic"]
            valid &= (set(e) == {"status", "code"} and e["code"] in {"E0001", "E2001"}
                      and set(d) == {"phase", "code", "byte_offset"}
                      and all(type(value) is int for value in d.values())
                      and (d["phase"], d["code"]) in {(1, 4), (2, 11)}
                      and 0 <= d["byte_offset"] < len(source))
        elif e["status"] == "returned":
            valid &= set(e) == {"status", "value"} and type(e["value"]) in {int, bool, type(None)}
        elif e["status"] == "trapped":
            valid &= (set(e) == {"status", "code", "byte_offset"} and e["code"] == "E4010"
                      and type(e["byte_offset"]) is int and 0 <= e["byte_offset"] < len(source))
        else:
            valid = False
        if not valid:
            raise LexerFailure("manifest_error", "invalid fixed A3 regression outcome")
    return cases


def diagnostics(cases):
    data = protocol.decode(DIAGNOSTICS.read_text(encoding="utf-8"))
    if (type(data.get("schema")) is not int or data["schema"] != 1
            or data.get("component") != "control-flow-diagnostics"):
        raise LexerFailure("manifest_error", "invalid A3 diagnostic contract")
    records = data["cases"]
    rejected = {c["id"]: c for c in cases if c["expected"]["status"] == "rejected"}
    if records.keys() != rejected.keys():
        raise LexerFailure("manifest_error", "missing or unexpected A3 diagnostic")
    for name, record in records.items():
        if (set(record) != {"code", "byte_offset"} or type(record["code"]) is not int
                or record["code"] not in {3, 4, 11, 12} or type(record["byte_offset"]) is not int
                or not 0 <= record["byte_offset"] < len(rejected[name]["source"].encode("utf-8"))):
            raise LexerFailure("manifest_error", "invalid frozen A3 diagnostic")
    return records


def query(case, output, errors):
    value = protocol.decode(output)
    if type(value) is not dict or not protocol.exact(value, protocol.returned(value.get("value"))):
        raise LexerFailure("protocol_error", "wrong A3 query protocol")
    payload = value["value"]
    source = case["source"].encode("utf-8")
    if case["expected"]["status"] == "rejected":
        e = errors[case["id"]]
        expected = {"data": {"None": True}, "error": {"Some": {
            "phase": e.get("phase", 2), "code": e["code"], "position": position(source, e["byte_offset"])}}}
        if not protocol.exact(payload, expected):
            raise LexerFailure("outcome_mismatch", f"{case['id']}: wrong typed diagnostic")
        return None, {}
    try:
        ir.require(set(payload) == {"data", "error"}, "wrong query fields")
        ir.require(protocol.exact(payload["error"], {"None": True}) and set(payload["data"]) == {"Some"},
                   "expected a checked program")
        data = payload["data"]["Some"]
        metrics = ir.validate(data, source)
        expected_ir = case.get("ir", {})
        if "locals" in expected_ir:
            ir.require(data["locals"] == expected_ir["locals"], "discard introduced a local")
        if "types" in expected_ir:
            ir.require([data[f"n{i}"]["type_id"] for i in range(data["nodes"])] == expected_ir["types"],
                       "discard lost its initializer type")
        if "discards" in expected_ir:
            ir.require(sum(data[f"s{i}"]["op"] == 7 for i in range(data["steps"])) == expected_ir["discards"],
                       "discard initializer is missing from the plan")
        actual, _ = ir.execute(data, source, fuel=50 if case["expected"]["status"] == "resource" else 100000)
        ir.require(protocol.exact(actual, case["expected"]), "fixed IR replay outcome differs")
        return data, metrics
    except (KeyError, ValueError, TypeError, IndexError, StopIteration) as error:
        raise LexerFailure("ir_mismatch", f"{case['id']}: {error}") from error


def negative_controls(data, source):
    controls = []

    def rejected(changed, name):
        try:
            ir.validate(changed, source)
        except ValueError as error:
            controls.append({"name": name, "status": "passed", "error": str(error)})
            return
        raise LexerFailure("negative_control_failure", f"{name}: invalid IR was accepted")

    bad = copy.deepcopy(data)
    at = next(i for i in range(data["steps"]) if data[f"s{i}"]["op"] == 8)
    bad[f"s{at}"]["op"] = 7
    rejected(bad, "local-used-before-initialization")
    bad = copy.deepcopy(data)
    at = next(i for i in range(data["steps"]) if data[f"s{i}"]["op"] == 10)
    bad[f"s{at}"]["label"] = data["labels"]
    rejected(bad, "unbound-backedge-target")
    bad = copy.deepcopy(data)
    bad["n0"]["type_id"] = True
    rejected(bad, "boolean-type-id")
    bad = copy.deepcopy(data)
    bad[f"n{data['nodes']}"]["kind"] = 1
    rejected(bad, "nonzero-padding")
    return controls


def accept(recorder, compiler, cc, result):
    cases = reference.fixtures()
    if protocol.decode(FIXTURES.read_text(encoding="utf-8"))["implementation_status"] != "active":
        raise LexerFailure("manifest_error", "actual A3 gate requires active fixtures")
    errors = diagnostics(cases)
    extra = regressions()
    errors.update({case["id"]: case["diagnostic"] for case in extra if case["expected"]["status"] == "rejected"})
    cases += extra
    result.update(status="incomplete", mode="actual-cappu-control-flow", cases=[], negative_controls=[])
    result["regressions_manifest_sha256"] = digest(REGRESSIONS)
    root = recorder.directory / "f0-control"
    root.mkdir()
    isolated = root / "standalone"
    isolated.mkdir()
    suffix = ".exe" if os.name == "nt" else ""
    emitter = root / ("emitter" + suffix)
    recorder.run([compiler, "build", verify_c11.DRIVER, "-o", emitter, "--cc", cc, *QUERY_BUILD], kind="native_build_failure")
    query_root = root / "query"
    query_root.mkdir()
    (query_root / "main.cappu").write_text(ir.driver(), encoding="utf-8", newline="\n")
    manifest = query_root / "cappu.toml"
    manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler='
                        + json.dumps(COMPILER_MANIFEST.as_posix()) + "\n", encoding="utf-8")
    checker = query_root / ("query" + suffix)
    recorder.run([compiler, "build", manifest, "-o", checker, "--cc", cc, *QUERY_BUILD], kind="native_build_failure")
    for label, binary in (("emitter", emitter), ("query", checker)):
        copied = isolated / binary.name
        shutil.copy2(binary, copied)
        result[label] = {"binary": copied.relative_to(recorder.directory).as_posix(),
                         "binary_sha256": digest(copied), "c": binary.with_suffix(".c").relative_to(recorder.directory).as_posix(),
                         "c_sha256": digest(binary.with_suffix(".c"))}
    saved = None
    for case in cases:
        folder = root / case["id"]
        folder.mkdir()
        source = folder / "source input.cappu"
        source.write_bytes(case["source"].encode("utf-8"))
        status = case["expected"]["status"]
        record = {"id": case["id"], "status": "incomplete", "expected": status,
                  "directory": folder.relative_to(recorder.directory).as_posix(), "source_sha256": digest(source)}
        result["cases"].append(record)
        options = ["--input", source, "--fuel", "50000000"]
        vm = recorder.run([compiler, "run", manifest, *options], kind="query_execution_failure")
        native = recorder.run([isolated / checker.name, *options], cwd=isolated,
                              env={**os.environ, "PATH": ""}, kind="query_execution_failure")
        if not protocol.exact(protocol.decode(vm), protocol.decode(native)):
            raise LexerFailure("outcome_mismatch", "VM/native IR query differs")
        data, metrics = query(case, vm, errors)
        record.update(metrics)
        if case["name"] == "loop-sum":
            saved = data, source.read_bytes()
        stage = errors[case["id"]].get("phase", 2) + 2 if status == "rejected" else 0
        e = errors.get(case["id"], {"code": 0, "byte_offset": 0})
        expected_position = position(source.read_bytes(), e["byte_offset"]) if stage else None
        for mode in ("vm", "native"):
            target = folder / (mode + ".c")
            command = [compiler, "run", verify_c11.DRIVER] if mode == "vm" else [isolated / emitter.name]
            output = recorder.run([*command, *options, "--output", target], expected=10 + stage if stage else 0,
                                  cwd=isolated, env={**os.environ, "PATH": ""} if mode == "native" else None,
                                  kind="codegen_execution_failure")
            verify_c11.check_driver(case["id"], output, stage, e["code"], expected_position)
            if target.exists() != (stage == 0):
                raise LexerFailure("artifact_mismatch", "wrong A3 output presence")
        if stage:
            reference.check(case, recorder.run([compiler, "check", source], expected=1, kind="decision_mismatch"))
        else:
            if (folder / "vm.c").read_bytes() != (folder / "native.c").read_bytes():
                raise LexerFailure("codegen_mismatch", "VM/native control-flow C differs")
            target = folder / ("program" + suffix)
            recorder.run([cc, "-std=c11", "-O0", "-Wall", "-Wextra", folder / "native.c", "-o", target],
                         kind="generated_c_build_failure")
            binary = isolated / (case["id"] + suffix)
            shutil.copy2(target, binary)
            fuel = ["--fuel", "50"] if status == "resource" else []
            exit_code = 0 if status == "returned" else 3
            reference.check(case, recorder.run([binary, *fuel], expected=exit_code, cwd=isolated,
                            env={**os.environ, "PATH": ""}, kind="generated_execution_failure"))
            reference.check(case, recorder.run([compiler, "run", source, *fuel], expected=exit_code,
                                               kind="reference_execution_failure"))
            record.update(c_sha256=digest(folder / "native.c"), binary=binary.relative_to(recorder.directory).as_posix(),
                          binary_sha256=digest(binary))
        record["status"] = "passed"
    result["negative_controls"] = negative_controls(*saved)
    result["status"] = "passed"
    return result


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
        ctx.report["compiler_sha256"] = digest(binary)
        ctx.report["control_manifest_sha256"] = digest(FIXTURES)
        ctx.report["control_diagnostics_sha256"] = digest(DIAGNOSTICS)
        ctx.report["f0_control"] = {}
        accept(ctx.recorder, binary, ctx.cc, ctx.report["f0_control"])

    previous = os.environ.get("CC")
    try:
        if args.cc is not None:
            os.environ["CC"] = args.cc
        directory = (args.output or ROOT / "build/control-flow" / uuid.uuid4().hex).resolve()
        report = verify.run_gates(directory, args.timeout,
                                 gates=(verify.Gate("f0-control", run, tools=("cc",)),), complete_acceptance=False)
    except (OSError, ValueError) as error:
        print(f"verification[incomplete]: {error}", file=sys.stderr)
        return 2
    finally:
        if previous is None:
            os.environ.pop("CC", None)
        else:
            os.environ["CC"] = previous
    print(f"Control flow {report['status']} (scoped): {directory / 'report.json'}", flush=True)
    return {"passed": 0, "failed": 1, "incomplete": 2}[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
