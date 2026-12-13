"""Check A4a's actual serialized AST against independent trees, not execution results."""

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
from compiler import verify_c11
from compiler.verify_lexer import COMPILER_MANIFEST, LexerFailure, digest, position, QUERY_BUILD

FIXTURES = ROOT / "compiler/fixtures/aggregate-layout/parser.json"


def require(test, message):
    if not test:
        raise ValueError(message)


def row(value, width):
    require(type(value) is list and len(value) == width, "wrong AST row width")
    return value


def read_tree(value, source, *, expression_roots=None, match_syntax=None):
    def numbers(item):
        if type(item) is list:
            for child in item:
                numbers(child)
        else:
            require(item is None or type(item) is int, "non-integer AST field")
            require(item is None or item >= 0, "negative AST field")

    numbers(value)
    version, old, declarations, fields, initializers = row(value, 5)
    require(version == 2, "unsupported aggregate AST version")
    functions, parameters, blocks, statements, expressions, links = row(old, 6)
    for table in [functions, parameters, blocks, statements, expressions, links, declarations, fields, initializers]:
        require(type(table) is list, "AST arena is not a list")
    tables = {name: dict(enumerate(table)) for name, table in [
        ("functions", functions), ("parameters", parameters), ("blocks", blocks),
        ("statements", statements), ("links", links), ("fields", fields), ("initializers", initializers)]}
    exprs = {}
    for raw in expressions:
        index, *entry = row(raw, 7)
        require(type(index) is int and 0 <= index < len(expressions) and index not in exprs,
                "duplicate or out-of-range expression")
        exprs[index] = entry
    tables["expressions"] = exprs

    def take(arena, index):
        require(type(index) is int and index in tables[arena], "missing or reused " + arena + " row")
        return tables[arena].pop(index)

    def span(arena, raw):
        start, count = row(raw, 2)
        require(type(start) is int and type(count) is int and 0 <= start <= start + count <= len(tables_raw[arena]),
                "AST range outside arena")
        return [take(arena, i) for i in range(start, start + count)]

    tables_raw = {"parameters": parameters, "links": links, "fields": fields, "initializers": initializers}
    if match_syntax is not None:
        matches, arms, arm_links, block_results = match_syntax
        for name, arena in [('matches', matches), ('arms', arms), ('arm_links', arm_links), ('block_results', block_results)]:
            require(type(arena) is list, 'match arena is not a list')
            numbers(arena)
            tables[name] = dict(enumerate(arena))
            tables_raw[name] = arena

    def spelling(raw, kind=1):
        actual, start, end = row(raw, 3)
        require(actual == kind and type(start) is int and type(end) is int and 0 <= start < end <= len(source),
                "invalid token kind or span")
        return source[start:end].decode("ascii")

    def expression(index):
        kind, integer, token, left, right, arguments = take("expressions", index)
        if kind == 1:
            text = spelling(token, 2)
            require(text.isdecimal() and integer == int(text), "wrong integer lexeme/value")
            require(left == right == 0 and arguments == [0, 0], "unused integer fields")
            return {"integer": integer}
        require(integer == 0, "non-integer node has integer payload")
        if kind == 2:
            require(left == right == 0 and arguments == [0, 0], "unused name fields")
            return {"name": spelling(token)}
        if kind == 3:
            require(arguments == [0, 0], "unused binary fields")
            return {"binary": spelling(token, 3), "left": expression(left), "right": expression(right)}
        if kind == 4:
            require(spelling(token, 3) == "(" and right == 0, "invalid call token/fields")
            callee = expression(left)
            return {"call": callee.get("name", callee), "args": [expression(i) for i in span("links", arguments)]}
        if kind == 5:
            require(left == right == 0, "unused record fields")
            items = []
            for raw in span("initializers", arguments):
                name, node = row(raw, 2)
                items.append({"name": spelling(name), "value": expression(node)})
            return {"record": spelling(token), "fields": items}
        if kind == 9 and match_syntax is not None:
            owner, keyword, borrow, mutable, value, arm_range = row(take('matches', right), 6)
            require(owner == index and value == left and keyword == token and arguments == [0,0] and spelling(keyword) == 'match', 'match detached from original expression/operand')
            mode = 'value'
            if borrow is not None:
                require(spelling(borrow, 3) == '&' and keyword[2] <= borrow[1], 'invalid match borrow token')
                mode = 'shared'
            if mutable is not None:
                require(mode == 'shared' and spelling(mutable) == 'mut' and borrow[2] <= mutable[1], 'invalid mutable match mode')
                mode = 'mut'
            result_arms = []
            last = keyword[2]
            for arm_id in span('arm_links', arm_range):
                pattern, qualifier, binding, arm_body, arrow = row(take('arms', arm_id), 5)
                case = spelling(pattern)
                require(last <= pattern[1] and pattern[2] <= arrow[1] and spelling(arrow, 3) == '=>', 'invalid match arm order/arrow')
                qualifier_name = spelling(qualifier) if qualifier is not None else None
                if qualifier is not None:
                    require(last <= qualifier[1] and qualifier[2] < pattern[1], 'invalid pattern qualifier order')
                binding_name = spelling(binding) if binding is not None else None
                if binding is not None:
                    require(pattern[2] < binding[1] < binding[2] < arrow[1], 'invalid payload binding order')
                require(case != '_' or (qualifier is None and binding is None), 'wildcard has qualifier/payload')
                arm_statements, arm_result = block(arm_body, with_result=True)
                result_arms.append(dict(case=case, qualifier=qualifier_name, binding=binding_name,
                    pattern_byte_offset=pattern[1], qualifier_byte_offset=None if qualifier is None else qualifier[1],
                    binding_byte_offset=None if binding is None else binding[1], arrow_byte_offset=arrow[1], body=arm_statements, result=arm_result))
                last = arrow[2]
            return dict(match=expression(value),mode=mode,keyword_byte_offset=keyword[1],arms=result_arms)
        if kind == 7 and right != 0:
            require(spelling(token, 3) == "&" and arguments == [0, 0]
                    and token[2] <= right and source[right:right + 3] == b"mut",
                    "invalid mutable borrow prefix")
            return {"unary": "&mut", "mutable_at": right, "value": expression(left)}
        require(right == 0 and arguments == [0, 0], "unused postfix/unary fields")
        if kind == 6:
            return {"field": spelling(token), "base": expression(left)}
        if kind == 7:
            operator = spelling(token, 3)
            require(operator in {"-", "!", "*", "&"}, "unknown prefix operator")
            return {"unary": operator, "value": expression(left)}
        if kind == 8:
            require(left == 0 and spelling(token, 3) == "(", "invalid unit")
            return {"unit": True}
        raise ValueError("unknown expression kind")

    def block(index, *, with_result=False):
        original_block=index
        body = []
        for index in span("links", take("blocks", index)):
            kind, item, name, annotation, yes, no = row(take("statements", index), 6)
            if kind in {1, 2}:
                require(name is annotation is yes is no is None, "unused simple statement fields")
                require(kind == 1 or item is not None, "expression statement has no expression")
                body.append({"return" if kind == 1 else "expression": expression(item) if item is not None else None})
            elif kind == 3:
                require(name is annotation is yes is no is None, "unused block fields")
                body.append({"block": block(item)})
            elif kind in {4, 5}:
                require(yes is no is None, "unused let fields")
                body.append({"let": spelling(name), "mut": kind == 5,
                             "type": spelling(annotation) if annotation is not None else None, "value": expression(item)})
            elif kind == 6:
                require(annotation is yes is no is None, "unused assignment fields")
                body.append({"assign": spelling(name), "value": expression(item)})
            elif kind == 7:
                require(name is annotation is None, "unused if fields")
                body.append({"if": expression(item), "then": block(yes), "else": block(no) if no is not None else None})
            elif kind == 8:
                require(name is annotation is no is None, "unused while fields")
                body.append({"while": expression(item), "body": block(yes)})
            elif kind == 9:
                require(name is annotation is no is None, "unused place-assignment fields")
                body.append({"store": expression(yes), "value": expression(item)})
            else:
                raise ValueError("unknown statement kind")
        tail = None
        if match_syntax is not None:
            candidates = [i for i, row in tables['block_results'].items() if row[0] == original_block]
            require(len(candidates) <= 1, 'duplicate block result')
            if candidates:
                require(with_result, 'result outside an arm block')
                owner, value = row(take('block_results', candidates[0]), 2)
                tail = expression(value)
        return (body, tail) if with_result else body

    result = {"aggregates": [], "functions": []}
    for raw in declarations:
        kind, name, members = row(raw, 3)
        require(kind in {1, 2, 3}, "unknown aggregate declaration")
        declaration = {"kind": {1: "struct", 2: "class", 3: "union"}[kind], "name": spelling(name), "fields": []}
        for raw in span("fields", members):
            field_name, ty, embedded, visibility = row(raw, 4)
            require(embedded in {0, 1} and visibility in {0, 1, 2}, "invalid field flags")
            declaration["fields"].append({"name": spelling(field_name), "type": spelling(ty),
                                           "embedded": bool(embedded), "visibility": visibility})
        result["aggregates"].append(declaration)
    for index in range(len(functions)):
        name, args, result_type, body = row(take("functions", index), 4)
        params = []
        for raw in span("parameters", args):
            param, ty = row(raw, 2)
            params.append({"name": spelling(param), "type": spelling(ty)})
        result["functions"].append({"name": spelling(name), "params": params,
                                     "result": spelling(result_type) if result_type is not None else None,
                                     "body": block(body)})
    if expression_roots is not None:
        result['extra_expressions'] = [expression(i) for i in expression_roots]
    require(not any(tables.values()), "unreferenced AST records")
    return result


