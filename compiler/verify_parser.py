"""Execute the F0 parser and reconstruct its public flat AST for verification."""

from compiler.verify_lexer import LexerFailure, accept_component, byte_literal_value, byte_string_value


ARENAS = {
    "functions": ("f", "parser::Function", "function"),
    "parameters": ("p", "parser::Parameter", "parameter"),
    "blocks": ("b", "parser::Range", "block"),
    "statements": ("s", "parser::Statement", "statement"),
    "expressions": ("e", "Option<parser::Expression>", "pop_expression"),
    "links": ("l", "usize", "link"),
    "reference_types": ("r", "parser::ReferenceType", "reference_type"),
}
ERRORS = {
    1: "expected_expression", 2: "expected_declaration", 3: "expected_token",
    4: "integer_out_of_range", 5: "storage_exhausted", 6: "nesting_limit",
    7: "unparenthesized_comparison_chain", 8: "legacy_shape_use_type_or_class",
    17: "unterminated_block_comment", 18: "unexpected_byte", 19: "token_storage_exhausted",
}


def sizes(expected):
    """Determine the widths of the fixed observation records from the oracle."""
    counts = dict.fromkeys(ARENAS, 0)

    def expression(node):
        counts["expressions"] += 1
        if "binary" in node:
            expression(node["left"])
            expression(node["right"])
        if "unary" in node:
            expression(node["value"])
        if "call" in node:
            counts["links"] += len(node["args"])
            callee = node["call"]
            expression({"name": callee} if isinstance(callee, str) else callee)
            for argument in node["args"]:
                expression(argument)

    def annotation(spelling):
        if spelling is not None and spelling.startswith("&"):
            counts["reference_types"] += 1

    def block(body):
        counts["blocks"] += 1
        counts["statements"] += len(body)
        counts["links"] += len(body)
        for statement in body:
            if "block" in statement:
                block(statement["block"])
            elif "let" in statement or "assign" in statement:
                annotation(statement.get("type"))
                expression(statement["value"])
            elif "if" in statement:
                expression(statement["if"])
                block(statement["then"])
                if statement["else"] is not None:
                    block(statement["else"])
            elif "while" in statement:
                expression(statement["while"])
                block(statement["body"])
            else:
                expr = next(iter(statement.values()))
                if expr is not None:
                    expression(expr)

    for function in expected.get("functions", []):
        counts["functions"] += 1
        counts["parameters"] += len(function["params"])
        for parameter in function["params"]:
            annotation(parameter["type"])
        annotation(function["result"])
        block(function["body"])
    return counts


def driver(case, source, *, observation_sizes=None):
    fields, values, checks = [], [], []
    for arena, size in (observation_sizes or sizes(case["expected"])).items():
        prefix, ty, accessor = ARENAS[arena]
        fields.append(f"{arena}:usize")
        values.append(f"{arena}:parser::{arena[:-1]}_count(&ast)")
        checks.append(f"parser::{arena[:-1]}_count(&ast) < {size}")
        for index in reversed(range(size)):
            fields.append(f"{prefix}{index}:{ty}")
            call = "&mut ast" if arena == "expressions" else f"&ast,{index}"
            values.append(f"{prefix}{index}:parser::{accessor}({call})")
    load = "\n".join(f"if !append_byte(&mut bytes,{byte}) {{ return failure(255,0); }}" for byte in source)
    return f"""import compiler::source as text;
import compiler::parser as parser;
type Tree = {{ {','.join(fields)} }};
type Output = {{ tree:Option<Tree>, failure:Option<parser::Diagnostic> }};
fn failure(code:u8,offset:usize)->Output {{
    return Output {{tree:None,failure:Some(parser::Diagnostic{{code:code,byte_offset:offset}})}};
}}
fn append_byte(bytes:&mut Vec<u8>,byte:u8)->bool {{
    match vec_try_push(bytes,byte) {{
        None=>{{return true;}}, Some(_)=>{{return false;}},
    }};
}}
fn main()->Output {{
    let mut bytes=vec_new::<u8>();
    {load}
    match text::from_bytes(bytes) {{
        Err(at)=>{{return failure(254,at.byte_offset);}},
        Ok(source)=>{{
            match parser::parse(&source) {{
                Err(error)=>{{return failure(error.code,error.byte_offset);}},
                Ok(parsed)=>{{
                    let mut ast=parsed;
                    if {' || '.join(checks)} {{ return failure(253,0); }}
                    return Output {{tree:Some(Tree{{{','.join(values)}}}),failure:None}};
                }},
            }};
        }},
    }};
}}
"""


