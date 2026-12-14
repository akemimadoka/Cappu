"""Check aggregate resolved types and real paths; this is not move checking or executable IR."""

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
from compiler.verify_lexer import COMPILER_MANIFEST, digest, position, QUERY_BUILD
from compiler.verify_types import ZERO as TYPE_ZERO

FIXTURES = ROOT / "compiler/fixtures/aggregate-layout/typing.json"
CAPS = {"nodes": 32, "locals": 16, "projections": 16, "constructors": 16, "initializers": 32}
PATH_CAP = 2
NODE = {"kind": 0, "type_id": 0, "operator": 0, "index": 0, "scope": 0, "left": 0, "right": 0,
        "arguments": {"start": 0, "count": 0}, "start": 0, "end": 0}
LOCAL = {"statement": 0, "function": 0, "type_id": 0}
PROJECTION = {"node": 0, "base": 0, "type_id": 0, "path": {"start": 0, "count": 0}}
CONSTRUCTOR = {"expression": 0, "type_id": 0, "initializers": {"start": 0, "count": 0}}
INITIALIZER = {"syntax": 0, "field": 0, "value": 0}
ZERO = {"nodes": NODE, "locals": LOCAL, "constructors": CONSTRUCTOR, "initializers": INITIALIZER,
        "projections": {"item": PROJECTION, **{f"s{i}": 0 for i in range(PATH_CAP)},
                        **{f"r{i}": TYPE_ZERO["types"] for i in range(PATH_CAP)},
                        **{f"f{i}": TYPE_ZERO["fields"] for i in range(PATH_CAP)}}}
TABLES = {"nodes": ("n", "typed::Node", "resolved_node"), "locals": ("l", "typed::Local", "resolved_local"),
          "projections": ("p", "ObservedProjection", "projection"),
          "constructors": ("c", "bind::Constructor", "resolved_constructor"),
          "initializers": ("i", "bind::Initializer", "resolved_initializer")}


def require(value, message):
    if not value:
        raise ValueError(message)


def fixtures():
    data = protocol.decode(FIXTURES.read_text(encoding="utf-8"))
    require(type(data["schema"]) is int and data["schema"] == 1 and data["component"] == "aggregate-typing"
            and data["scope"] == "types-only", "invalid type-resolution manifest")
    require([c["id"] for c in data["cases"]] == [f"C{i}" for i in range(481, 513)], "invalid type cases")
    require(data["scales"] == [{"id": "C513", "pairs": 256, "fuel": 30000000},
                               {"id": "C514", "pairs": 512, "fuel": 60000000}], "invalid fixed scale inputs")
    return data


