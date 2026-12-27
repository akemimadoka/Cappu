"""Observe actual F0 union ASTs and refusal by owners without member proofs."""
import argparse
import copy
import json
import os
import re
from pathlib import Path
import shutil
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from compiler import verify_aggregate_parser as aggregate
from compiler import verify_resource_parser as resource
from compiler import verify_scalar_reference as protocol
from compiler import verify_c11, verify_aggregate_c11
from compiler.verify_lexer import COMPILER_MANIFEST, LexerFailure, digest, position, QUERY_BUILD

FIXTURES = ROOT / "compiler/fixtures/variants/parser.json"


def fixtures():
    data = protocol.decode(FIXTURES.read_text(encoding="utf-8"))
    if (type(data.get("schema")) is not int or data["schema"] != 1
            or data.get("component") != "variant-parser" or data.get("range") != "C1600-C1649"
            or [c["id"] for c in data["cases"]] != [f"C{i}" for i in range(1600, 1624)]):
        raise LexerFailure("manifest_error", "invalid union parser matrix")
    cases = data["cases"]
    if len({c["name"] for c in cases}) != 24 or sum("diagnostic" in c["expected"] for c in cases) != 6:
        raise LexerFailure("manifest_error", "incomplete union parser matrix")
    for c in cases:
        if not isinstance(c["source"], str) or not c["source"] or not isinstance(c["expected"], dict):
            raise LexerFailure("manifest_error", "invalid union parser case")
        if "union_name_offset" in c:
            at = c["union_name_offset"]
            if (type(at) is not int or at < 5 or c["source"].encode()[at-5:at] != b"type "
                    or not re.match(rb"[A-Za-z_][A-Za-z0-9_]*(?:<[A-Za-z_][A-Za-z0-9_]*>)? = union \{", c["source"].encode()[at:])):
                raise LexerFailure("manifest_error", "invalid union refusal location")
    return cases


def check_tree(raw, data, expected):
    reader = resource.read_tree if "base" in expected else aggregate.read_tree
    aggregate.require(protocol.exact(reader(raw, data), expected), "union AST differs from independent tree")


def negative_controls(raw, data, expected):
    mutations = []
    for kind in (1, 2, 4, True, 3.0):
        bad = copy.deepcopy(raw); bad[2][0][0] = kind; mutations.append(("declaration-kind-" + repr(kind), bad))
    bad = copy.deepcopy(raw); bad[2][0][2][0] = len(raw[3]); mutations.append(("foreign-field-range", bad))
    bad = copy.deepcopy(raw); bad[3].append(copy.deepcopy(raw[3][0])); mutations.append(("unclaimed-field", bad))
    bad = copy.deepcopy(raw); bad[3][0][2] = True; mutations.append(("boolean-embedded-flag", bad))
    bad = copy.deepcopy(raw); bad[3][0][0] = copy.deepcopy(raw[3][1][0]); mutations.append(("wrong-field-source", bad))
    for name, bad in mutations:
        try:
            check_tree(bad, data, expected)
        except (ValueError, KeyError, IndexError, TypeError):
            continue
        raise LexerFailure("negative_control_failure", name + " accepted")
    return [name for name, _ in mutations]