def fixtures():
    data = protocol.decode(FIXTURES.read_text(encoding="utf-8"))
    if (type(data.get("schema")) is not int or data["schema"] != 1 or data.get("component") != "aggregate-parser"
            or [c["id"] for c in data["cases"]] != [f"C{i}" for i in (*range(357, 379), *range(424, 437), 4959, *range(5012, 5023))]):
        raise LexerFailure("manifest_error", "invalid aggregate parser fixtures")
    names = [c.get("name") for c in data["cases"]]
    if any(type(name) is not str or not name for name in names) or len(set(names)) != len(names):
        raise LexerFailure("manifest_error", "missing or duplicate aggregate parser name")
    return data["cases"]


def negative_controls(value, source):
    changed = copy.deepcopy(value)
    changed[0] = 1
    mutations = [("wrong-version", changed)]
    changed = copy.deepcopy(value)
    changed[3][0][2] = True
    mutations.append(("boolean-field-flag", changed))
    changed = copy.deepcopy(value)
    changed[4][1][1] = changed[4][0][1]
    mutations.append(("initializer-reuses-node", changed))
    changed = copy.deepcopy(value)
    changed[3].append(copy.deepcopy(changed[3][0]))
    mutations.append(("unreferenced-field", changed))
    for name, data in mutations:
        try:
            read_tree(data, source)
        except (ValueError, KeyError, IndexError, TypeError):
            continue
        raise LexerFailure("negative_control_failure", name + " accepted")
    return [name for name, _ in mutations]


