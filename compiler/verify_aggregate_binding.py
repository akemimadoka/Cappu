"""Observe aggregate name binding while retaining the pending semantic/IR boundary."""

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
from compiler import verify_binding as scalar
from compiler import verify_scalar_reference as protocol
from compiler.verify_lexer import COMPILER_MANIFEST, digest, fixtures as component_fixtures, position, QUERY_BUILD

FIXTURES = ROOT / "compiler/fixtures/aggregate-layout/binding.json"
TOKEN = {"kind": 0, "start": 0, "end": 0}
RANGE = {"start": 0, "count": 0}
EXPR = {"kind": 0, "token": {"None": True}, "left": 0, "right": 0, "arguments": RANGE, "origin": TOKEN}
PARAM = {"name": TOKEN, "type_id": 0}
SIGNATURE = {"name": TOKEN, "parameters": RANGE, "result_type": 0, "body": 0}
BINDING = {"expression": 0, "function": 0, "token": TOKEN, "kind": 0, "index": 0}
TARGET = {"statement": 0, "kind": 0, "index": 0}
TYPE = {"kind": 0, "declaration": 0, "fields": RANGE, "projections": RANGE, "size": 0, "alignment": 0, "copyable": False}
FIELD = {"name": TOKEN, "type_id": 0, "offset": {"None": True}, "embedded": False, "visibility": 0}
CT = {"expression": 0, "type_id": 0, "initializers": RANGE}
INIT = {"syntax": 0, "field": 0, "value": 0}
SYNTAX_INIT = {"name": TOKEN, "value": 0}
ZERO = {"f": SIGNATURE, "p": PARAM, "b": {"binding": BINDING, "expression": EXPR,
        "position": {"byte_offset": 0, "line": 0, "column": 0}, "declared_at": 0},
        "t": {"target": TARGET, "at": 0, "declared_at": 0}, "o": 0,
        "c": {"binding": CT, "expression": EXPR, "type": TYPE},
        "i": {"binding": INIT, "syntax": SYNTAX_INIT, "field": FIELD, "expression": EXPR}}
CAPS = {"f": 8, "p": 16, "b": 64, "t": 16, "o": 8, "c": 8, "i": 16}
COUNTS = {"f": "functions", "p": "parameters", "b": "bindings", "t": "targets", "o": "functions", "c": "constructors", "i": "initializers"}


# B38 (D058): byte strings and builtin slice calls stay outside aggregate binding.
EXTENSIONS = ["C1193", "C1194"]


def fixtures():
    data = protocol.decode(FIXTURES.read_text(encoding="utf-8"))
    if (data["component"] != "aggregate-binding" or type(data["schema"]) is not int or data["schema"] != 1
            or [c["id"] for c in data["cases"]] != [f"C{i}" for i in range(459, 481)] + EXTENSIONS):
        raise ValueError("invalid aggregate binding manifest")
    return data["cases"]