def guard_driver():
    return """import compiler::source as text;
import compiler::types as types;
import compiler::resource_types as signatures;
import compiler::resource_flow as flow;
type Diagnostic = { phase:u8,code:u8,at:usize };
type Output = { ordinary:Diagnostic,signature:Diagnostic,checked:Diagnostic };
fn source(bytes:&Vec<u8>)->Option<text::Source>{
    let mut copy=vec_new::<u8>();let mut i:usize=0;
    while i<vec_len(bytes){match vec_try_push(&mut copy,vec_get_copy(bytes,i)){Some(_)=>{return None;},None=>{}};i=i+1;}
    match text::from_bytes(copy){Ok(value)=>{return Some(value);},Err(_)=>{return None;}};
}
fn ordinary(bytes:&Vec<u8>)->Diagnostic{
    match source(bytes){Some(s)=>{match types::analyze(s,64){Err(e)=>{return Diagnostic{phase:e.phase,code:e.code,at:e.position.byte_offset};},Ok(_)=>{return Diagnostic{phase:0,code:0,at:0};}};},None=>{return Diagnostic{phase:255,code:255,at:0};}};
}
fn signature(bytes:&Vec<u8>)->Diagnostic{
    match source(bytes){Some(s)=>{match signatures::analyze(s){Err(e)=>{return Diagnostic{phase:e.phase,code:e.code,at:e.position.byte_offset};},Ok(_)=>{return Diagnostic{phase:0,code:0,at:0};}};},None=>{return Diagnostic{phase:255,code:255,at:0};}};
}
fn checked(bytes:&Vec<u8>)->Diagnostic{
    let grants=vec_new::<flow::Grant>();
    match source(bytes){Some(s)=>{match flow::analyze(s,64,&grants){Err(e)=>{return Diagnostic{phase:e.phase,code:e.code,at:e.position.byte_offset};},Ok(_)=>{return Diagnostic{phase:0,code:0,at:0};}};},None=>{return Diagnostic{phase:255,code:255,at:0};}};
}
fn main()->Output{let mut bytes=vec_new::<u8>();let _=io_read_input(&mut bytes);return Output{ordinary:ordinary(&bytes),signature:signature(&bytes),checked:checked(&bytes)};}
"""


