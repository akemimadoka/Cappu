"""Compare Cappu name/signature binding with fixed external source expectations."""

from compiler.verify_lexer import LexerFailure, accept_component, position


TYPES = {0: "void", 1: "i32", 2: "bool", 3: "u8", 4: "u32", 5: "usize", 7: "&[u8]", 8: "&u8"}
# Builtin slice operations (D058) keep their operation number as the index.
KINDS = {1: "parameter", 2: "function", 3: "boolean", 4: "local", 5: "builtin"}


def driver(case, source):
    expected = case["expected"]
    functions = len(expected.get("functions", []))
    parameters = sum(len(f["params"]) for f in expected.get("functions", []))
    bindings = len(expected.get("bindings", []))
    targets = len(expected.get("targets", []))
    fields = ["functions:usize", "parameters:usize", "bindings:usize", "targets:usize", "source_length:usize"]
    values = ["functions:bind::function_count(&program)", "parameters:bind::parameter_count(&program)",
              "bindings:bind::binding_count(&program)", "targets:bind::target_count(&program)",
              "source_length:bind::source_length(&program)"]
    checks = []
    for name, count, ty, accessor in [
        ("f", functions, "bind::Signature", "function"),
        ("p", parameters, "bind::Parameter", "parameter"),
        ("b", bindings, "Observation", "inspect"),
        ("o", functions, "usize", "dependency"),
        ("t", targets, "TargetObservation", "target"),
    ]:
        for i in range(count):
            fields.append(f"{name}{i}:{ty}")
            call = {"b": "inspect", "t": "inspect_target"}.get(name, f"bind::{accessor}")
            values.append(f"{name}{i}:{call}(&program,{i})")
    for kind, count in [("function", functions), ("parameter", parameters), ("binding", bindings),
                        ("target", targets)]:
        checks.append(f"bind::{kind}_count(&program)<{count}")
    load = "\n".join(f"if !append(&mut bytes,{byte}) {{return failure(1,255,zero);}}" for byte in source)
    return f"""import compiler::source as text;
import compiler::bind as bind;
import compiler::parser as parser;
type Observation = {{ binding:bind::Binding, expression:parser::Expression, position:text::Position, declared_at:usize }};
type TargetObservation = {{ target:bind::Target, at:usize, declared_at:usize }};
type Data = {{ {','.join(fields)} }};
type Failure = {{ phase:u8, code:u8, position:text::Position }};
type Output = {{ data:Option<Data>, failure:Option<Failure> }};
fn failure(phase:u8,code:u8,position:text::Position)->Output {{
    return Output{{data:None,failure:Some(Failure{{phase:phase,code:code,position:position}})}};
}}
fn append(bytes:&mut Vec<u8>,byte:u8)->bool {{
    match vec_try_push(bytes,byte){{None=>{{return true;}},Some(_)=>{{return false;}},}};
}}
fn inspect(program:&bind::Program,at:usize)->Observation {{
    let item=bind::binding(program,at);
    let mut declared_at=0usize;
    if item.kind==4 {{ declared_at=bind::statement(program,item.index).byte_offset; }}
    return Observation{{binding:item,expression:bind::expression_at(program,item.expression),position:bind::position(program,item.token.start),declared_at:declared_at}};
}}
fn inspect_target(program:&bind::Program,at:usize)->TargetObservation {{
    let item=bind::target(program,at);
    let mut declared_at=0usize;
    if item.kind==4 {{ declared_at=bind::statement(program,item.index).byte_offset; }}
    return TargetObservation{{target:item,at:bind::statement(program,item.statement).byte_offset,declared_at:declared_at}};
}}
fn main()->Output {{
    let zero=text::Position{{byte_offset:0,line:1,column:1}};
    let mut bytes=vec_new::<u8>();
    {load}
    match text::from_bytes(bytes) {{
        Err(at)=>{{return failure(1,254,at);}},
        Ok(source)=>{{match bind::bind(source) {{
            Err(error)=>{{return failure(2,error.code,error.position);}},
            Ok(program)=>{{
                if {' || '.join(checks)} {{return failure(3,253,zero);}}
                return Output{{data:Some(Data{{{','.join(values)}}}),failure:None}};
            }},
        }};}},
    }};
}}
"""