def driver(aggregates):
    token = "lex::Token{kind:0,start:0,end:0}"
    span = "parser::Range{start:0,count:0}"
    expr = "parser::Expression{kind:0,token:None,left:0,right:0,arguments:" + span + ",origin:" + token + "}"
    ty = "types::Type{kind:0,declaration:0,fields:" + span + ",projections:" + span + ",size:0,alignment:0,copyable:false}"
    field = "types::Field{name:" + token + ",type_id:0,offset:None,embedded:false,visibility:0}"
    ct = "bind::Constructor{expression:0,type_id:0,initializers:" + span + "}"
    init = "bind::Initializer{syntax:0,field:0,value:0}"
    zeros = {"f": "bind::Signature{name:" + token + ",parameters:" + span + ",result_type:0,body:0}",
             "p": "bind::Parameter{name:" + token + ",type_id:0}", "o": "0",
             "b": "Observation{binding:bind::Binding{expression:0,function:0,token:" + token + ",kind:0,index:0},expression:" + expr + ",position:text::Position{byte_offset:0,line:0,column:0},declared_at:0}",
             "t": "TargetObservation{target:bind::Target{statement:0,kind:0,index:0},at:0,declared_at:0}",
             "c": "ConstructorObservation{binding:" + ct + ",expression:" + expr + ",type:" + ty + "}",
             "i": "InitializerObservation{binding:" + init + ",syntax:parser::Initializer{name:" + token + ",value:0},field:" + field + ",expression:" + expr + "}"}
    rows = [("f", "bind::Signature", "function", "function_count", "bind::function(p,i)"),
            ("p", "bind::Parameter", "parameter", "parameter_count", "bind::parameter(p,i)"),
            ("o", "usize", "dependency", "function_count", "bind::dependency(p,i)"),
            ("b", "Observation", "binding", "binding_count", "inspect(p,i)"),
            ("t", "TargetObservation", "target", "target_count", "inspect_target(p,i)"),
            ("c", "ConstructorObservation", "constructor", "constructor_count", "inspect_constructor(p,i)"),
            ("i", "InitializerObservation", "initializer", "initializer_count", "inspect_initializer(p,i)")]
    fields, values, helpers, limits = ["source_length:usize"], ["source_length:bind::source_length(&program)"], [], []
    for prefix, record_type, _, count, call in rows:
        if prefix != "o":
            fields.append(COUNTS[prefix] + ":usize")
            values.append(COUNTS[prefix] + ":bind::" + count + "(&program)")
        limits.append(f"bind::{count}(&program)>{CAPS[prefix]}")
        helpers.append(f"fn q_{prefix}(p:&bind::Program,i:usize)->{record_type}{{if i<bind::{count}(p){{return {call};}}return {zeros[prefix]};}}")
        for i in range(CAPS[prefix]):
            fields.append(f"{prefix}{i}:{record_type}")
            values.append(f"{prefix}{i}:q_{prefix}(&program,{i})")
    entry = "bind_aggregates" if aggregates else "bind"
    return ("import compiler::bind as bind;import compiler::typed as typed;import compiler::types as types;"
            "import compiler::parser as parser;import compiler::lexer as lex;import compiler::source as text;"
            "type Observation = {binding:bind::Binding,expression:parser::Expression,position:text::Position,declared_at:usize};"
            "type TargetObservation = {target:bind::Target,at:usize,declared_at:usize};"
            "type ConstructorObservation = {binding:bind::Constructor,expression:parser::Expression,type:types::Type};"
            "type InitializerObservation = {binding:bind::Initializer,syntax:parser::Initializer,field:types::Field,expression:parser::Expression};"
            "fn inspect(p:&bind::Program,i:usize)->Observation{let item=bind::binding(p,i);let mut declared=0usize;if item.kind==4{declared=bind::statement(p,item.index).byte_offset;}return Observation{binding:item,expression:bind::expression_at(p,item.expression),position:bind::position(p,item.token.start),declared_at:declared};}"
            "fn inspect_target(p:&bind::Program,i:usize)->TargetObservation{let item=bind::target(p,i);return TargetObservation{target:item,at:bind::statement(p,item.statement).byte_offset,declared_at:bind::statement(p,item.index).byte_offset};}"
            "fn inspect_constructor(p:&bind::Program,i:usize)->ConstructorObservation{let item=bind::constructor(p,i);return ConstructorObservation{binding:item,expression:bind::expression_at(p,item.expression),type:bind::type_info(p,item.type_id)};}"
            "fn inspect_initializer(p:&bind::Program,i:usize)->InitializerObservation{let item=bind::initializer(p,i);return InitializerObservation{binding:item,syntax:bind::initializer_syntax(p,item.syntax),field:bind::field(p,item.field),expression:bind::expression_at(p,item.value)};}"
            + "".join(helpers) + "type Data = {" + ",".join(fields) + "};"
            "type Failure = {phase:u8,code:u8,position:text::Position};type Output = {data:Option<Data>,failure:Option<Failure>,blocked:bool};"
            "fn failure(phase:u8,code:u8,position:text::Position)->Output{return Output{data:None,failure:Some(Failure{phase:phase,code:code,position:position}),blocked:false};}"
            "fn main()->Output{let zero=text::Position{byte_offset:0,line:1,column:1};let mut bytes=vec_new::<u8>();let status=io_read_input(&mut bytes);if status!=0{return failure(1,status,zero);}"
            "match text::from_bytes(bytes){Err(at)=>{return failure(1,254,at);},Ok(source)=>{match bind::" + entry + "(source){Err(e)=>{return failure(2,e.code,e.position);},Ok(program)=>{if " + "||".join(limits) + "{return failure(3,253,zero);}"
            "let data=Data{" + ",".join(values) + "};let mut blocked=false;match typed::check(program,64){Ok(_)=>{},Err(e)=>{blocked=e.phase==1&&e.code==10&&e.position.byte_offset==0;},};return Output{data:Some(data),failure:None,blocked:blocked};},}},};}")