def accept(recorder, compiler, cc, result):
    result.update(status="incomplete", mode="actual-cappu-union-parser", parser_verified=False,
                  active_member_semantics_verified=False, cases=[], guard_cases=[])
    root = recorder.directory / "variant-parser"; root.mkdir()
    isolated = root / "standalone"; isolated.mkdir()
    suffix = ".exe" if os.name == "nt" else ""
    def build(name, manifest):
        target = root / (name + suffix)
        recorder.run([compiler, "build", manifest, "-o", target, "--cc", cc, *QUERY_BUILD], kind="native_build_failure")
        copied = isolated / target.name; shutil.copy2(target, copied)
        result[name] = dict(binary=copied.relative_to(recorder.directory).as_posix(), binary_sha256=digest(copied),
                            c=target.with_suffix(".c").relative_to(recorder.directory).as_posix(), c_sha256=digest(target.with_suffix(".c")))
        return copied
    parser = build("parser", COMPILER_MANIFEST)
    for c in fixtures():
        folder = root / c["id"]; folder.mkdir()
        source = folder / "input.cappu"; source.write_bytes(c["source"].encode())
        row = dict(id=c["id"], status="incomplete", directory=folder.relative_to(recorder.directory).as_posix(), source_sha256=digest(source)); result["cases"].append(row)
        error = c["expected"].get("diagnostic"); outputs = []
        for engine in ("vm", "native"):
            target = folder / (engine + ".json")
            command = [compiler, "run", COMPILER_MANIFEST] if engine == "vm" else [parser]
            stdout = recorder.run([*command, "--input", source, "--output", target, "--fuel", "50000000"], expected=13 if error else 0,
                                  cwd=isolated, env={**os.environ, "PATH": ""} if engine == "native" else None)
            verify_c11.check_driver(c["id"], stdout, 3 if error else 0, error["code"] if error else 0,
                                   position(source.read_bytes(), error["byte_offset"]) if error else None)
            aggregate.require(target.exists() == (not error), "wrong parser output presence")
            if not error:
                raw = protocol.decode(target.read_text(encoding="utf-8")); check_tree(raw, source.read_bytes(), c["expected"])
                outputs.append(target.read_bytes())
                if c["id"] == "C1600" and engine == "native":result["negative_controls"] = negative_controls(raw, source.read_bytes(), c["expected"])
        if not error:
            aggregate.require(outputs[0] == outputs[1], "VM/native AST bytes differ"); row["output_sha256"] = digest(folder / "native.json")
        row["status"] = "passed"
    guard = root / "guard-source"; guard.mkdir()
    (guard / "main.cappu").write_text(guard_driver(), encoding="utf-8", newline="\n")
    manifest = guard / "cappu.toml"
    manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler=' + json.dumps(COMPILER_MANIFEST.as_posix()) + '\n', encoding="utf-8", newline="\n")
    query = build("query", manifest)
    emitters = [(name, driver, build(name, driver)) for name, driver in [("scalar", verify_c11.DRIVER), ("aggregate", verify_aggregate_c11.DRIVER)]]
    for c in (c for c in fixtures() if "union_name_offset" in c):
        source = root / c["id"] / "input.cappu"; at = c["union_name_offset"]
        ordinary = c.get("layout_error", dict(phase=0,code=0,at=0))
        if "ordinary_resource_start" in c:ordinary = dict(phase=1, code=10, at=c["ordinary_resource_start"])
        expected = dict(ordinary=ordinary, signature=c.get('signature_error',dict(phase=0,code=0,at=0)),
                        checked=c.get('checked_error',dict(phase=5,code=10,at=at)))
        for engine, command in [("vm", [compiler,"run",manifest]), ("native", [query])]:
            raw = recorder.run([*command,"--input",source,"--fuel","50000000"],cwd=isolated,env={**os.environ,"PATH":""} if engine=="native" else None)
            aggregate.require(protocol.exact(protocol.decode(raw),protocol.returned(expected)), "unproved union entered check owner")
        for name, driver, binary in emitters:
            for engine, command in [("vm",[compiler,"run",driver]), ("native",[binary])]:
                target = root / (c["id"]+"-"+name+"-"+engine+".c")
                raw = recorder.run([*command,"--input",source,"--output",target,"--fuel","50000000"],expected=13,cwd=isolated,env={**os.environ,"PATH":""} if engine=="native" else None)
                code = 64 + ordinary["code"] if ordinary["phase"] else 10
                failure_at = ordinary["at"] if ordinary["phase"] else (at if name == "aggregate" else 0)
                verify_c11.check_driver(c["id"],raw,3,code,position(source.read_bytes(),failure_at))
                aggregate.require(not target.exists(), "unproved union produced C")
        result["guard_cases"].append(dict(id=c["id"],status="passed",ordinary=ordinary,signature=expected["signature"],checked=expected["checked"]))
    result.update(status="passed",parser_verified=True)


def main(argv=None):
    import verify
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--cappu",required=True,type=Path);p.add_argument("--cc");p.add_argument("--output",type=Path);p.add_argument("--timeout",type=float,default=600);args=p.parse_args(argv)
    if args.timeout<=0:p.error("--timeout must be positive")
    def run(ctx):
        tool=args.cappu.resolve()
        if not tool.is_file():raise verify.Failure("tool_missing","Stage 0 executable missing",incomplete=True)
        ctx.report.update(compiler_sha256=digest(tool),variant_parser_manifest_sha256=digest(FIXTURES),variant_parser={});accept(ctx.recorder,tool,ctx.cc,ctx.report["variant_parser"])
    previous=os.environ.get("CC")
    try:
        if args.cc is not None:os.environ["CC"]=args.cc
        report=verify.run_gates((args.output or ROOT/"build/variant-parser"/uuid.uuid4().hex).resolve(),args.timeout,gates=(verify.Gate("variant-parser",run,tools=("cc",)),),complete_acceptance=False)
    finally:
        if previous is None:os.environ.pop("CC",None)
        else:os.environ["CC"]=previous
    print("Union parser",report["status"],"(syntax and refusal boundaries only)");return {"passed":0,"failed":1,"incomplete":2}[report["status"]]

if __name__=="__main__":raise SystemExit(main())
