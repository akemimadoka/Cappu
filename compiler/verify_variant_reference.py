"""Preflight frozen A4c cases with Stage 0; this does not verify F0 variants."""
import argparse
import json
import os
from pathlib import Path
import shutil
import struct
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from compiler import verify_resource_reference as reference
from compiler import verify_scalar_reference as scalar
from compiler.verify_lexer import digest

FIXTURES = ROOT / "compiler/fixtures/variants/cases.json"
GROUPS = {"raw-union", "logical-option", "linear-union", "tagged", "linear-option", "stdlib", "flow"}
COUNTS = {"returned": 23, "rejected": 25, "trapped": 1, "unsupported": 4}
REJECT_CODES = {"E3013", "E3006", "E2004", "E3001", "E3002", "E3014", "E2015", "E3003", "E1012", "E2001", "E3016"}
BINDINGS = {"issue": "issue", "release": "consume", "observe": "observe"}


def require(ok, message):
    if not ok:
        raise scalar.ReferenceFailure("manifest_error", message)


def validate(data):
    require(isinstance(data, dict) and type(data.get("schema")) is int and data["schema"] == 1
            and data.get("component") == "variants"
            and data.get("implementation_status") in {"planned", "active"}
            and data.get("range") == "C1500-C1599", "invalid A4c manifest")
    cases = data.get("cases")
    require(isinstance(cases, list) and all(isinstance(c, dict) for c in cases), "invalid A4c cases")
    require([c.get("id") for c in cases] == [f"C{i}" for i in range(1500, 1553)], "missing or reordered A4c cases")
    require(all(isinstance(c.get("name"), str) and c["name"] for c in cases), "missing case name")
    require(len({c["name"] for c in cases}) == len(cases), "duplicate case name")
    require({c.get("group") for c in cases} == GROUPS, "incomplete A4c groups")
    counts = dict.fromkeys(COUNTS, 0)
    for c in cases:
        require(set(c) == {"id", "name", "group", "target_bits", "stdlib", "source", "bindings", "events", "expected"}, "unexpected case fields")
        require(type(c["target_bits"]) is int and c["target_bits"] == 64, "A4c requires 64 bits")
        require(type(c["stdlib"]) is bool, "stdlib must be boolean")
        require(type(c["source"]) is str and c["source"] and "\0" not in c["source"], "missing source")
        require(isinstance(c["bindings"], dict) and all(k in BINDINGS and v == BINDINGS[k] for k, v in c["bindings"].items()), "invalid host bindings")
        require(isinstance(c["events"], list) and all(type(v) is int and v >= 0 for v in c["events"]), "invalid event oracle")
        e = c["expected"]
        require(isinstance(e, dict) and e.get("status") in COUNTS, "invalid expected status")
        counts[e["status"]] += 1
        if e["status"] == "returned":
            require(set(e) == {"status", "value", "issued", "consumed", "capabilities_consumed", "choices_used"}, "incomplete returned oracle")
            require(e["value"] is None or type(e["value"]) in {int, bool}, "invalid scalar result")
            require(type(e["choices_used"]) is int and e["choices_used"] == 0, "invalid choice oracle")
            require(isinstance(e["issued"], list) and isinstance(e["consumed"], list)
                    and isinstance(e["capabilities_consumed"], list), "invalid ledger oracle")
            for item in e["issued"]:
                require(isinstance(item, dict) and set(item) == {"id", "type", "capabilities"}
                        and type(item["id"]) is int and item["id"] >= 0 and type(item["type"]) is str
                        and isinstance(item["capabilities"], list)
                        and all(type(v) is str for v in item["capabilities"]), "invalid issued identity")
            require(all(type(v) is int and v >= 0 for v in e["consumed"]), "invalid consumed identity")
            for item in e["capabilities_consumed"]:
                require(isinstance(item, dict) and set(item) == {"resource", "capability"}
                        and type(item["resource"]) is int and item["resource"] >= 0
                        and type(item["capability"]) is str, "invalid consumed capability")
        elif e["status"] == "trapped":
            require(set(e) == {"status", "code", "byte_offset"} and e["code"] == "E4010"
                    and type(e["byte_offset"]) is int
                    and 0 <= e["byte_offset"] < len(c["source"].encode("utf-8")), "invalid Trap oracle")
        else:
            allowed = {"E0002"} if e["status"] == "unsupported" else REJECT_CODES
            require(set(e) == {"status", "code"} and e["code"] in allowed and not c["events"], "invalid static outcome")
    require(counts == COUNTS, "incomplete A4c outcome matrix")
    return cases