def require(value, message):
    if not value:
        raise ValueError(message)


def strict(value, key=""):
    if isinstance(value, dict):
        for k, v in value.items():
            strict(v, k)
    elif isinstance(value, bool):
        require(key in {"copyable", "embedded", "None"}, "boolean numeric observation")
    else:
        require(type(value) is int and value >= 0, "non-integer binding observation")


def validate(case, source, value):
    require(set(value) == {"data", "failure", "blocked"} and type(value["blocked"]) is bool, "wrong binding protocol")
    expected = case["expected"]
    if "diagnostic" in expected:
        require(protocol.exact(value, {"data": {"None": True}, "blocked": False,
                "failure": {"Some": {"phase": 2, "code": expected["diagnostic"], "position": position(source, expected["byte_offset"])}}}), "wrong binding diagnostic")
        return
    require(value["blocked"] is case.get("blocked", False), "aggregate binding bypassed pending type/IR boundary")
    data = value["data"]["Some"]
    strict(data)
    names = {"functions", "parameters", "bindings", "targets", "constructors", "initializers", "source_length"}
    for prefix, cap in CAPS.items():
        count = data[COUNTS[prefix]]
        require(count <= cap, "query capacity exceeded")
        for i in range(cap):
            name = prefix + str(i)
            names.add(name)
            if i >= count:
                require(protocol.exact(data[name], ZERO[prefix]), "nonzero unused binding row")
    require(set(data) == names, "wrong binding fields")
    old_types = scalar.TYPES
    try:
        scalar.TYPES = {**old_types, **{int(k): v for k, v in case.get("type_names", {}).items()}}
        scalar.check_output(case, source, protocol.returned(value))
    finally:
        scalar.TYPES = old_types

    def spelling(token):
        require(set(token) == set(TOKEN) and token["kind"] in {1, 2, 3}
                and 0 <= token["start"] < token["end"] <= len(source), "bad constructor token")
        return source[token["start"]:token["end"]].decode("ascii")

    wanted = case.get("constructors", [])
    require(data["constructors"] == len(wanted) and data["initializers"] == sum(len(c["fields"]) for c in wanted), "wrong constructor table counts")
    seen_expressions, used = set(), set()
    for i, wanted in enumerate(wanted):
        row = data[f"c{i}"]
        require(set(row) == set(ZERO["c"]), "bad constructor row")
        c, expr, ty = row["binding"], row["expression"], row["type"]
        require(set(c) == set(CT) and set(expr) == set(EXPR) and set(ty) == set(TYPE), "bad constructor schema")
        require(c["expression"] not in seen_expressions and c["type_id"] == wanted["type_id"]
                and expr["kind"] == 5 and expr["left"] == expr["right"] == 0 and ty["kind"] in {1, 2}, "wrong constructor identity")
        seen_expressions.add(c["expression"])
        first, count = c["initializers"]["start"], c["initializers"]["count"]
        require(count == len(wanted["fields"]) and first + count <= data["initializers"], "bad initializer range")
        for j, expected_field in enumerate(wanted["fields"]):
            at = first + j
            require(at not in used, "reused initializer row")
            used.add(at)
            row = data[f"i{at}"]
            require(set(row) == set(ZERO["i"]), "bad initializer row")
            init, syntax, field, expression = (row[k] for k in ("binding", "syntax", "field", "expression"))
            require(set(init) == set(INIT) and set(syntax) == set(SYNTAX_INIT) and set(field) == set(FIELD)
                    and set(expression) == set(EXPR), "bad initializer schema")
            require(init["syntax"] == expr["arguments"]["start"] + j and expr["arguments"]["count"] == count
                    and init["value"] == syntax["value"] and init["field"] == expected_field["field"]
                    and ty["fields"]["start"] <= init["field"] < ty["fields"]["start"] + ty["fields"]["count"], "initializer crosses canonical field owner")
            require(spelling(syntax["name"]) == spelling(field["name"]) == expected_field["name"]
                    and expression["kind"] == expected_field["kind"]
                    and spelling(expression["token"]["Some"]) == expected_field["value"], "initializer source/canonical mapping differs")
    require(used == set(range(data["initializers"])), "unowned initializer row")