def driver(bits):
    token = "lex::Token{kind:0,start:0,end:0}"
    span = "parser::Range{start:0,count:0}"
    ty = "types::Type{kind:0,declaration:0,fields:" + span + ",projections:" + span + ",size:0,alignment:0,copyable:false}"
    field = "types::Field{name:" + token + ",type_id:0,offset:None,embedded:false,visibility:0}"
    projection = "typed::Projection{node:0,base:0,type_id:0,path:" + span + "}"
    zeros = {"nodes": "typed::Node{kind:0,type_id:0,operator:0,index:0,scope:0,left:0,right:0,arguments:" + span + ",start:0,end:0}",
             "locals": "typed::Local{statement:0,function:0,type_id:0}",
             "constructors": "bind::Constructor{expression:0,type_id:0,initializers:" + span + "}",
             "initializers": "bind::Initializer{syntax:0,field:0,value:0}"}
    p_fields, p_values, p_zeros = [], ["item:item"], ["item:" + projection]
    for i in range(PATH_CAP):
        p_fields += [f"s{i}:usize", f"r{i}:types::Type", f"f{i}:types::Field"]
        p_values += [f"s{i}:path(p,item,{i})", f"r{i}:receiver(p,item,{i})", f"f{i}:field(p,item,{i})"]
        p_zeros += [f"s{i}:0", f"r{i}:" + ty, f"f{i}:" + field]
    zeros["projections"] = "ObservedProjection{" + ",".join(p_zeros) + "}"
    helpers = ["fn path(p:&typed::ResolvedTypes,item:typed::Projection,i:usize)->usize{if i>=item.path.count{return 0;}return typed::resolved_path_step(p,item.path.start+i);}",
               "fn receiver(p:&typed::ResolvedTypes,item:typed::Projection,i:usize)->types::Type{if i>=item.path.count{return " + ty + ";}let mut id=typed::resolved_node(p,item.base).type_id;let mut j=0usize;while j<i{id=typed::resolved_field(p,path(p,item,j)).type_id;j=j+1;}return typed::resolved_type_info(p,id);}",
               "fn field(p:&typed::ResolvedTypes,item:typed::Projection,i:usize)->types::Field{if i>=item.path.count{return " + field + ";}return typed::resolved_field(p,path(p,item,i));}",
               "fn projection(p:&typed::ResolvedTypes,i:usize)->ObservedProjection{let item=typed::resolved_projection(p,i);return ObservedProjection{" + ",".join(p_values) + "};}"]
    fields = ["types:usize", "functions:usize", "statements:usize", "steps:usize", "length:usize"]
    values = ["types:typed::resolved_type_count(&p)", "functions:typed::resolved_function_count(&p)",
              "statements:typed::resolved_statement_count(&p)", "steps:typed::resolved_step_count(&p)",
              "length:typed::resolved_source_length(&p)"]
    limits = []
    for count, (prefix, record_type, accessor) in TABLES.items():
        counter = "typed::resolved_" + ("projection_count" if count == "projections" else count[:-1] + "_count")
        fields.append(count + ":usize")
        values.append(count + ":" + counter + "(&p)")
        limits.append(counter + f"(&p)>{CAPS[count]}")
        call = f"projection(p,i)" if count == "projections" else f"typed::{accessor}(p,i)"
        helpers.append(f"fn q_{prefix}(p:&typed::ResolvedTypes,i:usize)->{record_type}{{if i<{counter}(p){{return {call};}}return {zeros[count]};}}")
        for i in range(CAPS[count]):
            fields.append(f"{prefix}{i}:{record_type}")
            values.append(f"{prefix}{i}:q_{prefix}(&p,{i})")
    return ("import compiler::typed as typed;import compiler::types as types;import compiler::source as text;"
            "import compiler::parser as parser;import compiler::lexer as lex;import compiler::bind as bind;"
            "type ObservedProjection = {item:typed::Projection," + ",".join(p_fields) + "};"
            + "".join(helpers) + "type Data = {" + ",".join(fields) + "};"
            "type Output = {data:Option<Data>,error:Option<typed::Diagnostic>};"
            "fn failure(code:u8)->Output{return Output{data:None,error:Some(typed::Diagnostic{phase:255,code:code,position:text::Position{byte_offset:0,line:1,column:1}})};}"
            "fn main()->Output{let mut bytes=vec_new::<u8>();let status=io_read_input(&mut bytes);if status!=0{return failure(status);}"
            "match text::from_bytes(bytes){Err(_)=>{return failure(254);},Ok(source)=>{match typed::resolve_aggregate_types(source," + str(bits) + "){"
            "Err(e)=>{return Output{data:None,error:Some(e)};},Ok(p)=>{if " + "||".join(limits) + "{return failure(253);}"
            "let mut i=0usize;while i<typed::resolved_projection_count(&p){if typed::resolved_projection(&p,i).path.count>" + str(PATH_CAP) + "{return failure(253);}i=i+1;}"
            "return Output{data:Some(Data{" + ",".join(values) + "}),error:None};},}},};}")


def numeric(value, key=""):
    if isinstance(value, dict):
        for k, v in value.items():
            numeric(v, k)
    elif isinstance(value, bool):
        require(key in {"None", "copyable", "embedded"}, "boolean numeric type observation")
    else:
        require(type(value) is int and value >= 0, "invalid type observation number")


