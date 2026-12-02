"""Check Cappu expression origins against frozen rows and actual seed execution."""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import uuid

from compiler import verify_lexer


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "compiler/fixtures/source-origins/cases.json"


class OriginFailure(verify_lexer.LexerFailure):
    pass


def fixtures():
    data = json.loads(FIXTURES.read_text(encoding="utf-8"))
    if (data.get("schema") != 1 or data.get("component") != "source-origins"
            or data.get("implementation_status") != "active"):
        raise OriginFailure("manifest_error", "invalid source-origin manifest")
    cases = data["cases"]
    if [case["id"] for case in cases] != [f"C{i}" for i in range(134, 144)]:
        raise OriginFailure("manifest_error", "missing or duplicate frozen source-origin case")
    for case in cases:
        source = case["source"].encode("utf-8")
        expected = case["expected"]
        if not expected["origins"] or any(type(at) is not int or not 0 <= at < len(source)
                                          for at in expected["origins"]):
            raise OriginFailure("manifest_error", f"{case['id']}: invalid origin offsets")
        if expected["outcome"]["status"] not in {"returned", "trapped"}:
            raise OriginFailure("manifest_error", f"{case['id']}: invalid outcome")
    return cases


def driver(count):
    fields = ",".join(f"o{i}:usize" for i in range(count))
    values = ",".join(f"o{i}:get(&p,{i})" for i in range(count))
    return f"""import compiler::source as text;
import compiler::typed as typed;
struct Data {{ nodes:usize,{fields} }}
struct Output {{ data:Option<Data>,error:Option<typed::Diagnostic> }}
fn get(p:&typed::Program,at:usize)->usize {{
    if at<typed::node_count(p) {{ return typed::origin(p,at); }}
    return 0;
}}
fn failed(code:u8,at:text::Position)->Output {{
    return Output{{data:None,error:Some(typed::Diagnostic{{phase:0,code:code,position:at}})}};
}}
fn main()->Output {{
    let zero=text::Position{{byte_offset:0,line:1,column:1}};
    let mut bytes=vec_new::<u8>();
    let status=io_read_input(&mut bytes);
    if status!=0 {{ return failed(status,zero); }}
    match text::from_bytes(bytes) {{
        Err(at)=>{{ return failed(254,at); }},
        Ok(source)=>{{ match typed::analyze(source,64) {{
            Err(error)=>{{ return Output{{data:None,error:Some(error)}}; }},
            Ok(p)=>{{ return Output{{data:Some(Data{{nodes:typed::node_count(&p),{values}}}),error:None}}; }},
        }} }},
    }}
}}
"""


def check_origins(case, output):
    if output.get("status") != "returned":
        raise OriginFailure("execution_failure", f"{case['id']}: query did not return")
    result = output["value"]
    if result["error"] != {"None": True} or "Some" not in result["data"]:
        raise OriginFailure("outcome_mismatch", f"{case['id']}: query failed: {result}")
    data = result["data"]["Some"]
    expected = case["expected"]["origins"]
    actual = [data[f"o{i}"] for i in range(len(expected))]
    if data["nodes"] != len(expected) or actual != expected:
        raise OriginFailure("outcome_mismatch", f"{case['id']}: expected {expected}, observed {data}")


def check_reference(case, output):
    expected = case["expected"]["outcome"]
    if expected["status"] == "returned":
        actual = json.loads(output)
        if actual["status"] != "returned" or actual["value"] != expected["value"]:
            raise OriginFailure("reference_mismatch", f"{case['id']}: wrong seed value: {actual}")
        if (any(actual.get(key, []) != [] for key in ("issued", "consumed", "capabilities_consumed"))
                or actual.get("choices_used", 0) != 0):
            raise OriginFailure("reference_mismatch", f"{case['id']}: unexpected resource effects")
        return
    position = verify_lexer.position(case["source"].encode("utf-8"), expected["byte_offset"])
    locations = re.findall(r":(\d+):(\d+): error\[(E[0-9]+)\]:", output)
    if locations != [(str(position["line"]), str(position["column"]), expected["code"])]:
        raise OriginFailure("reference_mismatch", f"{case['id']}: wrong seed Trap position: {output}")


