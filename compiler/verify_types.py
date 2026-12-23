"""Observe Cappu's declaration/type/layout pass without claiming body or codegen checks."""

import argparse
import copy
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
from compiler import verify_scalar_reference as protocol
from compiler.verify_lexer import COMPILER_MANIFEST, LexerFailure, digest, position, QUERY_BUILD

FIXTURES = ROOT / "compiler/fixtures/aggregate-layout/types.json"
REFERENCES = FIXTURES.with_name("cases.json")
CAPS = {"types": 24, "declarations": 16, "fields": 32, "projections": 48, "paths": 64}
ZERO_TOKEN = {"kind": 0, "start": 0, "end": 0}
ZERO_RANGE = {"start": 0, "count": 0}
ZERO = {
    "types": {"kind": 0, "declaration": 0, "fields": ZERO_RANGE, "projections": ZERO_RANGE,
              "size": 0, "alignment": 0, "copyable": False},
    "declarations": {"kind": 0, "name": ZERO_TOKEN, "fields": ZERO_RANGE, "copy": {"None": True}, "type_parameters": ZERO_RANGE},
    "fields": {"name": ZERO_TOKEN, "type_id": 0, "offset": {"None": True}, "embedded": False, "visibility": 0},
    "projections": {"name": ZERO_TOKEN, "path": ZERO_RANGE}, "paths": 0}
TABLES = {"types": ("t", "types::Type", "type_info", "type_count"),
          "declarations": ("d", "parser::Aggregate", "declaration", "declaration_count"),
          "fields": ("f", "types::Field", "field", "field_count"),
          "projections": ("p", "types::Projection", "projection", "projection_count"),
          "paths": ("s", "usize", "path_step", "path_count")}


def driver(bits):
    zeros = {"types": "types::Type{kind:0,declaration:0,fields:parser::Range{start:0,count:0},projections:parser::Range{start:0,count:0},size:0,alignment:0,copyable:false}",
             "declarations": "parser::Aggregate{kind:0,name:lex::Token{kind:0,start:0,end:0},fields:parser::Range{start:0,count:0},copy:None,type_parameters:parser::Range{start:0,count:0}}",
             "fields": "types::Field{name:lex::Token{kind:0,start:0,end:0},type_id:0,offset:None,embedded:false,visibility:0}",
             "projections": "types::Projection{name:lex::Token{kind:0,start:0,end:0},path:parser::Range{start:0,count:0}}", "paths": "0"}
    fields, values, helpers, limits = [], [], [], []
    for count, (prefix, ty, accessor, counter) in TABLES.items():
        fields.append(count + ":usize")
        values.append(count + ":types::" + counter + "(&p)")
        limits.append(f"types::{counter}(&p)>{CAPS[count]}")
        helpers.append(f"fn q_{prefix}(p:&types::Program,i:usize)->{ty}{{if i<types::{counter}(p){{return types::{accessor}(p,i);}}return {zeros[count]};}}")
        for i in range(CAPS[count]):
            fields.append(f"{prefix}{i}:{ty}")
            values.append(f"{prefix}{i}:q_{prefix}(&p,{i})")
        if count == "declarations":
            helpers.append("fn q_id(p:&types::Program,i:usize)->usize{if i<types::declaration_count(p){return types::declaration_type(p,i);}return 0;}")
            for i in range(CAPS[count]):
                fields.append(f"id{i}:usize")
                values.append(f"id{i}:q_id(&p,{i})")
    return ("import compiler::types as types;import compiler::parser as parser;import compiler::lexer as lex;import compiler::source as text;\n"
            + "\n".join(helpers) + "\ntype Data = {" + ",".join(fields) + "};type Output = {data:Option<Data>,error:Option<types::Diagnostic>};"
            + "fn failure(code:u8)->Output{return Output{data:None,error:Some(types::Diagnostic{phase:255,code:code,position:text::Position{byte_offset:0,line:1,column:1}})};}"
            + "fn main()->Output{let mut bytes=vec_new::<u8>();let status=io_read_input(&mut bytes);if status!=0{return failure(status);}match text::from_bytes(bytes){Err(_)=>{return failure(254);},Ok(source)=>{match types::analyze(source,"
            + str(bits) + "){Err(e)=>{return Output{data:None,error:Some(e)};},Ok(p)=>{if " + "||".join(limits)
            + "{return failure(253);}return Output{data:Some(Data{" + ",".join(values) + "}),error:None};},}},};}")


def require(test, message):
    if not test:
        raise ValueError(message)