def validate(case, data):
    source = case["source"].encode("utf-8")
    expected = case["expected"]
    numeric(data)
    names = {"types", "functions", "statements", "steps", "length"}
    require(data["length"] == len(source) and data["steps"] == 0, "type-only owner has executable steps or wrong source")
    tables = {}
    for count, (prefix, _, _) in TABLES.items():
        names.add(count)
        n = data[count]
        require(n <= CAPS[count], "observation capacity exceeded")
        tables[count] = []
        for i in range(CAPS[count]):
            name = prefix + str(i)
            names.add(name)
            if i >= n:
                require(protocol.exact(data[name], ZERO[count]), "nonzero unused type row")
            else:
                require(set(data[name]) == set(ZERO[count]), "invalid type row fields")
                tables[count].append(data[name])
    require(set(data) == names, "wrong type query fields")
    require([{k: n[k] for k in ("kind", "type_id")} for n in tables["nodes"]] == expected["nodes"], "resolved node kinds/types differ")
    require([l["type_id"] for l in tables["locals"]] == expected["locals"], "lexical local types differ")
    require(data["types"] >= 7, "missing primitive identities")
    negative_children = set()
    for i, n in enumerate(tables["nodes"]):
        require(n["type_id"] < data["types"] and 0 <= n["start"] < n["end"] <= len(source), "invalid node type/span")
        require(set(n["arguments"]) == {"start", "count"}, "bad node argument range")
        if n["kind"] in {1, 13}:
            digits = source[n["start"]:n["end"]]
            require(digits.isdigit() and n["type_id"] in {1, 3, 4, 5}, "invalid integer or magnitude token")
            limit = {1: 2**31 - 1, 3: 255, 4: 2**32 - 1, 5: 2**64 - 1}[n["type_id"]]
            if n["kind"] == 13 and n["type_id"] == 1:
                limit += 1
            require(int(digits) <= limit, "invalid resolved integer range")
        elif n["kind"] == 12:
            require(n["left"] < i and tables["nodes"][n["left"]]["kind"] == 13
                    and tables["nodes"][n["left"]]["type_id"] == n["type_id"]
                    and source[n["start"]:n["end"]] == b"-", "negative constant materializes a positive operand")
            child = tables["nodes"][n["left"]]
            require(n["type_id"] == 1 or int(source[child["start"]:child["end"]]) == 0, "nonzero unsigned negative constant")
            require(n["left"] not in negative_children, "reused negative magnitude")
            negative_children.add(n["left"])
        elif n["kind"] == 10:
            require(n["left"] < i and n["type_id"] == (1 if n["operator"] == 1 else 2)
                    and n["operator"] in {1, 2} and tables["nodes"][n["left"]]["type_id"] == n["type_id"], "invalid unary typing")
        elif n["kind"] == 11:
            require(n["type_id"] == 0, "unit lost its logical type")
        elif n["kind"] == 8:
            require(n["index"] < data["constructors"], "invalid constructor identity")
            c = tables["constructors"][n["index"]]
            require(c["expression"] == i and c["type_id"] == n["type_id"] and c["initializers"] == n["arguments"], "detached constructor fields")
    require(negative_children == {i for i, n in enumerate(tables["nodes"]) if n["kind"] == 13}, "orphan negative magnitude")
    for local in tables["locals"]:
        require(local["statement"] < data["statements"] and local["function"] < data["functions"], "detached local")
    actual = []
    seen = set()
    for i, p in enumerate(tables["projections"]):
        item = p["item"]
        require(set(item) == set(PROJECTION) and set(item["path"]) == {"start", "count"}
                and 0 < item["path"]["count"] <= PATH_CAP, "invalid projection path")
        node, base = item["node"], item["base"]
        require(node not in seen and base < node < data["nodes"], "detached projection node")
        seen.add(node)
        require(tables["nodes"][node]["kind"] == 9 and tables["nodes"][node]["index"] == i
                and tables["nodes"][node]["left"] == base and tables["nodes"][node]["type_id"] == item["type_id"], "wrong projection node identity")
        current = tables["nodes"][base]["type_id"]
        steps = []
        for j in range(PATH_CAP):
            if j >= item["path"]["count"]:
                require(protocol.exact(p[f"s{j}"], 0) and protocol.exact(p[f"r{j}"], TYPE_ZERO["types"])
                        and protocol.exact(p[f"f{j}"], TYPE_ZERO["fields"]), "nonzero unused path step")
                continue
            receiver, field, step = p[f"r{j}"], p[f"f{j}"], p[f"s{j}"]
            require(set(receiver) == set(TYPE_ZERO["types"]) and set(field) == set(TYPE_ZERO["fields"])
                    and current >= 7 and receiver["kind"] in {1, 2}
                    and receiver["fields"]["start"] <= step < receiver["fields"]["start"] + receiver["fields"]["count"], "path crosses a foreign field owner")
            steps.append(step)
            current = field["type_id"]
        require(current == item["type_id"], "path endpoint differs from field type")
        actual.append({"node": node, "base": base, "type_id": current, "path": steps})
    require(sorted(actual, key=lambda p: p["node"]) == expected["projections"], "real subobject paths differ")
    require(seen == {i for i, n in enumerate(tables["nodes"]) if n["kind"] == 9}, "missing projection metadata")