def accept(recorder, compiler, cc):
    cases = fixtures()
    root = recorder.directory / "source-origins"
    root.mkdir()
    source = root / "main.cappu"
    source.write_text(driver(max(len(case["expected"]["origins"]) for case in cases)),
                      encoding="utf-8", newline="\n")
    manifest = root / "cappu.toml"
    manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler='
                        + json.dumps(verify_lexer.COMPILER_MANIFEST.as_posix()) + "\n",
                        encoding="utf-8", newline="\n")
    suffix = ".exe" if os.name == "nt" else ""
    binary = root / ("origin-query" + suffix)
    recorder.run([compiler, "build", manifest, "-o", binary, "--cc", cc], kind="native_build_failure")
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
        arguments = ["--input", source, "--fuel", "50000000"]
        vm = json.loads(recorder.run([compiler, "run", manifest, *arguments], kind="execution_failure"))
        native = json.loads(recorder.run([copied, *arguments], cwd=isolated,
                                        env={**os.environ, "PATH": ""}, kind="execution_failure"))
        check_origins(case, vm)
        check_origins(case, native)
        if vm != native:
            raise OriginFailure("outcome_mismatch", f"{case['id']}: query backends disagree")
        expected_exit = 0 if case["expected"]["outcome"]["status"] == "returned" else 3
        check_reference(case, recorder.run([compiler, "run", source], expected=expected_exit))
        reference = folder / ("reference-program" + suffix)
        recorder.run([compiler, "build", source, "-o", reference, "--cc", cc], kind="native_build_failure")
        reference_copy = isolated / (case["id"] + suffix)
        shutil.copy2(reference, reference_copy)
        check_reference(case, recorder.run([reference_copy], expected=expected_exit, cwd=isolated,
                                           env={**os.environ, "PATH": ""}, kind="execution_failure"))
        records.append({"id": case["id"], "status": "passed", "origins": case["expected"]["origins"],
                        "source_sha256": verify_lexer.digest(source),
                        "query_binary_sha256": verify_lexer.digest(copied),
                        "query_c_sha256": verify_lexer.digest(binary.with_suffix(".c")),
                        "reference_binary_sha256": verify_lexer.digest(reference_copy),
                        "reference_c_sha256": verify_lexer.digest(reference.with_suffix(".c"))})
    return records


def main():
    from verify import Failure, Recorder

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cappu", required=True, type=Path)
    parser.add_argument("--cc", default=os.environ.get("CC", "gcc" if os.name == "nt" else "cc"))
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    directory = (args.output or ROOT / "build/source-origins" / uuid.uuid4().hex).resolve()
    recorder = Recorder(directory, 600)
    report = {"schema": 1, "scope": "source_origin_component", "complete_acceptance": False,
              "status": "incomplete", "started_utc": datetime.now(timezone.utc).isoformat(),
              "commands": recorder.commands}
    try:
        if not args.cappu.is_file() or shutil.which(args.cc) is None:
            raise Failure("tool_missing", "stage 0 executable or C compiler is missing", incomplete=True)
        report["compiler_sha256"] = verify_lexer.digest(args.cappu)
        report["manifest_sha256"] = verify_lexer.digest(FIXTURES)
        report["revision"] = recorder.run(["git", "rev-parse", "HEAD"]).strip()
        paths = recorder.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"]).split("\0")
        report["inputs"] = {name: verify_lexer.digest(ROOT / name) for name in paths if name and (ROOT / name).is_file()}
        report["cases"] = accept(recorder, args.cappu.resolve(), args.cc)
        report["status"] = "passed"
        changed = [name for name, digest in report["inputs"].items()
                   if not (ROOT / name).is_file() or verify_lexer.digest(ROOT / name) != digest]
        if changed:
            report.update(status="incomplete", kind="inputs_changed", changed=changed)
    except (Failure, OriginFailure, OSError, ValueError, KeyError, TypeError) as error:
        report.update(status="incomplete" if getattr(error, "incomplete", False) else "failed",
                      kind=getattr(error, "kind", "verification_error"), error=str(error))
    finally:
        report["finished_utc"] = datetime.now(timezone.utc).isoformat()
        (directory / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                                               encoding="utf-8", newline="\n")
    print(f"Source origins {report['status']}: {directory / 'report.json'}", flush=True)
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