class AstReader:
    def __init__(self, source, tree):
        self.source = source
        self.limits = {name: tree[name] for name in ARENAS}
        self.arenas = {
            name: {i: tree[f"{prefix}{i}"] for i in range(tree[name])}
            for name, (prefix, _, _) in ARENAS.items()
        }

    def spelling(self, token):
        start, end = token["start"], token["end"]
        if not 0 <= start < end <= len(self.source):
            raise ValueError("token span is outside the source")
        return self.source[start:end].decode("ascii")

    def name(self, token, expected):
        text = self.spelling(token)
        if token["kind"] != 1 or not (text.isidentifier() if expected is None else text == expected):
            raise ValueError("reference syntax token does not match its spelling")
        return text

    def type_spelling(self, token):
        # A type record keeps its base name token; a reference row attached to
        # that token supplies `&`, optional `mut` and slice brackets.
        self.name(token, None)
        rows = [i for i, row in self.arenas["reference_types"].items() if row["type_name"] == token]
        if len(rows) > 1:
            raise ValueError("type occurrence has several reference rows")
        if not rows:
            return self.spelling(token)
        row = self.arenas["reference_types"].pop(rows[0])
        borrow, mutable = row["borrow"], row["mutable"].get("Some")
        open_, close = row["open"].get("Some"), row["close"].get("Some")
        if borrow["kind"] != 3 or self.spelling(borrow) != "&" or (open_ is None) != (close is None):
            raise ValueError("reference row does not match its syntax")
        order = [borrow]
        if mutable is not None:
            self.name(mutable, "mut")
            order.append(mutable)
        if open_ is not None:
            if open_["kind"] != 3 or self.spelling(open_) != "[" or close["kind"] != 3 or self.spelling(close) != "]":
                raise ValueError("slice brackets do not match their spelling")
            order += [open_, token, close]
        else:
            order.append(token)
        if any(a["end"] > b["start"] for a, b in zip(order, order[1:])):
            raise ValueError("reference syntax tokens are out of order")
        text = self.source[borrow["start"]:order[-1]["end"]].decode("ascii")
        if "".join(text.split()) != "".join(self.spelling(t) for t in order):
            raise ValueError("reference type contains unrecorded syntax")
        return text

    def take_range(self, arena, span):
        start = span["start"]
        end = start + span["count"]
        if not 0 <= start <= end <= self.limits[arena]:
            raise ValueError("AST range is outside its arena")
        return [self.arenas[arena].pop(i) for i in range(start, end)]

    def expression(self, index):
        value = self.arenas["expressions"].pop(index)["Some"]
        kind = value["kind"]
        if kind == 1:
            token = value["token"]["Some"]
            spelling = self.spelling(token)
            byte = byte_literal_value(spelling)
            if token["kind"] == 4 and byte is not None:
                number = byte
            elif token["kind"] != 2 or not spelling.isdecimal():
                raise ValueError("integer token is not decimal digits or a byte literal")
            else:
                number = int(spelling)
            if "integer" in value and (type(value["integer"]) is not int or value["integer"] != number):
                raise ValueError("serialized integer does not match its original token")
            return {"integer": number}
        if kind == 2:
            return {"name": self.spelling(value["token"]["Some"])}
        if kind == 3:
            return {"binary": self.spelling(value["token"]["Some"]),
                    "left": self.expression(value["left"]), "right": self.expression(value["right"])}
        if kind == 4:
            token = value["token"]["Some"]
            if token["kind"] != 3 or self.spelling(token) != "(":
                raise ValueError("call token does not identify its opening parenthesis")
            callee = self.expression(value["left"])
            args = self.take_range("links", value["arguments"])
            return {"call": callee.get("name", callee), "args": [self.expression(i) for i in args]}
        if kind == 7:
            # The scalar AST keeps only the dereference prefix (D058).
            token = value["token"]["Some"]
            if token["kind"] != 3 or self.spelling(token) != "*":
                raise ValueError("scalar unary node is not a dereference")
            return {"unary": "*", "value": self.expression(value["left"])}
        if kind == 10:
            # A byte string keeps its literal token (D058); decoding is the lexer's.
            token = value["token"]["Some"]
            spelling = self.spelling(token)
            # The file driver serializes no origin; the query driver must match the token.
            if token["kind"] != 5 or byte_string_value(spelling) is None or value.get("origin", token) != token:
                raise ValueError("byte string node does not keep its literal token")
            return {"bytes": spelling}
        raise ValueError("unknown expression")

    def block(self, index):
        items = self.take_range("links", self.arenas["blocks"].pop(index))
        body = []
        for entry in items:
            statement = self.arenas["statements"].pop(entry)
            kind, item = statement["kind"], statement["item"]
            if kind == 1:
                body.append({"return": self.expression(item["Some"]) if "Some" in item else None})
            elif kind == 2:
                body.append({"expression": self.expression(item["Some"])})
            elif kind == 3:
                body.append({"block": self.block(item["Some"])})
            elif kind in (4, 5):
                annotation = statement["type_name"].get("Some")
                body.append({"let": self.spelling(statement["name"]["Some"]), "mut": kind == 5,
                             "type": self.type_spelling(annotation) if annotation else None,
                             "value": self.expression(item["Some"])})
            elif kind == 6:
                body.append({"assign": self.spelling(statement["name"]["Some"]),
                             "value": self.expression(item["Some"])})
            elif kind == 7:
                otherwise = statement["else_block"].get("Some")
                body.append({"if": self.expression(item["Some"]),
                             "then": self.block(statement["then_block"]["Some"]),
                             "else": None if otherwise is None else self.block(otherwise)})
            elif kind == 8:
                body.append({"while": self.expression(item["Some"]),
                             "body": self.block(statement["then_block"]["Some"])})
            else:
                raise ValueError("unknown statement")
        return body

    def read(self):
        functions = []
        for index in range(len(self.arenas["functions"])):
            function = self.arenas["functions"].pop(index)
            params = self.take_range("parameters", function["parameters"])
            result = function["result_type"].get("Some")
            functions.append({
                "name": self.spelling(function["name"]),
                "params": [{"name": self.spelling(p["name"]), "type": self.type_spelling(p["type_name"])} for p in params],
                "result": self.type_spelling(result) if result else None,
                "body": self.block(function["body"]),
            })
        if any(self.arenas.values()):
            raise ValueError("unreferenced AST records")
        return {"functions": functions}


def check_output(case, source, output):
    expected = case["expected"]
    try:
        if output["status"] != "returned":
            raise ValueError("parser did not return")
        value = output["value"]
        if "diagnostic" in expected:
            failure = value["failure"]["Some"]
            actual = {"diagnostic": ERRORS.get(failure["code"]), "byte_offset": failure["byte_offset"]}
            if value["tree"] != {"None": True}:
                raise ValueError("unexpected AST with failure")
        else:
            if value["failure"] != {"None": True}:
                raise ValueError(f"unexpected diagnostic {value['failure']!r}")
            actual = AstReader(source, value["tree"]["Some"]).read()
        if actual != expected:
            raise ValueError(f"expected {expected!r}, observed {actual!r}")
    except (KeyError, ValueError, TypeError) as error:
        raise LexerFailure("outcome_mismatch", f"{case['id']}: {error}") from error


def accept(recorder, binary, cc):
    from compiler.verify_shared_queries import accept_queries
    return accept_queries(recorder, binary, cc, "parser", check_output)