def negative_controls(case, data):
    changes = [
        ("boolean-type-id", lambda v: v["n0"].__setitem__("type_id", True)),
        ("foreign-field-path", lambda v: v["p0"].__setitem__("s0", 999)),
        ("foreign-receiver-range", lambda v: v["p0"]["r0"]["fields"].__setitem__("start", 10)),
        ("wrong-constructor-type", lambda v: v["c0"].__setitem__("type_id", 0)),
        ("missing-projection-metadata", lambda v: v.__setitem__("projections", 0)),
        ("executable-steps-in-type-owner", lambda v: v.__setitem__("steps", 1)),
        ("nonzero-unused-node", lambda v: v["n31"].__setitem__("kind", 2)),
    ]
    for name, change in changes:
        bad = copy.deepcopy(data)
        change(bad)
        try:
            validate(case, bad)
        except (ValueError, KeyError, IndexError, TypeError):
            continue
        raise ValueError(name + " was accepted")
    return [name for name, _ in changes]


def scale_source(pairs):
    return "type P = {x:i32};fn main()->i32{" + "let p=P{x:1};let x=p.x;" * pairs + "return x;}"


def scale_driver(pairs):
    return """import compiler::typed as typed;import compiler::source as text;
type Data = {valid:bool,nodes:usize,locals:usize,projections:usize,constructors:usize,initializers:usize,steps:usize};
type Output = {data:Option<Data>,error:Option<typed::Diagnostic>};
fn failure(code:u8)->Output{return Output{data:None,error:Some(typed::Diagnostic{phase:255,code:code,position:text::Position{byte_offset:0,line:1,column:1}})};}
fn main()->Output{
 let mut bytes=vec_new::<u8>();let status=io_read_input(&mut bytes);if status!=0{return failure(status);}
 match text::from_bytes(bytes){Err(_)=>{return failure(254);},Ok(source)=>{
  match typed::resolve_aggregate_types(source,64){Err(e)=>{return Output{data:None,error:Some(e)};},Ok(p)=>{
   let count=__PAIRS__usize;
   let nodes=typed::resolved_node_count(&p);let locals=typed::resolved_local_count(&p);
   let projections=typed::resolved_projection_count(&p);let constructors=typed::resolved_constructor_count(&p);
   let initializers=typed::resolved_initializer_count(&p);let steps=typed::resolved_step_count(&p);
   let mut valid=nodes==count*4+1&&locals==count*2&&projections==count&&constructors==count&&initializers==count&&steps==0;
   if valid{
    let mut i=0usize;
    while i<count*4{
     let node=typed::resolved_node(&p,i);let part=i%4;
     if part==0{valid=valid&&node.kind==1&&node.type_id==1;}
     else if part==1{valid=valid&&node.kind==8&&node.type_id==7;}
     else if part==2{valid=valid&&node.kind==7&&node.type_id==7&&node.index==i/4*2;}
     else{
      valid=valid&&node.kind==9&&node.type_id==1&&node.left==i-1&&node.index<projections;
      if node.index<projections{valid=valid&&typed::resolved_projection(&p,node.index).node==i;}
     }
     i=i+1;
    }
    let last=typed::resolved_node(&p,count*4);valid=valid&&last.kind==7&&last.type_id==1&&last.index==locals-1;
    i=0;
    while i<locals{
     let local=typed::resolved_local(&p,i);let mut ty=7usize;if i%2==1{ty=1;}
     valid=valid&&local.type_id==ty&&local.statement==i&&local.function==0;i=i+1;
    }
    i=0;
    while i<projections{
     let projection=typed::resolved_projection(&p,i);
     valid=valid&&projection.node<count*4&&projection.node%4==3&&projection.base+1==projection.node&&projection.type_id==1&&projection.path.count==1;
     if projection.path.count==1{valid=valid&&typed::resolved_path_step(&p,projection.path.start)==0;}
     i=i+1;
    }
   }
   return Output{data:Some(Data{valid:valid,nodes:nodes,locals:locals,projections:projections,constructors:constructors,initializers:initializers,steps:steps}),error:None};
  },};
 },};
}
""".replace("__PAIRS__", str(pairs))


