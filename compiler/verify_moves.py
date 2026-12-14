"""Check Cappu's whole-value move analysis; no aggregate execution or partial moves."""

import argparse
import copy
import json
import os
from pathlib import Path
import re
import shutil
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from compiler import verify_scalar_reference as protocol
from compiler.verify_lexer import COMPILER_MANIFEST, digest, position, QUERY_BUILD

FIXTURES = ROOT / "compiler/fixtures/aggregate-layout/moves.json"
DRIVER = """import compiler::moves as moves;import compiler::typed as typed;import compiler::source as text;
type Output = {accepted:bool,nodes:usize,locals:usize,functions:usize,error:Option<typed::Diagnostic>};
fn failed(error:typed::Diagnostic)->Output{return Output{accepted:false,nodes:0,locals:0,functions:0,error:Some(error)};}
fn main()->Output{
 let mut bytes=vec_new::<u8>();let status=io_read_input(&mut bytes);
 if status!=0{return failed(typed::Diagnostic{phase:255,code:status,position:text::Position{byte_offset:0,line:1,column:1}});}
 match text::from_bytes(bytes){Err(p)=>{return failed(typed::Diagnostic{phase:255,code:254,position:p});},Ok(source)=>{
  match moves::analyze(source,64){Err(error)=>{return failed(error);},Ok(p)=>{
   return Output{accepted:true,nodes:moves::node_count(&p),locals:moves::local_count(&p),functions:moves::function_count(&p),error:None};
  },};
 },};
}
"""


def require(test, message):
    if not test:
        raise ValueError(message)


def fixtures():
    data = protocol.decode(FIXTURES.read_text(encoding="utf-8"))
    require(data["schema"] == 1 and type(data["schema"]) is int
            and data["component"] == "aggregate-moves" and data["scope"] == "whole-value-moves", "invalid move manifest")
    cases = data["cases"]
    require([c["id"] for c in cases] == [f"C{i}" for i in (*range(522, 555), *range(1252, 1256))]
            and len({c["name"] for c in cases}) == len(cases), "missing or repeated move cases")
    require(all(c["seed_decision"] in {"accepted", "invalid", "unsupported"} for c in cases), "invalid seed decision category")
    return cases


def validate(case, value):
    require(set(value) == {"accepted", "nodes", "locals", "functions", "error"}
            and type(value["accepted"]) is bool, "invalid move observation fields")
    for k in ("nodes", "locals", "functions"):
        require(type(value[k]) is int and value[k] >= 0, "invalid move observation count")
    expected = case["expected"]
    require(value["accepted"] is expected["accepted"], "wrong move decision")
    if not expected["accepted"]:
        e = expected["error"]
        require(protocol.exact(value, {"accepted": False, "nodes": 0, "locals": 0, "functions": 0,
                "error": {"Some": {"phase": e["phase"], "code": e["code"],
                                     "position": position(case["source"].encode(), e["byte_offset"])}}}), "wrong move diagnostic")
    else:
        source = case["source"]
        locals_ = re.findall(r"\blet\s+(?:mut\s+)?([a-zA-Z_]\w*)", source)
        require(protocol.exact(value["error"], {"None": True}) and value["nodes"] > 0
                and value["locals"] == sum(n != "_" for n in locals_)
                and value["functions"] == len(re.findall(r"\bfn\s+", source)), "move owner lost typed source tables")


def negative_controls(case, value):
    if case["expected"]["accepted"]:
        changes = [("boolean-node-count", lambda v: v.__setitem__("nodes", True)),
                   ("lost-local-table", lambda v: v.__setitem__("locals", v["locals"] + 1)),
                   ("wrong-function-count", lambda v: v.__setitem__("functions", 0)),
                   ("hidden-success-diagnostic", lambda v: v.__setitem__("error", {"Some": {}}))]
    else:
        changes = [("hidden-move-error", lambda v: v.__setitem__("error", {"None": True})),
                   ("wrong-error-phase", lambda v: v["error"]["Some"].__setitem__("phase", 2)),
                   ("wrong-move-position", lambda v: v["error"]["Some"]["position"].__setitem__("byte_offset", 0))]
    for name, change in changes:
        bad = copy.deepcopy(value)
        change(bad)
        try:
            validate(case, bad)
        except (ValueError, KeyError, TypeError):
            continue
        raise ValueError(name + " was accepted")
    return [name for name, _ in changes]