def number(value):
    require(type(value) is int and value >= 0, "non-integer or negative ID/layout")
    return value


def validate(data, source, expected):
    names = set(CAPS)
    tables = {}
    for count, (prefix, _, _, _) in TABLES.items():
        n = number(data[count])
        require(n <= CAPS[count], "observation capacity exceeded")
        rows = []
        for i in range(CAPS[count]):
            key = prefix + str(i)
            names.add(key)
            if i < n:
                rows.append(data[key])
            else:
                require(protocol.exact(data[key], ZERO[count]), "nonzero unused row")
        tables[count] = rows
    for i in range(CAPS["declarations"]):
        key = "id" + str(i)
        names.add(key)
        number(data[key])
        if i >= data["declarations"]:
            require(data[key] == 0, "nonzero unused declaration identity")
    require(set(data) == names, "wrong observation fields")

    def token(value):
        require(set(value) == set(ZERO_TOKEN), "wrong token fields")
        kind, start, end = (number(value[k]) for k in ("kind", "start", "end"))
        require(kind == 1 and 0 <= start < end <= len(source), "invalid declaration token")
        return source[start:end].decode("ascii")

    def span(value, table):
        require(set(value) == set(ZERO_RANGE), "wrong range fields")
        start, count = number(value["start"]), number(value["count"])
        require(start + count <= len(table), "range outside table")
        return table[start:start + count]

    ts, fs, ps = tables["types"], tables["fields"], tables["projections"]
    require(len(ts) >= 7, "primitive table missing")
    for i, ty in enumerate(ts):
        require(set(ty) == set(ZERO["types"]) and type(ty["copyable"]) is bool, "wrong Type row")
        for key in ("kind", "declaration", "size", "alignment"):
            number(ty[key])
        require(ty["alignment"] in {1, 4, 8} and ty["size"] % ty["alignment"] == 0, "invalid size/alignment")
        span(ty["fields"], fs)
        span(ty["projections"], ps)
        require(ty["kind"] in ({0} if i < 7 else {1, 2, 3}), "wrong primitive/aggregate kind")
        if i < 7:
            size, alignment = [(0, 1), (4, 4), (1, 1), (1, 1), (4, 4), (8, 8), (0, 1)][i]
            require(ty["size"] == size and ty["alignment"] == alignment and ty["copyable"] is True
                    and ty["declaration"] == data["declarations"] and ty["fields"] == ZERO_RANGE
                    and ty["projections"] == ZERO_RANGE, "wrong primitive metadata")
    for f in fs:
        require(set(f) == set(ZERO["fields"]), "wrong Field row")
        token(f["name"])
        require(number(f["type_id"]) < len(ts) and f["type_id"] != 6, "invalid field type")
        require(type(f["embedded"]) is bool and number(f["visibility"]) in {1, 2}, "invalid field flags")
        require(protocol.exact(f["offset"], {"None": True}) or set(f["offset"]) == {"Some"}, "invalid offset option")
        if "Some" in f["offset"]:
            number(f["offset"]["Some"])
    ids = {"void": 0, "i32": 1, "bool": 2, "u8": 3, "u32": 4, "usize": 5}
    require(data["declarations"] == len(expected["types"]), "wrong declaration count")
    for i, decl in enumerate(tables["declarations"]):
        require(set(decl) == set(ZERO["declarations"]), "wrong declaration row")
        require(protocol.exact(decl["type_parameters"], ZERO_RANGE), "unexpected aggregate type parameters")
        number(decl["kind"])
        name = token(decl["name"])
        require(name == expected["types"][i]["name"] and name not in ids, "wrong declaration name/order")
        require(7 <= data[f"id{i}"] < len(ts), "invalid canonical type identity")
        ids[name] = data[f"id{i}"]
    require(set(ids.values()) - set(range(6)) == set(range(7, len(ts))), "unused canonical type")
    covered_fields, covered_projections, covered_paths = set(), set(), set()

    def cover(value, table, covered):
        span(value, table)
        indexes = set(range(value["start"], value["start"] + value["count"]))
        require(not indexes & covered, "reused arena range")
        covered.update(indexes)

    for decl in tables["declarations"]:
        cover(decl["fields"], fs, covered_fields)
    # Check every declaration, including fixtures with no relation hints.
    identities = [data[f"id{i}"] for i in range(data["declarations"])]
    shapes, structural_ids = {}, {}
    for i, decl in enumerate(tables["declarations"]):
        identity = identities[i]
        if decl["kind"] == 2:
            require(identities.count(identity) == 1, "nominal identity is shared by declarations")
        else:
            shape = (decl["kind"], tuple((token(f["name"]), f["type_id"], f["embedded"])
                          for f in span(decl["fields"], fs)))
            require(shape not in shapes or shapes[shape] == identity, "same shape has distinct canonical identities")
            require(identity not in structural_ids or structural_ids[identity] == shape, "different shapes share a canonical identity")
            shapes[shape] = identity
            structural_ids[identity] = shape
    for index, ty in enumerate(ts[7:], 7):
        require(ty["declaration"] < data["declarations"] and data[f"id{ty['declaration']}"] == index
                and ty["fields"] == tables["declarations"][ty["declaration"]]["fields"], "wrong canonical owner")
        cover(ty["projections"], ps, covered_projections)
    for projection in ps:
        cover(projection["path"], tables["paths"], covered_paths)
    require(covered_fields == set(range(len(fs))) and covered_projections == set(range(len(ps)))
            and covered_paths == set(range(len(tables["paths"]))), "unused arena rows")

    def projected(schema, prefix=()):
        result = {}
        for f in schema["fields"]:
            result[f["name"]] = prefix + (f["name"],)
        for f in schema["fields"]:
            if f["embedded"]:
                child = next(t for t in expected["types"] if t["name"] == f["type"])
                for name, path in projected(child, prefix + (f["name"],)).items():
                    require(name not in result, "ambiguous expected projection")
                    result[name] = path
        return result

    for i, schema in enumerate(expected["types"]):
        decl = tables["declarations"][i]
        require(decl["kind"] == {"struct": 1, "class": 2, "union": 3}[schema["kind"]], "wrong declaration kind")
        # The class Copy declaration keeps its own `copy` token (§2.3).
        if schema.get("copy"):
            require(set(decl["copy"]) == {"Some"} and token(decl["copy"]["Some"]) == "copy", "missing Copy declaration")
        else:
            require(protocol.exact(decl["copy"], {"None": True}), "unexpected Copy declaration")
        ty = ts[ids[schema["name"]]]
        require(ty["kind"] == decl["kind"] and ty["size"] == schema["size"] and ty["alignment"] == schema["alignment"]
                and ty["copyable"] is schema["copyable"], "type/layout metadata differs")
        actual = span(decl["fields"], fs)
        require(len(actual) == len(schema["fields"]), "field count differs")
        for f, e in zip(actual, schema["fields"]):
            offset = {"None": True} if e["offset"] is None else {"Some": e["offset"]}
            require(token(f["name"]) == e["name"] and f["type_id"] == ids[e["type"]]
                    and protocol.exact(f["offset"], offset) and f["embedded"] is e["embedded"]
                    and f["visibility"] == e.get("visibility", 2 if schema["kind"] == "class" else 1), "field layout/type differs")
        wanted = projected(schema)
        actual = {}
        for projection in span(ty["projections"], ps):
            require(set(projection) == set(ZERO["projections"]), "wrong projection fields")
            name = token(projection["name"])
            require(name not in actual, "duplicate projection")
            current = ty
            path = []
            for step in span(projection["path"], tables["paths"]):
                number(step)
                first, count = current["fields"]["start"], current["fields"]["count"]
                require(first <= step < first + count, "path crosses a foreign type")
                field = fs[step]
                path.append(token(field["name"]))
                current = ts[field["type_id"]]
            actual[name] = tuple(path)
        require(actual == wanted, "promoted projection paths differ")
    for relation in expected["relations"]:
        require((ids[relation["left"]] == ids[relation["right"]]) is relation["same"], "canonical identity differs")