def check_output(case, source, output):
    try:
        if output["status"] != "returned":
            raise ValueError("binding driver did not return")
        result = output["value"]
        expected = case["expected"]
        if "diagnostic" in expected:
            failure = result["failure"]["Some"]
            if result["data"] != {"None": True} or failure != {
                "phase": 2, "code": expected["diagnostic"],
                "position": position(source, expected["byte_offset"]),
            }:
                raise ValueError(f"wrong binding diagnostic: {result}")
            return
        if result["failure"] != {"None": True}:
            raise ValueError(f"unexpected failure: {result}")
        data = result["data"]["Some"]
        counts = (len(expected["functions"]), sum(len(f["params"]) for f in expected["functions"]),
                  len(expected["bindings"]))
        if (data["functions"], data["parameters"], data["bindings"]) != counts:
            raise ValueError("binding table sizes differ from the fixed expectation")
        if data["source_length"] != len(source):
            raise ValueError("source length differs")
        def spelling(token):
            if token["kind"] != 1 or not 0 <= token["start"] < token["end"] <= len(source):
                raise ValueError("invalid name token")
            return source[token["start"]:token["end"]].decode("ascii")
        functions = []
        used_parameters = set()
        for i in range(data["functions"]):
            f = data[f"f{i}"]
            start, count = f["parameters"]["start"], f["parameters"]["count"]
            if not 0 <= start <= start + count <= data["parameters"]:
                raise ValueError("invalid parameter range")
            selected = set(range(start, start + count))
            if used_parameters & selected:
                raise ValueError("parameter records belong to more than one function")
            used_parameters.update(selected)
            params = [data[f"p{j}"] for j in range(start, start + count)]
            functions.append({"name": spelling(f["name"]),
                              "params": [{"name": spelling(p["name"]), "type": TYPES[p["type_id"]]} for p in params],
                              "result": TYPES[f["result_type"]]})
        if len(used_parameters) != data["parameters"]:
            raise ValueError("unreferenced parameter records")
        bindings = []
        seen = set()
        for i in range(data["bindings"]):
            observed = data[f"b{i}"]
            b, expr = observed["binding"], observed["expression"]
            if b["expression"] in seen or expr["kind"] != 2 or expr["token"] != {"Some": b["token"]}:
                raise ValueError("binding does not identify a unique original name expression")
            seen.add(b["expression"])
            if observed["position"] != position(source, b["token"]["start"]):
                raise ValueError("wrong name coordinates")
            index = observed["declared_at"] if b["kind"] == 4 else b["index"]
            bindings.append({"name": spelling(b["token"]), "function": b["function"],
                             "kind": KINDS[b["kind"]], "index": index, "byte_offset": b["token"]["start"]})
        actual = {"functions": functions, "bindings": bindings,
                  "order": [data[f"o{i}"] for i in range(data["functions"])]}
        if data["targets"] != len(expected.get("targets", [])):
            raise ValueError("assignment target count differs from the fixed expectation")
        if data["targets"]:
            actual["targets"] = []
            for i in range(data["targets"]):
                observed = data[f"t{i}"]
                kind = observed["target"]["kind"]
                actual["targets"].append({
                    "byte_offset": observed["at"], "kind": KINDS[kind],
                    "index": observed["declared_at"] if kind == 4 else observed["target"]["index"]})
        if actual != expected:
            raise ValueError(f"expected {expected!r}, observed {actual!r}")
    except (KeyError, ValueError, TypeError) as error:
        raise LexerFailure("outcome_mismatch", f"{case['id']}: {error}") from error


def accept(recorder, binary, cc):
    from compiler.verify_shared_queries import accept_queries
    return accept_queries(recorder, binary, cc, "binding", check_output)