def owner_boundary(recorder, compiler, cc, root, result):
    folder = root / "owner-boundary"
    folder.mkdir()
    (folder / "main.cappu").write_text("import compiler::moves as moves;import compiler::c11 as c11;"
        "fn bad(p:&moves::Program){let _=c11::emit(p);}fn main(){}", encoding="utf-8", newline="\n")
    manifest = folder / "cappu.toml"
    manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler=' + json.dumps(COMPILER_MANIFEST.as_posix()) + '\n', encoding="utf-8", newline="\n")
    binary = folder / ("must-not-exist.exe" if os.name == "nt" else "must-not-exist")
    for command in ([compiler, "check", manifest], [compiler, "build", manifest, "-o", binary, "--cc", cc, *QUERY_BUILD]):
        output = recorder.run(command, expected=1)
        require("E2001" in output and "moves::Program" in output and "typed::Program" in output,
                "move owner bypassed executable IR boundary")
        require(not binary.exists() and not binary.with_suffix(".c").exists(), "move-only owner produced executable output")
    result["owner_boundary"] = "passed"


def accept(recorder, compiler, cc, result):
    result.update(status="incomplete", scope="whole-value-moves", partial_moves_verified=False,
                  executable_ir_verified=False, aggregate_codegen_verified=False, cases=[], negative_controls=[])
    root = recorder.directory / "moves"
    root.mkdir()
    (root / "main.cappu").write_text(DRIVER, encoding="utf-8", newline="\n")
    manifest = root / "cappu.toml"
    manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler=' + json.dumps(COMPILER_MANIFEST.as_posix()) + '\n', encoding="utf-8", newline="\n")
    binary = root / ("query.exe" if os.name == "nt" else "query")
    recorder.run([compiler, "build", manifest, "-o", binary, "--cc", cc, *QUERY_BUILD], kind="native_build_failure")
    standalone = root / "standalone"
    standalone.mkdir()
    copied = standalone / binary.name
    shutil.copy2(binary, copied)
    result.update(binary_sha256=digest(copied), c_sha256=digest(binary.with_suffix(".c")))
    for case in fixtures():
        folder = root / case["id"]
        folder.mkdir()
        source = folder / "input.cappu"
        source.write_text(case["source"], encoding="utf-8", newline="\n")
        record = {"id": case["id"], "status": "incomplete", "source_sha256": digest(source)}
        result["cases"].append(record)
        decision = case["seed_decision"]
        seed = recorder.run([compiler, "check", source], expected={"accepted": 0, "invalid": 1, "unsupported": 2}[decision])
        require(("checked" in seed) if decision == "accepted" else
                (("error[E0002]" in seed) if decision == "unsupported" else ("error[E" in seed)), "unexpected independent seed decision")
        observed = []
        for mode, command in (("vm", [compiler, "run", manifest]), ("native", [copied])):
            output = recorder.run([*command, "--input", source, "--fuel", "30000000"], cwd=standalone,
                                  env={**os.environ, "PATH": ""} if mode == "native" else None)
            (folder / (mode + ".json")).write_text(output, encoding="utf-8", newline="\n")
            data = protocol.decode(output)
            require(protocol.exact(data, protocol.returned(data.get("value"))), "wrong move result protocol")
            validate(case, data["value"])
            if mode == "native" and case["id"] in {"C522", "C523"}:
                result["negative_controls"] += negative_controls(case, data["value"])
            observed.append(data)
        require(protocol.exact(*observed), "VM/native move decisions differ")
        record.update(status="passed", output_sha256=digest(folder / "native.json"), seed_decision=case["seed_decision"])
    owner_boundary(recorder, compiler, cc, root, result)
    result["status"] = "passed"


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
            raise verify.Failure("tool_missing", "stage 0 executable missing", incomplete=True)
        ctx.report["compiler_sha256"] = digest(compiler)
        ctx.report["move_manifest_sha256"] = digest(FIXTURES)
        ctx.report["moves"] = {}
        accept(ctx.recorder, compiler, ctx.cc, ctx.report["moves"])

    previous = os.environ.get("CC")
    try:
        if args.cc is not None:
            os.environ["CC"] = args.cc
        directory = (args.output or ROOT / "build/moves" / uuid.uuid4().hex).resolve()
        report = verify.run_gates(directory, args.timeout, gates=(verify.Gate("aggregate-moves", run, tools=("cc",)),), complete_acceptance=False)
    except (OSError, ValueError) as error:
        print(f"verification[incomplete]: {error}", file=sys.stderr)
        return 2
    finally:
        if previous is None:
            os.environ.pop("CC", None)
        else:
            os.environ["CC"] = previous
    print(f"Aggregate moves {report['status']} (scoped): {directory / 'report.json'}", flush=True)
    return {"passed": 0, "failed": 1, "incomplete": 2}[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