def fixtures():
    data = protocol.decode(FIXTURES.read_text(encoding="utf-8"))
    require(type(data["schema"]) is int and data["schema"] == 1 and data["component"] == "aggregate-types", "wrong type manifest")
    require([c["id"] for c in data["cases"]] == [f"C{i}" for i in (*range(399, 424), 437, *range(515, 522), *range(1240, 1252))], "wrong type fixtures")
    original = protocol.decode(REFERENCES.read_text(encoding="utf-8"))["cases"]
    require(set(data["references"]) == {"C322", "C335", "C336", "C337", "C340", "C342"}, "wrong layout reference set")
    for case in original:
        if case["id"] in data["references"]:
            # The declaration query also describes dependencies (e.g. Empty),
            # and preserves declaration order rather than ABI probe order.
            shared = {t["name"]: {"type": t["name"], "size": t["size"], "align": t["alignment"],
                       "fields": [{"name": f["name"], "offset": f["offset"]} for f in t["fields"]]}
                      for t in data["references"][case["id"]]}
            for layout in case["layouts"]:
                require(protocol.exact(shared.get(layout["type"]), layout), "layout references drifted from frozen metadata")
    cases = [{**c, "expected": {"types": data["references"][c["id"]], "relations": []}} for c in original if c["id"] in data["references"]]
    require(len(cases) == 6, "missing original layout references")
    return cases + data["cases"]