def scales(recorder, compiler, cc, root, standalone, cases, result):
    result["scales"] = []
    for case in cases:
        folder = root / case["id"]
        folder.mkdir()
        pairs = case["pairs"]
        source = folder / "input.cappu"
        source.write_text(scale_source(pairs), encoding="utf-8", newline="\n")
        (folder / "main.cappu").write_text(scale_driver(pairs), encoding="utf-8", newline="\n")
        manifest = folder / "cappu.toml"
        manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler=' + json.dumps(COMPILER_MANIFEST.as_posix()) + '\n', encoding="utf-8", newline="\n")
        binary = folder / ("query.exe" if os.name == "nt" else "query")
        recorder.run([compiler, "build", manifest, "-o", binary, "--cc", cc, *QUERY_BUILD], kind="native_build_failure")
        copied = standalone / (case["id"] + binary.suffix)
        shutil.copy2(binary, copied)
        record = {"id": case["id"], "status": "incomplete", "pairs": pairs, "fuel": case["fuel"],
                  "directory": folder.relative_to(recorder.directory).as_posix(), "source_sha256": digest(source),
                  "binary": copied.relative_to(recorder.directory).as_posix(), "binary_sha256": digest(copied),
                  "c_sha256": digest(binary.with_suffix(".c"))}
        result["scales"].append(record)
        expected = {"data": {"Some": {"valid": True, "nodes": pairs * 4 + 1, "locals": pairs * 2,
                    "projections": pairs, "constructors": pairs, "initializers": pairs, "steps": 0}}, "error": {"None": True}}
        for mode, command in (("vm", [compiler, "run", manifest]), ("native", [copied])):
            output = recorder.run([*command, "--input", source, "--fuel", str(case["fuel"])], cwd=standalone,
                                  env={**os.environ, "PATH": ""} if mode == "native" else None)
            (folder / (mode + ".json")).write_text(output, encoding="utf-8", newline="\n")
            require(protocol.exact(protocol.decode(output), protocol.returned(expected)), "fixed-fuel projection/local scale differs")
        record.update(status="passed", output_sha256=digest(folder / "native.json"))


def owner_boundary(recorder, compiler, cc, root, result):
    folder = root / "owner-boundary"
    folder.mkdir()
    source = folder / "main.cappu"
    source.write_text("import compiler::typed as typed;import compiler::c11 as c11;"
                      "fn reject(p:&typed::ResolvedTypes){let _=c11::emit(p);}fn main(){}", encoding="utf-8", newline="\n")
    manifest = folder / "cappu.toml"
    manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler=' + json.dumps(COMPILER_MANIFEST.as_posix()) + '\n', encoding="utf-8", newline="\n")
    binary = folder / ("must-not-exist.exe" if os.name == "nt" else "must-not-exist")
    for command in ([compiler, "check", manifest], [compiler, "build", manifest, "-o", binary, "--cc", cc, *QUERY_BUILD]):
        output = recorder.run(command, expected=1)
        require("E2001" in output and "ResolvedTypes" in output and "Program" in output,
                "type-only owner was not rejected by executable backend API")
        require(not binary.exists() and not binary.with_suffix(".c").exists(), "type-only owner produced executable output")
    result["owner_boundary"] = {"status": "passed", "source_sha256": digest(source)}


