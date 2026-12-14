"""Exercise the actual candidate domain and wide type-ID interfaces, not aggregate semantics."""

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
from compiler import verify_scalar_reference as protocol
from compiler.verify_lexer import COMPILER_MANIFEST, digest, QUERY_BUILD

FIXTURES = ROOT / "compiler/fixtures/aggregate-layout/domains.json"


def fixtures():
    data = protocol.decode(FIXTURES.read_text(encoding="utf-8"))
    if (type(data["schema"]) is not int or data["schema"] != 1
            or data["component"] != "aggregate-type-domains"
            or [c["id"] for c in data["cases"]] != [f"C{i}" for i in range(438, 458)]
            or data["universe"]["id"] != "C458" or data["universe"]["classes"] != 260):
        raise ValueError("invalid type-domain fixture manifest")
    return data


def expression(value):
    if set(value) == {"any"} and value["any"] is True:
        return "d::any()"
    if set(value) in ({"exact"}, {"scalars"}):
        kind, number = next(iter(value.items()))
        if type(number) is not int or not 0 <= number <= (127 if kind == "scalars" else 2**64 - 1):
            # One deliberate invalid scalar mask checks the constructor boundary.
            if not (kind == "scalars" and type(number) is int and number == 128):
                raise ValueError("invalid domain constructor")
        return f"d::{kind}({number})"
    if set(value) == {"intersect"} and type(value["intersect"]) is list and len(value["intersect"]) == 2:
        return "d::intersect(" + ",".join(expression(v) for v in value["intersect"]) + ")"
    raise ValueError("invalid domain expression")


def driver(cases):
    fields = ",".join(c["id"] + ":Observed" for c in cases)
    values = ",".join(c["id"] + ":observe(" + expression(c["expression"]) + ")" for c in cases)
    return ("import compiler::type_domain as d;"
            "type Observed = {domain:d::Domain,resolved:Option<usize>,empty:bool,singleton:bool};"
            "fn observe(value:d::Domain)->Observed{return Observed{domain:value,resolved:d::resolved(value),empty:d::empty(value),singleton:d::singleton(value)};}"
            "type Output = {" + fields + "};fn main()->Output{return Output{" + values + "};}")


UNIVERSE_DRIVER = """import compiler::type_domain as d;
import compiler::types as types;
import compiler::source as text;
import compiler::bind as bind;
import compiler::typed as typed;
import compiler::parser as parser;
type Data = {
 types:usize,declarations:usize,first:usize,last:usize,alias_left:usize,alias_right:usize,
 same:Option<usize>,different_is_empty:bool,parameter_id:usize,result_id:usize,node_id:usize,local_id:usize
};
type Output = {data:Option<Data>,error:u8};
fn failure(code:u8)->Output{return Output{data:None,error:code};}
fn main()->Output{
 let mut bytes=vec_new::<u8>();let status=io_read_input(&mut bytes);
 if status!=0{return failure(status);}
 match text::from_bytes(bytes){Err(_)=>{return failure(254);},Ok(source)=>{
  match types::analyze(source,64){Err(e)=>{return failure(e.code);},Ok(p)=>{
   if types::declaration_count(&p)!=262{return failure(253);}
   let first=types::declaration_type(&p,0);let last=types::declaration_type(&p,259);
   let left=types::declaration_type(&p,260);let right=types::declaration_type(&p,261);
   let token=types::declaration(&p,259).name;let range=parser::Range{start:0,count:0};
   // These Copy records test interface width, not the private checked IR owner.
   let parameter=bind::Parameter{name:token,type_id:last};
   let signature=bind::Signature{name:token,parameters:range,result_type:left,body:0};
   let node=typed::Node{kind:1,type_id:right,operator:0,index:0,scope:0,left:0,right:0,arguments:range,start:0,end:0};
   let local=typed::Local{statement:0,function:0,type_id:last};
   return Output{data:Some(Data{types:types::type_count(&p),declarations:types::declaration_count(&p),
    first:first,last:last,alias_left:left,alias_right:right,
    same:d::resolved(d::intersect(d::exact(left),d::exact(right))),
    different_is_empty:d::empty(d::intersect(d::exact(first),d::exact(last))),
    parameter_id:parameter.type_id,result_id:signature.result_type,node_id:node.type_id,local_id:local.type_id}),error:0};
  },};
 },};
}
"""


def check_observations(observed, cases):
    expected = {c["id"]: c["expected"] for c in cases}
    if not protocol.exact(observed, expected):
        raise ValueError("type domain observation differs from frozen identities/candidates")