def negative_controls(data, source, expected):
    controls = []
    bad = copy.deepcopy(data)
    bad["f0"]["type_id"] = True
    controls.append(("boolean-field-type", bad))
    bad = copy.deepcopy(data)
    at = next(i for i in range(data["fields"]) if "Some" in data[f"f{i}"]["offset"])
    bad[f"f{at}"]["offset"]["Some"] += 1
    controls.append(("wrong-physical-offset", bad))
    bad = copy.deepcopy(data)
    bad[f"s{bad['paths']}"] = 0
    bad["paths"] += 1
    controls.append(("unused-path-row", bad))
    bad = copy.deepcopy(data)
    outer = bad[f"t{bad['id0']}"]
    base = next(bad[f"f{i}"] for i in range(data["fields"]) if bad[f"f{i}"]["embedded"])
    child = bad[f"t{base['type_id']}"]
    projection = bad[f"p{outer['projections']['start']}"]
    bad[f"s{projection['path']['start']}"] = child["fields"]["start"]
    controls.append(("path-crosses-foreign-type", bad))
    for name, changed in controls:
        try:
            validate(changed, source, expected)
        except (ValueError, KeyError, IndexError, TypeError):
            continue
        raise LexerFailure("negative_control_failure", name + " was accepted")
    return [name for name, _ in controls]


def layout_probe(expected):
    """Independent C ABI probe from hand-written schemas, not the F0 backend."""
    primitives = {"i32": "int32_t", "bool": "bool", "u8": "uint8_t", "u32": "uint32_t", "usize": "size_t"}
    schemas = {ty["name"]: ty for ty in expected["types"]}
    lines = ["#include <stdint.h>", "#include <stdbool.h>", "#include <stddef.h>",
             '_Static_assert(sizeof(size_t)==8,"64-bit observation target required");']
    done = set()

    def emit(schema):
        name = schema["name"]
        if name in done:
            return
        done.add(name)
        if schema["size"] == 0:
            # Logical zero-storage types deliberately have no C object/member.
            return
        for field in schema["fields"]:
            if field["offset"] is not None and field["type"] not in primitives:
                emit(schemas[field["type"]])
        lines.append("typedef " + ("union" if schema["kind"] == "union" else "struct") + " {")
        for field in schema["fields"]:
            if field["offset"] is not None:
                c_type = primitives.get(field["type"], "layout_" + field["type"])
                lines.append(c_type + " f_" + field["name"] + ";")
        lines.append("} layout_" + name + ";")
        lines.append(f'_Static_assert(sizeof(layout_{name})=={schema["size"]},"size mismatch");')
        lines.append(f'_Static_assert(_Alignof(layout_{name})=={schema["alignment"]},"alignment mismatch");')
        for field in schema["fields"]:
            if field["offset"] is not None:
                lines.append(f'_Static_assert(offsetof(layout_{name},f_{field["name"]})=={field["offset"]},"offset mismatch");')

    for schema in expected["types"]:
        emit(schema)
    return "\n".join(lines) + "\nint main(void){return 0;}\n"