def accept(recorder, compiler, cc, result):
    data = fixtures()
    result.update(status="incomplete", scope="types-only", moves_verified=False, executable_ir_verified=False,
                  aggregate_codegen_verified=False, cases=[], queries=[])
    root = recorder.directory / "aggregate-typing"
    root.mkdir()
    standalone = root / "standalone"
    standalone.mkdir()
    queries = {}
    for bits in (64, 32):
        folder = root / str(bits)
        folder.mkdir()
        (folder / "main.cappu").write_text(driver(bits), encoding="utf-8", newline="\n")
        manifest = folder / "cappu.toml"
        manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler=' + json.dumps(COMPILER_MANIFEST.as_posix()) + '\n', encoding="utf-8", newline="\n")
        binary = folder / ("query.exe" if os.name == "nt" else "query")
        recorder.run([compiler, "build", manifest, "-o", binary, "--cc", cc, *QUERY_BUILD], kind="native_build_failure")
        copied = standalone / (str(bits) + binary.suffix)
        shutil.copy2(binary, copied)
        queries[bits] = manifest, copied
        result["queries"].append({"bits": bits, "binary": copied.relative_to(recorder.directory).as_posix(), "binary_sha256": digest(copied),
                                  "c": binary.with_suffix(".c").relative_to(recorder.directory).as_posix(), "c_sha256": digest(binary.with_suffix(".c"))})
    for case in data["cases"]:
        folder = root / case["id"]
        folder.mkdir()
        source = folder / "input.cappu"
        source.write_text(case["source"], encoding="utf-8", newline="\n")
        row = {"id": case["id"], "status": "incomplete", "directory": folder.relative_to(recorder.directory).as_posix(), "source_sha256": digest(source)}
        result["cases"].append(row)
        manifest, binary = queries[case["bits"]]
        observed = []
        for mode, command in (("vm", [compiler, "run", manifest]), ("native", [binary])):
            output = recorder.run([*command, "--input", source, "--fuel", "50000000"], cwd=standalone,
                                  env={**os.environ, "PATH": ""} if mode == "native" else None)
            (folder / (mode + ".json")).write_text(output, encoding="utf-8", newline="\n")
            decoded = protocol.decode(output)
            require(protocol.exact(decoded, protocol.returned(decoded.get("value"))), "wrong type query result")
            value = decoded["value"]
            if "error" in case["expected"]:
                e = case["expected"]["error"]
                require(protocol.exact(value, {"data": {"None": True}, "error": {"Some": {
                    "phase": e["phase"], "code": e["code"], "position": position(source.read_bytes(), e["byte_offset"])}}}), "wrong aggregate type diagnostic")
            else:
                require(set(value) == {"data", "error"} and protocol.exact(value["error"], {"None": True}) and set(value["data"]) == {"Some"}, "expected resolved types")
                validate(case, value["data"]["Some"])
                if case["id"] == "C481" and mode == "native":
                    result["negative_controls"] = negative_controls(case, value["data"]["Some"])
            observed.append(decoded)
        require(protocol.exact(*observed), "VM/native aggregate types differ")
        row.update(status="passed", output_sha256=digest(folder / "native.json"))
        decision = case["seed_decision"]
        seed = recorder.run([compiler, "check", source], expected={"accepted": 0, "invalid": 1, "unsupported": 2}[decision])
        require(("checked" in seed) if decision == "accepted" else
                (("error[E0002]" in seed) if decision == "unsupported" else ("error[E" in seed)), "unexpected independent seed control")
        row["seed_decision"] = decision
    scales(recorder, compiler, cc, root, standalone, data["scales"], result)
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
        ctx.report["aggregate_typing_manifest_sha256"] = digest(FIXTURES)
        ctx.report["aggregate_typing"] = {}
        accept(ctx.recorder, compiler, ctx.cc, ctx.report["aggregate_typing"])

    previous = os.environ.get("CC")
    try:
        if args.cc is not None:
            os.environ["CC"] = args.cc
        directory = (args.output or ROOT / "build/aggregate-typing" / uuid.uuid4().hex).resolve()
        report = verify.run_gates(directory, args.timeout, gates=(verify.Gate("aggregate-typing", run, tools=("cc",)),), complete_acceptance=False)
    except (OSError, ValueError) as error:
        print(f"verification[incomplete]: {error}", file=sys.stderr)
        return 2
    finally:
        if previous is None:
            os.environ.pop("CC", None)
        else:
            os.environ["CC"] = previous
    print(f"Aggregate types {report['status']} (scoped): {directory / 'report.json'}", flush=True)
    return {"passed": 0, "failed": 1, "incomplete": 2}[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