def fixtures():
    return validate(scalar.decode(FIXTURES.read_text(encoding="utf-8")))


def accept(recorder, compiler, cc, result):
    result.update(status="incomplete", mode="seed-only", f0_variants_verified=False,
                  native_reference_programs_verified=False, cases=[])
    root = recorder.directory / "variant-reference"
    root.mkdir()
    isolated = root / "standalone run"
    isolated.mkdir()
    suffix = ".exe" if os.name == "nt" else ""
    for case in fixtures():
        folder = root / case["id"]
        folder.mkdir()
        source = folder / "input source.cappu"
        source.write_bytes(case["source"].encode("utf-8"))
        entry = source
        row = dict(id=case["id"], status="incomplete", expected_status=case["expected"]["status"],
                   directory=folder.relative_to(recorder.directory).as_posix(), source_sha256=digest(source))
        if case["stdlib"]:
            entry = folder / "cappu.toml"
            entry.write_text('[modules]\nmain = ' + json.dumps(source.name)
                             + '\n\n[dependencies]\nstd = '
                             + json.dumps((ROOT / "stdlib/cappu.toml").as_posix()) + '\n',
                             encoding="utf-8", newline="\n")
            row["project_manifest_sha256"] = digest(entry)
        result["cases"].append(row)
        target = folder / ("program" + suffix)
        bindings = [arg for name, operation in case["bindings"].items() for arg in ("--bind", name + "=" + operation)]
        status = case["expected"]["status"]
        if status in {"rejected", "unsupported"}:
            code = 2 if status == "unsupported" else 1
            for command in ([compiler, "check", entry], [compiler, "build", entry, "-o", target, "--cc", cc, *bindings]):
                reference.run_checked(recorder, case, command, expected=code)
            require(not target.exists() and not target.with_suffix(".c").exists(), "rejected source produced an artifact")
        else:
            code = 3 if status == "trapped" else 0
            reference.run_checked(recorder, case, [compiler, "run", entry, *bindings], expected=code)
            recorder.run([compiler, "build", entry, "-o", target, "--cc", cc, *bindings], kind="native_build_failure")
            copied = isolated / (case["id"] + suffix)
            shutil.copy2(target, copied)
            reference.run_checked(recorder, case, [copied], expected=code, cwd=isolated,
                                  env={**os.environ, "PATH": ""}, kind="native_execution_failure")
            row.update(binary=copied.relative_to(recorder.directory).as_posix(), binary_sha256=digest(copied),
                       c_sha256=digest(target.with_suffix(".c")))
        row["status"] = "passed"
    result.update(status="passed", native_reference_programs_verified=True)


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
            raise verify.Failure("tool_missing", "Stage 0 executable missing", incomplete=True)
        if struct.calcsize("P") != 8:
            raise verify.Failure("unsupported_target", "A4c reference requires 64-bit host", incomplete=True)
        ctx.report.update(compiler_sha256=digest(compiler), variant_manifest_sha256=digest(FIXTURES), variant_reference={})
        accept(ctx.recorder, compiler, ctx.cc, ctx.report["variant_reference"])

    previous = os.environ.get("CC")
    try:
        if args.cc is not None:
            os.environ["CC"] = args.cc
        directory = (args.output or ROOT / "build/variant-reference" / uuid.uuid4().hex).resolve()
        report = verify.run_gates(directory, args.timeout, gates=(verify.Gate("variant-reference", run, tools=("cc",)),),
                                  complete_acceptance=False)
    finally:
        if previous is None:
            os.environ.pop("CC", None)
        else:
            os.environ["CC"] = previous
    print(f"Variant reference {report['status']} (seed-only): {directory / 'report.json'}")
    return {"passed": 0, "failed": 1, "incomplete": 2}[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