def accept(recorder, compiler, cc, result, *, cases=None, directory="types"):
    if struct.calcsize("P") != 8:
        from verify import Failure
        raise Failure("unsupported_target", "aggregate layout acceptance requires a 64-bit host", incomplete=True)
    result.update(status="incomplete", scope="declarations-and-layout-only", function_bodies_checked=False,
                  aggregate_codegen_verified=False, cases=[])
    root = recorder.directory / directory
    root.mkdir()
    isolated = root / "standalone"
    isolated.mkdir()
    queries = {}
    result["queries"] = []
    for bits in (64, 32):
        folder = root / str(bits)
        folder.mkdir()
        (folder / "main.cappu").write_text(driver(bits), encoding="utf-8", newline="\n")
        manifest = folder / "cappu.toml"
        manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler=' + json.dumps(COMPILER_MANIFEST.as_posix()) + '\n', encoding="utf-8")
        binary = folder / ("query.exe" if os.name == "nt" else "query")
        recorder.run([compiler, "build", manifest, "-o", binary, "--cc", cc, *QUERY_BUILD], kind="native_build_failure")
        copied = isolated / (str(bits) + binary.name)
        shutil.copy2(binary, copied)
        queries[bits] = manifest, copied
        result["queries"].append({"bits": bits, "binary": copied.relative_to(recorder.directory).as_posix(),
                                  "binary_sha256": digest(copied), "c": binary.with_suffix(".c").relative_to(recorder.directory).as_posix(),
                                  "c_sha256": digest(binary.with_suffix(".c"))})
    for case in fixtures() if cases is None else cases:
        folder = root / case["id"]
        folder.mkdir()
        source = folder / "input.cappu"
        source.write_bytes(case["source"].encode("utf-8"))
        record = {"id": case["id"], "status": "incomplete", "directory": folder.relative_to(recorder.directory).as_posix(), "source_sha256": digest(source)}
        error = case["expected"].get("error", {})
        record["scope_unsupported"] = error.get("phase") == 1 and error.get("code") == 8
        result["cases"].append(record)
        manifest, binary = queries[case["target_bits"]]
        observed = []
        for command in ([compiler, "run", manifest], [binary]):
            output = recorder.run([*command, "--input", source, "--fuel", "50000000"], cwd=isolated,
                                  env={**os.environ, "PATH": ""} if len(command) == 1 else None)
            output_file = folder / ("native.json" if len(command) == 1 else "vm.json")
            output_file.write_text(output, encoding="utf-8", newline="\n")
            decoded = protocol.decode(output)
            require(protocol.exact(decoded, protocol.returned(decoded.get("value"))), "wrong query protocol")
            value = decoded["value"]
            require(set(value) == {"data", "error"}, "wrong query fields")
            if "error" in case["expected"]:
                e = case["expected"]["error"]
                require(protocol.exact(value, {"data": {"None": True}, "error": {"Some": {
                    "phase": e["phase"], "code": e["code"], "position": position(source.read_bytes(), e["byte_offset"])}}}), "wrong declaration diagnostic")
            else:
                require(protocol.exact(value["error"], {"None": True}) and set(value["data"]) == {"Some"}, "expected resolved declarations")
                validate(value["data"]["Some"], source.read_bytes(), case["expected"])
                if case["id"] == "C340" and len(command) == 1:
                    result["negative_controls"] = negative_controls(value["data"]["Some"], source.read_bytes(), case["expected"])
            observed.append(decoded)
        require(protocol.exact(*observed), "VM/native type query differs")
        if case["id"] in {"C411", "C515"}:
            # The seed accepts nominal embedding. Do not manufacture parity by
            # turning an F0 implementation restriction into a language error.
            recorder.run([compiler, "check", source])
            record["seed_decision"] = "accepted"
        record["output_sha256"] = digest(folder / "native.json")
        if "error" not in case["expected"]:
            probe = folder / "abi.c"
            probe.write_text(layout_probe(case["expected"]), encoding="utf-8", newline="\n")
            binary = isolated / (case["id"] + (".exe" if os.name == "nt" else ""))
            recorder.run([cc, "-std=c11", "-Wall", "-Wextra", probe, "-o", binary], kind="layout_probe_build_failure")
            recorder.run([binary], cwd=isolated, env={**os.environ, "PATH": ""}, kind="layout_probe_execution_failure")
            record.update(abi_probe_sha256=digest(probe), abi_binary=binary.relative_to(recorder.directory).as_posix(),
                          abi_binary_sha256=digest(binary))
        record["status"] = "passed"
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
        ctx.report["types_manifest_sha256"] = digest(FIXTURES)
        ctx.report["reference_manifest_sha256"] = digest(REFERENCES)
        ctx.report["types"] = {}
        accept(ctx.recorder, compiler, ctx.cc, ctx.report["types"])

    previous = os.environ.get("CC")
    try:
        if args.cc is not None:
            os.environ["CC"] = args.cc
        directory = (args.output or ROOT / "build/types" / uuid.uuid4().hex).resolve()
        report = verify.run_gates(directory, args.timeout, gates=(verify.Gate("types", run, tools=("cc",)),), complete_acceptance=False)
    except (OSError, ValueError) as error:
        print(f"verification[incomplete]: {error}", file=sys.stderr)
        return 2
    finally:
        if previous is None:
            os.environ.pop("CC", None)
        else:
            os.environ["CC"] = previous
    print(f"Types {report['status']} (scoped): {directory / 'report.json'}", flush=True)
    return {"passed": 0, "failed": 1, "incomplete": 2}[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