def negative_controls(case, source, value):
    changes = [
        ("boolean-type-id", lambda v: v["data"]["Some"]["f0"].__setitem__("result_type", True)),
        ("wrong-constructor-type", lambda v: v["data"]["Some"]["c0"]["binding"].__setitem__("type_id", 0)),
        ("wrong-canonical-field", lambda v: v["data"]["Some"]["i0"]["binding"].__setitem__("field", 0)),
        ("wrong-initializer-range", lambda v: v["data"]["Some"]["c0"]["binding"]["initializers"].__setitem__("count", 1)),
        ("detached-initializer-expression", lambda v: v["data"]["Some"]["i0"]["binding"].__setitem__("value", 1)),
        ("unused-row-is-not-padding", lambda v: v["data"]["Some"]["i15"]["binding"].__setitem__("syntax", 1)),
        ("bypassed-semantic-boundary", lambda v: v.__setitem__("blocked", False)),
    ]
    for name, change in changes:
        bad = copy.deepcopy(value)
        change(bad)
        try:
            validate(case, source, bad)
        except (ValueError, KeyError, IndexError, TypeError):
            continue
        raise ValueError(name + " was accepted")
    return [name for name, _ in changes]


def accept(recorder, compiler, cc, result):
    result.update(status="incomplete", scope="binding-only", aggregate_type_and_move_checks=False, cases=[], queries=[])
    root = recorder.directory / "aggregate-binding"
    root.mkdir()
    standalone = root / "standalone"
    standalone.mkdir()
    queries = {}
    for aggregate in (False, True):
        mode = "aggregate" if aggregate else "scalar"
        folder = root / mode
        folder.mkdir()
        (folder / "main.cappu").write_text(driver(aggregate), encoding="utf-8", newline="\n")
        manifest = folder / "cappu.toml"
        manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler=' + json.dumps(COMPILER_MANIFEST.as_posix()) + '\n', encoding="utf-8", newline="\n")
        binary = folder / ("query.exe" if os.name == "nt" else "query")
        recorder.run([compiler, "build", manifest, "-o", binary, "--cc", cc, *QUERY_BUILD], kind="native_build_failure")
        copied = standalone / (mode + binary.suffix)
        shutil.copy2(binary, copied)
        queries[aggregate] = manifest, copied
        result["queries"].append({"mode": mode, "binary": copied.relative_to(recorder.directory).as_posix(), "binary_sha256": digest(copied),
                                  "c": binary.with_suffix(".c").relative_to(recorder.directory).as_posix(), "c_sha256": digest(binary.with_suffix(".c"))})
    for aggregate, cases in ((False, component_fixtures("binding")), (True, fixtures())):
        manifest, binary = queries[aggregate]
        for case in cases:
            folder = root / case["id"]
            folder.mkdir()
            source = folder / "input.cappu"
            source.write_text(case["source"], encoding="utf-8", newline="\n")
            row = {"id": case["id"], "status": "incomplete", "directory": folder.relative_to(recorder.directory).as_posix(), "source_sha256": digest(source)}
            result["cases"].append(row)
            if "heap_budget" in case:
                # The frozen allocation budget belongs to the original embedded
                # source driver. A file-input observation adds unrelated reads.
                (folder / "main.cappu").write_text(scalar.driver(case, source.read_bytes()), encoding="utf-8", newline="\n")
                special = folder / "cappu.toml"
                special.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler=' + json.dumps(COMPILER_MANIFEST.as_posix()) + '\n', encoding="utf-8", newline="\n")
                budget_binary = folder / ("query.exe" if os.name == "nt" else "query")
                recorder.run([compiler, "build", special, "-o", budget_binary, "--cc", cc, *QUERY_BUILD], kind="native_build_failure")
                copied = standalone / (case["id"] + budget_binary.suffix)
                shutil.copy2(budget_binary, copied)
                outcomes = []
                for mode, command in (("vm", [compiler, "run", special]), ("native", [copied])):
                    output = recorder.run([*command, "--heap-budget", str(case["heap_budget"])], cwd=standalone,
                                          env={**os.environ, "PATH": ""} if mode == "native" else None)
                    (folder / (mode + ".json")).write_text(output, encoding="utf-8", newline="\n")
                    decoded = protocol.decode(output)
                    scalar.check_output(case, source.read_bytes(), decoded)
                    require(protocol.exact(decoded, protocol.returned({"data": {"None": True}, "failure": {"Some": {
                        "phase": 2, "code": case["expected"]["diagnostic"],
                        "position": position(source.read_bytes(), case["expected"]["byte_offset"])}}})), "wrong allocation diagnostic protocol")
                    outcomes.append(decoded)
                require(protocol.exact(*outcomes), "allocation-boundary VM/native differs")
                row.update(status="passed", output_sha256=digest(folder / "native.json"),
                           heap_budget=case["heap_budget"], binary=copied.relative_to(recorder.directory).as_posix(),
                           binary_sha256=digest(copied), c_sha256=digest(budget_binary.with_suffix(".c")))
                continue
            observed = []
            for mode, command in (("vm", [compiler, "run", manifest]), ("native", [binary])):
                output = recorder.run([*command, "--input", source, "--fuel", "50000000"], cwd=standalone,
                                      env={**os.environ, "PATH": ""} if mode == "native" else None)
                (folder / (mode + ".json")).write_text(output, encoding="utf-8", newline="\n")
                decoded = protocol.decode(output)
                require(protocol.exact(decoded, protocol.returned(decoded.get("value"))), "wrong binding query result")
                validate(case, source.read_bytes(), decoded["value"])
                if case["id"] == "C459" and mode == "native":
                    result["negative_controls"] = negative_controls(case, source.read_bytes(), decoded["value"])
                observed.append(decoded)
            require(protocol.exact(*observed), "VM/native aggregate binding differs")
            row.update(status="passed", output_sha256=digest(folder / "native.json"))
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
        ctx.report["aggregate_binding_manifest_sha256"] = digest(FIXTURES)
        ctx.report["aggregate_binding"] = {}
        accept(ctx.recorder, compiler, ctx.cc, ctx.report["aggregate_binding"])

    previous = os.environ.get("CC")
    try:
        if args.cc is not None:
            os.environ["CC"] = args.cc
        directory = (args.output or ROOT / "build/aggregate-binding" / uuid.uuid4().hex).resolve()
        report = verify.run_gates(directory, args.timeout, gates=(verify.Gate("aggregate-binding", run, tools=("cc",)),), complete_acceptance=False)
    except (OSError, ValueError) as error:
        print(f"verification[incomplete]: {error}", file=sys.stderr)
        return 2
    finally:
        if previous is None:
            os.environ.pop("CC", None)
        else:
            os.environ["CC"] = previous
    print(f"Aggregate binding {report['status']} (scoped): {directory / 'report.json'}", flush=True)
    return {"passed": 0, "failed": 1, "incomplete": 2}[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
