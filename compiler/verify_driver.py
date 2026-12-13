"""Verify the standalone Cappu file driver using real inputs and serialized ASTs."""

import json
import os
from pathlib import Path
import shutil

from compiler import verify_lexer, verify_parser


def read_tree(path):
    raw = json.loads(path.read_text(encoding="utf-8"))
    references = []
    if type(raw[0]) is int:
        # Version 8 is the only versioned layout an F0 parser fixture selects:
        # its reference rows follow the empty declaration/resource arenas.
        if raw[0] != 8 or len(raw) != 22 or any(raw[i] != [] for i in range(2, 21)):
            raise ValueError("unexpected versioned AST layout")
        references, raw = raw[21], raw[1]
    functions, parameters, blocks, statements, expressions, links = raw
    def token(raw):
        kind, start, end = raw
        return {"kind": kind, "start": start, "end": end}
    def optional(raw, convert):
        return {"None": True} if raw is None else {"Some": convert(raw)}
    def span(raw):
        start, count = raw
        return {"start": start, "count": count}
    tree = {
        "functions": len(functions), "parameters": len(parameters), "blocks": len(blocks),
        "statements": len(statements), "expressions": len(expressions), "links": len(links),
    }
    for i, (name, params, result, body) in enumerate(functions):
        tree[f"f{i}"] = {"name": token(name), "parameters": span(params),
                        "result_type": optional(result, token), "body": body}
    for i, (name, type_name) in enumerate(parameters):
        tree[f"p{i}"] = {"name": token(name), "type_name": token(type_name)}
    for i, raw in enumerate(blocks):
        tree[f"b{i}"] = span(raw)
    for i, (kind, item, name, type_name, then_block, else_block) in enumerate(statements):
        tree[f"s{i}"] = {"kind": kind, "item": optional(item, lambda x: x),
                         "name": optional(name, token), "type_name": optional(type_name, token),
                         "then_block": optional(then_block, lambda x: x),
                         "else_block": optional(else_block, lambda x: x)}
    for i, kind, integer, raw, left, right, args in expressions:
        key = f"e{i}"
        if key in tree or not 0 <= i < len(expressions):
            raise ValueError("duplicate or out of range expression index")
        tree[key] = {"Some": {"kind": kind, "integer": integer, "token": optional(raw, token),
                             "left": left, "right": right, "arguments": span(args)}}
    for i, raw in enumerate(links):
        tree[f"l{i}"] = raw
    tree["reference_types"] = len(references)
    for i, (type_name, borrow, mutable, open_, close) in enumerate(references):
        tree[f"r{i}"] = {"type_name": token(type_name), "borrow": token(borrow), "mutable": optional(mutable, token),
                         "open": optional(open_, token), "close": optional(close, token)}
    return tree


def accept(recorder, compiler, cc):
    root = recorder.directory / "f0-driver"
    root.mkdir()
    suffix = ".exe" if os.name == "nt" else ""
    binary = root / ("cappu-f0" + suffix)
    recorder.run([compiler, "build", verify_lexer.COMPILER_MANIFEST, "-o", binary, "--cc", cc, *verify_lexer.QUERY_BUILD],
                 kind="native_build_failure")
    standalone = root / "standalone"
    standalone.mkdir()
    copied = standalone / binary.name
    shutil.copy2(binary, copied)
    records = []

    def execute(name, source, expected, stage=0, status=0, budget=None, missing=False, existing=False):
        directory = root / name
        directory.mkdir()
        observed = []
        files = []
        for backend in ("interpreter", "native"):
            folder = directory / backend
            folder.mkdir()
            input_path = folder / "source input.cappu"
            target = folder / "syntax tree.json"
            if not missing:
                input_path.write_bytes(source)
            if existing:
                target.write_bytes(b"preserved")
            arguments = ["--input", input_path, "--output", target, "--fuel", "3000000"]
            if budget is not None:
                arguments += ["--heap-budget", str(budget)]
            command = [compiler, "run", verify_lexer.COMPILER_MANIFEST] if backend == "interpreter" else [copied]
            outcome = json.loads(recorder.run([*command, *arguments], expected=10 + stage if stage else 0,
                kind="execution_failure", cwd=folder, env={**os.environ, "PATH": ""} if backend == "native" else None))
            value = outcome["value"]
            if value["stage"] != stage or (stage != 3 and value["code"] != status):
                raise verify_lexer.LexerFailure("outcome_mismatch", f"{name}: unexpected driver result {outcome}")
            if stage == 0:
                tree = read_tree(target)
                verify_parser.check_output({"id": name, "expected": expected}, source,
                    {"status": "returned", "value": {"tree": {"Some": tree}, "failure": {"None": True}}})
            elif stage == 3:
                location = value["position"]["Some"]
                verify_parser.check_output({"id": name, "expected": expected}, source,
                    {"status": "returned", "value": {"tree": {"None": True},
                     "failure": {"Some": {"code": value["code"], "byte_offset": location["byte_offset"]}}}})
                if location != verify_lexer.position(source, expected["byte_offset"]):
                    raise verify_lexer.LexerFailure("outcome_mismatch", f"{name}: wrong diagnostic coordinates")
            if stage:
                if existing:
                    if target.read_bytes() != b"preserved":
                        raise verify_lexer.LexerFailure("outcome_mismatch", f"{name}: existing output changed")
                elif target.exists():
                    raise verify_lexer.LexerFailure("outcome_mismatch", f"{name}: unexpected output on failure")
            observed.append(outcome)
            files.append(target.read_bytes() if target.exists() else None)
        if observed[0] != observed[1] or files[0] != files[1]:
            raise verify_lexer.LexerFailure("outcome_mismatch", f"{name}: driver backends disagree")
        records.append({"id": name, "status": "passed", "directory": directory.relative_to(recorder.directory).as_posix(),
                        "outcome": observed[0]["value"],
                        "input_sha256": verify_lexer.digest(directory / "native" / "source input.cappu") if not missing else None,
                        "output_sha256": verify_lexer.digest(directory / "native" / "syntax tree.json") if files[1] is not None else None})

    cases = verify_lexer.fixtures("parser")
    for case in cases:
        error = "diagnostic" in case["expected"]
        execute(case["id"], case["source"].encode("utf-8"), case["expected"],
                stage=3 if error else 0, budget=case.get("heap_budget"))
    valid = next(case for case in cases if case["id"] == "C05")
    data = valid["source"].encode("utf-8")
    execute("missing-input", data, {}, stage=1, status=2, missing=True)
    execute("existing-output", data, {}, stage=4, status=2, existing=True)
    execute("read-allocation-failure", data, {}, stage=1, status=4, budget=0)
    execute("write-allocation-failure", b"", {}, stage=4, status=4, budget=0)
    execute("invalid-utf8", bytes([0xff]), {}, stage=2, status=1)
    return {"status": "passed", "binary": copied.relative_to(recorder.directory).as_posix(),
            "binary_sha256": verify_lexer.digest(copied), "c_sha256": verify_lexer.digest(binary.with_suffix(".c")),
            "cases": records}