def accept(recorder, compiler, cc, result):
    result.update(mode="actual-cappu-aggregate-parser", aggregate_semantics_verified=False, cases=[])
    root = recorder.directory / "aggregate-parser"
    root.mkdir()
    isolated = root / "standalone"
    isolated.mkdir()
    binary = root / ("parser.exe" if os.name == "nt" else "parser")
    recorder.run([compiler, "build", COMPILER_MANIFEST, "-o", binary, "--cc", cc, *QUERY_BUILD], kind="native_build_failure")
    copied = isolated / binary.name
    shutil.copy2(binary, copied)
    result.update(binary=copied.relative_to(recorder.directory).as_posix(), binary_sha256=digest(copied),
                  c_sha256=digest(binary.with_suffix(".c")))
    for case in fixtures():
        folder = root / case["id"]
        folder.mkdir()
        source = folder / "source input.cappu"
        source.write_bytes(case["source"].encode("utf-8"))
        record = {"id": case["id"], "status": "incomplete", "directory": folder.relative_to(recorder.directory).as_posix(),
                  "source_sha256": digest(source)}
        result["cases"].append(record)
        error = case["expected"].get("diagnostic")
        observed = []
        for mode in ("vm", "native"):
            target = folder / (mode + ".json")
            command = [compiler, "run", COMPILER_MANIFEST] if mode == "vm" else [copied]
            output = recorder.run([*command, "--input", source, "--output", target, "--fuel", "50000000"],
                                  expected=13 if error else 0, cwd=isolated,
                                  env={**os.environ, "PATH": ""} if mode == "native" else None)
            expected = {"stage": 3, "code": error["code"], "position": {"Some": position(source.read_bytes(), error["byte_offset"])}} if error else {
                "stage": 0, "code": 0, "position": {"None": True}}
            if not protocol.exact(protocol.decode(output), protocol.returned(expected)) or target.exists() == bool(error):
                raise LexerFailure("outcome_mismatch", case["id"] + ": wrong parser failure/result")
            if not error:
                raw = protocol.decode(target.read_text(encoding="utf-8"))
                actual = read_tree(raw, source.read_bytes())
                if not protocol.exact(actual, case["expected"]):
                    raise LexerFailure("outcome_mismatch", f"{case['id']}: expected {case['expected']!r}, observed {actual!r}")
                if case["id"] == "C357" and mode == "native":
                    result["negative_controls"] = negative_controls(raw, source.read_bytes())
                observed.append(target.read_bytes())
        if not error:
            if observed[0] != observed[1]:
                raise LexerFailure("outcome_mismatch", "VM/native AST bytes differ")
            record["output_sha256"] = digest(folder / "native.json")
        record["status"] = "passed"
    # New syntax must not pass through the still-scalar semantic pipeline.
    emitter = root / ("emitter.exe" if os.name == "nt" else "emitter")
    recorder.run([compiler, "build", verify_c11.DRIVER, "-o", emitter, "--cc", cc, *QUERY_BUILD], kind="native_build_failure")
    emitter_copy = isolated / emitter.name
    shutil.copy2(emitter, emitter_copy)
    for case_id in ("C357", "C360"):
        source = root / (case_id + "/source input.cappu")
        for mode in ("vm", "native"):
            target = root / (case_id + "-" + mode + "-unsupported.c")
            command = [compiler, "run", verify_c11.DRIVER] if mode == "vm" else [emitter_copy]
            output = recorder.run([*command, "--input", source, "--output", target, "--fuel", "50000000"],
                                  expected=13, cwd=isolated,
                                  env={**os.environ, "PATH": ""} if mode == "native" else None)
            verify_c11.check_driver(case_id + "-aggregate-semantics-pending", output, 3, 10, position(source.read_bytes(), 0))
            if target.exists():
                raise LexerFailure("artifact_mismatch", "unsupported aggregate produced C")
    result["semantic_guard"] = {"status": "passed", "binary": emitter_copy.relative_to(recorder.directory).as_posix(),
                                "cases": ["C357", "C360"],
                                "binary_sha256": digest(emitter_copy), "c_sha256": digest(emitter.with_suffix(".c"))}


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
            raise verify.Failure("tool_missing", "stage 0 executable is missing", incomplete=True)
        ctx.report["compiler_sha256"] = digest(compiler)
        ctx.report["aggregate_parser_manifest_sha256"] = digest(FIXTURES)
        ctx.report["aggregate_parser"] = {}
        accept(ctx.recorder, compiler, ctx.cc, ctx.report["aggregate_parser"])

    previous = os.environ.get("CC")
    try:
        if args.cc is not None:
            os.environ["CC"] = args.cc
        directory = (args.output or ROOT / "build/aggregate-parser" / uuid.uuid4().hex).resolve()
        report = verify.run_gates(directory, args.timeout,
                                 gates=(verify.Gate("aggregate-parser", run, tools=("cc",)),), complete_acceptance=False)
    except (OSError, ValueError) as error:
        print(f"verification[incomplete]: {error}", file=sys.stderr)
        return 2
    finally:
        if previous is None:
            os.environ.pop("CC", None)
        else:
            os.environ["CC"] = previous
    print(f"Aggregate parser {report['status']} (scoped): {directory / 'report.json'}", flush=True)
    return {"passed": 0, "failed": 1, "incomplete": 2}[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