def negative_controls(observed, cases):
    bad_id = copy.deepcopy(observed)
    bad_id["C440"]["resolved"]["Some"] = False
    truncated = copy.deepcopy(observed)
    truncated["C451"]["domain"]["identity"] = 0
    extra = copy.deepcopy(observed)
    extra["C999"] = copy.deepcopy(observed["C438"])
    controls = [("boolean-resolved-id", bad_id), ("truncated-high-id", truncated), ("unexpected-domain-row", extra)]
    for name, changed in controls:
        try:
            check_observations(changed, cases)
        except ValueError:
            continue
        raise ValueError(name + " was accepted")
    return [name for name, _ in controls]


def accept(recorder, compiler, cc, result):
    data = fixtures()
    result.update(status="incomplete", scope="candidate-domains-and-interface-width",
                  aggregate_function_semantics_verified=False, queries=[], cases=[])
    root = recorder.directory / "domains"
    root.mkdir()
    standalone = root / "standalone"
    standalone.mkdir()
    for name, source in (("operations", driver(data["cases"])), ("universe", UNIVERSE_DRIVER)):
        folder = root / name
        folder.mkdir()
        (folder / "main.cappu").write_text(source, encoding="utf-8", newline="\n")
        manifest = folder / "cappu.toml"
        manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler='
                            + json.dumps(COMPILER_MANIFEST.as_posix()) + '\n', encoding="utf-8", newline="\n")
        binary = folder / ("query.exe" if os.name == "nt" else "query")
        recorder.run([compiler, "build", manifest, "-o", binary, "--cc", cc, *QUERY_BUILD], kind="native_build_failure")
        copied = standalone / (name + binary.suffix)
        shutil.copy2(binary, copied)
        result["queries"].append({"name": name, "binary": copied.relative_to(recorder.directory).as_posix(),
                                  "binary_sha256": digest(copied), "c": binary.with_suffix(".c").relative_to(recorder.directory).as_posix(),
                                  "c_sha256": digest(binary.with_suffix(".c"))})
        arguments = []
        if name == "universe":
            text = "\n".join(f"class T{i}{{v:u8}}" for i in range(data["universe"]["classes"]))
            text += "\ntype A = {value:u32};\ntype B = {value:u32};\n"
            input_path = folder / "input.cappu"
            input_path.write_text(text, encoding="utf-8", newline="\n")
            result["universe_source_sha256"] = digest(input_path)
            arguments = ["--input", input_path]
        observations = []
        for mode, command in (("vm", [compiler, "run", manifest]), ("native", [copied])):
            output = recorder.run([*command, *arguments, "--fuel", "50000000"], cwd=standalone,
                                  env={**os.environ, "PATH": ""} if mode == "native" else None)
            artifact = folder / (mode + ".json")
            artifact.write_text(output, encoding="utf-8", newline="\n")
            decoded = protocol.decode(output)
            if not protocol.exact(decoded, protocol.returned(decoded.get("value"))):
                raise ValueError("wrong domain query protocol")
            value = decoded["value"]
            if name == "operations":
                check_observations(value, data["cases"])
                if mode == "native":
                    result["negative_controls"] = negative_controls(value, data["cases"])
            elif not protocol.exact(value, {"data": {"Some": data["universe"]["expected"]}, "error": 0}):
                raise ValueError("real aggregate type identities or interface width differ")
            observations.append(decoded)
        if not protocol.exact(*observations):
            raise ValueError("VM/native domain query differs")
        result["queries"][-1]["output_sha256"] = digest(folder / "native.json")
    result["cases"] = [{"id": c["id"], "status": "passed"} for c in data["cases"]] + [{"id": "C458", "status": "passed"}]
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
        ctx.report["type_domains_manifest_sha256"] = digest(FIXTURES)
        ctx.report["type_domains"] = {}
        accept(ctx.recorder, compiler, ctx.cc, ctx.report["type_domains"])

    previous = os.environ.get("CC")
    try:
        if args.cc is not None:
            os.environ["CC"] = args.cc
        directory = (args.output or ROOT / "build/type-domains" / uuid.uuid4().hex).resolve()
        report = verify.run_gates(directory, args.timeout, gates=(verify.Gate("type-domains", run, tools=("cc",)),), complete_acceptance=False)
    except (OSError, ValueError) as error:
        print(f"verification[incomplete]: {error}", file=sys.stderr)
        return 2
    finally:
        if previous is None:
            os.environ.pop("CC", None)
        else:
            os.environ["CC"] = previous
    print(f"Type domains {report['status']} (scoped): {directory / 'report.json'}", flush=True)
    return {"passed": 0, "failed": 1, "incomplete": 2}[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
