"""Validate actual Cappu typed rows and control flow, then replay fixed programs."""

from compiler.verify_lexer import LexerFailure, accept_component, byte_literal_value, position

OPS = {1: "+", 2: "-", 3: "*", 4: "/", 5: "%", 6: "==", 7: "!=", 8: "<", 9: "<=",
       10: ">", 11: ">=", 12: "&&", 13: "||"}
INTS = {1, 3, 4, 5}


def driver(case, source):
    if case.get("control_ir"):
        from compiler import verify_control_ir
        return verify_control_ir.driver(source)
    expected = case["expected"]
    sizes = {"nodes": len(expected.get("types", [])), "steps": expected.get("steps", 0),
             "functions": len(expected.get("functions", [])), "parameters": expected.get("parameters", 0),
             "links": expected.get("links", 0)}
    fields = ["bits:u8", "labels:usize"]
    values = ["bits:typed::target_bits(&p)", "labels:typed::label_count(&p)"]
    checks = []
    for name, prefix, ty, accessor in [
        ("nodes", "n", "typed::Node", "node"), ("steps", "s", "typed::Step", "instruction"),
        ("functions", "f", "bind::Signature", "function"), ("parameters", "p", "bind::Parameter", "parameter"),
        ("links", "l", "usize", "argument"),
    ]:
        count = {"nodes": "node_count", "steps": "step_count", "functions": "function_count",
                 "parameters": "parameter_count", "links": "link_count"}[name]
        fields.append(f"{name}:usize"); values.append(f"{name}:typed::{count}(&p)")
        checks.append(f"typed::{count}(&p)<{sizes[name]}")
        for i in range(sizes[name]):
            fields.append(f"{prefix}{i}:{ty}"); values.append(f"{prefix}{i}:typed::{accessor}(&p,{i})")
    load = "\n".join(f"if !append(&mut bytes,{b}){{return failed(0,255,zero);}}" for b in source)
    return f"""import compiler::source as text;
import compiler::typed as typed;
import compiler::bind as bind;
type Data = {{{','.join(fields)}}};
type Output = {{data:Option<Data>,error:Option<typed::Diagnostic>}};
fn failed(phase:u8,code:u8,position:text::Position)->Output{{
 return Output{{data:None,error:Some(typed::Diagnostic{{phase:phase,code:code,position:position}})}};
}}
fn append(bytes:&mut Vec<u8>,byte:u8)->bool{{
 match vec_try_push(bytes,byte){{None=>{{return true;}},Some(_)=>{{return false;}},}};
}}
fn main()->Output{{
 let zero=text::Position{{byte_offset:0,line:1,column:1}};
 let mut bytes=vec_new::<u8>();{load}
 match text::from_bytes(bytes){{
  Err(at)=>{{return failed(0,254,at);}},
  Ok(source)=>{{match typed::analyze(source,{case.get('target_bits',64)}){{
   Err(e)=>{{return Output{{data:None,error:Some(e)}};}},
   Ok(p)=>{{if {' || '.join(checks)}{{return failed(3,253,zero);}}
    return Output{{data:Some(Data{{{','.join(values)}}}),error:None}};
   }},
  }};}},
 }};
}}"""


def bounds(ty, bits):
    return {1: (-(2**31), 2**31-1), 3: (0, 255), 4: (0, 2**32-1), 5: (0, 2**bits-1)}[ty]


class IRTrap(Exception):
    def __init__(self, kind, at):
        self.kind, self.at = kind, at


def validate(data, source):
    nodes = [data[f"n{i}"] for i in range(data["nodes"])]
    steps = [data[f"s{i}"] for i in range(data["steps"])]
    functions = [data[f"f{i}"] for i in range(data["functions"])]
    params = [data[f"p{i}"] for i in range(data["parameters"])]
    links = [data[f"l{i}"] for i in range(data["links"])]
    def spelling(start, end):
        if not 0 <= start < end <= len(source): raise ValueError("invalid source span")
        return source[start:end].decode("ascii")
    for f in functions:
        span = f["parameters"]
        if not 0 <= span["start"] <= span["start"]+span["count"] <= len(params):
            raise ValueError("invalid signature parameter range")
    for i, n in enumerate(nodes):
        text = spelling(n["start"], n["end"]); ty = n["type_id"]; kind = n["kind"]
        if kind == 1:
            byte = byte_literal_value(text)
            if byte is not None:
                # A byte literal has the fixed type u8 (L92).
                if ty != 3: raise ValueError("byte literal is not u8")
            elif ty not in INTS or not text.isdecimal(): raise ValueError("invalid typed integer")
            else:
                lo, hi = bounds(ty, data["bits"])
                if not lo <= int(text) <= hi: raise ValueError("integer outside its chosen type")
        elif kind == 2:
            f = functions[n["scope"]]; span = f["parameters"]
            if n["index"] >= span["count"] or params[span["start"]+n["index"]]["type_id"] != ty:
                raise ValueError("parameter read has wrong type")
        elif kind == 3:
            if not 0 <= n["left"] < i or not 0 <= n["right"] < i: raise ValueError("cyclic operand")
            a, b = nodes[n["left"]]["type_id"], nodes[n["right"]]["type_id"]
            op = n["operator"]
            if OPS[op] != text or a != b: raise ValueError("invalid binary operation")
            allowed = {2} if op >= 12 else ({2}|INTS if op in {6,7} else INTS)
            if a not in allowed or ty != (2 if op >= 6 else a): raise ValueError("wrong binary type")
        elif kind == 4:
            f = functions[n["index"]]; span = f["parameters"]; args = n["arguments"]
            if text != "(" or args["count"] != span["count"] or f["result_type"] != ty:
                raise ValueError("invalid call signature")
            if not 0 <= args["start"] <= args["start"]+args["count"] <= len(links):
                raise ValueError("invalid call argument range")
            callee = nodes[n["left"]]
            if callee["kind"] != 6 or callee["index"] != n["index"]: raise ValueError("wrong call target")
            for j in range(args["count"]):
                child = links[args["start"]+j]
                if not 0 <= child < i or nodes[child]["type_id"] != params[span["start"]+j]["type_id"]:
                    raise ValueError("wrong call argument type")
        elif kind == 5:
            if ty != 2 or text != ("true" if n["index"] == 1 else "false") or n["index"] not in {0,1}:
                raise ValueError("invalid boolean literal")
        elif kind == 6:
            if ty != 6 or text != spelling(functions[n["index"]]["name"]["start"], functions[n["index"]]["name"]["end"]):
                raise ValueError("invalid function descriptor")
        else: raise ValueError("unknown IR node")
    groups = [[] for _ in functions]
    previous = 0
    for s in steps:
        if not previous <= s["function"] < len(groups): raise ValueError("invalid instruction function order")
        if not 0 <= s["byte_offset"] < len(source): raise ValueError("invalid instruction source offset")
        previous = s["function"]; groups[previous].append(s)
    label_ids = set()
    for function, group in enumerate(groups):
        if not group: raise ValueError("missing function instructions")
        labels = {}
        for pc, s in enumerate(group):
            if s["op"] == 4:
                if s["label"] in label_ids: raise ValueError("duplicate label")
                label_ids.add(s["label"]); labels[s["label"]] = pc
        incoming = {0: set()}
        def flow(pc, defined):
            if pc >= len(group): raise ValueError("function falls through")
            incoming[pc] = incoming[pc] & defined if pc in incoming else set(defined)
        for pc, s in enumerate(group):
            if pc not in incoming: raise ValueError("unreachable emitted instruction")
            defined = set(incoming[pc]); op = s["op"]; used = []
            n = nodes[s["node"]] if op in {1,2,3,5,7} else None
            if op in {1,2,3,4}:
                located = nodes[s["node"]]
                if s["byte_offset"] != located["start"]: raise ValueError("wrong expression source offset")
            if op in {5,6}:
                at = s["byte_offset"]
                implicit = op == 6 and at == functions[function]["name"]["start"]
                if not implicit and source[at:at+6] != b"return": raise ValueError("wrong return source offset")
            if op == 1:
                if n["kind"] == 6: raise ValueError("function descriptor evaluated as a value")
                if n["kind"] == 2 and n["scope"] != function: raise ValueError("wrong parameter scope")
                if n["kind"] == 3: used = [n["left"], n["right"]]
                if n["kind"] == 4:
                    a = n["arguments"]; used = links[a["start"]:a["start"]+a["count"]]
                if not set(used) <= defined: raise ValueError("operand used before definition")
                defined.add(s["node"])
            elif op in {2,3}:
                if n["kind"] != 3 or n["operator"] != (12 if op == 2 else 13) or n["left"] not in defined:
                    raise ValueError("invalid short-circuit guard")
                target = labels[s["label"]]
                if target <= pc: raise ValueError("guard is not a forward branch")
                defined.add(s["node"]); flow(target, defined)
            elif op == 5:
                if s["node"] not in defined or n["type_id"] != functions[function]["result_type"] or n["type_id"] == 0:
                    raise ValueError("invalid return value")
                continue
            elif op == 6:
                if functions[function]["result_type"] != 0: raise ValueError("invalid void return")
                continue
            elif op == 7:
                if s["node"] not in defined: raise ValueError("discard before evaluation")
            elif op != 4: raise ValueError("unknown instruction")
            flow(pc+1, defined)
    if label_ids != set(range(data["labels"])): raise ValueError("label table differs")
    return nodes, groups, functions, links


def execute(model, source, entry):
    nodes, groups, functions, links = model
    trace = []
    def run(function, args):
        f = functions[function]; name = source[f["name"]["start"]:f["name"]["end"]].decode("ascii")
        trace.append(name); values = {}; group = groups[function]
        labels = {s["label"]:i for i,s in enumerate(group) if s["op"] == 4}
        pc = 0
        while pc < len(group):
            s = group[pc]; op = s["op"]
            if op == 1:
                n = nodes[s["node"]]; kind = n["kind"]
                if kind == 1:
                    text = source[n["start"]:n["end"]].decode("ascii")
                    byte = byte_literal_value(text)
                    value = byte if byte is not None else int(text)
                elif kind == 2: value = args[n["index"]]
                elif kind == 5: value = bool(n["index"])
                elif kind == 4:
                    a = n["arguments"]; value = run(n["index"], [values[x] for x in links[a["start"]:a["start"]+a["count"]]])
                else:
                    a,b=values[n["left"]],values[n["right"]]; code=n["operator"]
                    if code in {4,5}:
                        if b == 0: raise IRTrap("division_by_zero",n["start"])
                        if n["type_id"] == 1 and a == -(2**31) and b == -1: raise IRTrap("overflow",n["start"])
                        q=(abs(a)//abs(b))*(-1 if (a<0)!=(b<0) else 1)
                        value=q if code==4 else a-q*b
                    elif code==1:value=a+b
                    elif code==2:value=a-b
                    elif code==3:value=a*b
                    elif code==6:value=a==b
                    elif code==7:value=a!=b
                    elif code==8:value=a<b
                    elif code==9:value=a<=b
                    elif code==10:value=a>b
                    elif code==11:value=a>=b
                    elif code==12:value=a and b
                    else:value=a or b
                    if n["type_id"] in INTS:
                        lo,hi=bounds(n["type_id"],entry["bits"])
                        if not lo<=value<=hi:raise IRTrap("overflow",n["start"])
                values[s["node"]]=value
            elif op in {2,3}:
                n=nodes[s["node"]]; value=values[n["left"]];values[s["node"]]=value
                if (op==2 and not value) or (op==3 and value):pc=labels[s["label"]];continue
            elif op==5:return values[s["node"]]
            elif op==6:return None
            pc+=1
        raise ValueError("IR execution fell through")
    index=next(i for i,f in enumerate(functions) if source[f["name"]["start"]:f["name"]["end"]].decode("ascii")==entry.get("entry","main"))
    try:return {"value":run(index,entry.get("args",[])),"trace":trace}
    except IRTrap as trap:return {"trap":trap.kind,"byte_offset":trap.at,"trace":trace}


def check_output(case, source, output):
    if case.get("control_ir"):
        from compiler import verify_control_ir
        return verify_control_ir.check_legacy(case, source, output)
    try:
        if output["status"]!="returned":raise ValueError("typed driver did not return")
        result=output["value"];expected=case["expected"]
        if "diagnostic" in expected:
            error={"phase":expected.get("phase",2),"code":expected["diagnostic"],"position":position(source,expected["byte_offset"])}
            if result["data"]!={"None":True} or result["error"]!={"Some":error}:raise ValueError(f"wrong diagnostic: {result}")
            return
        if result["error"]!={"None":True}:raise ValueError(f"unexpected diagnostic: {result}")
        data=result["data"]["Some"]
        if [data[k] for k in ["nodes","steps","functions","parameters","links","labels","bits"]] != [len(expected["types"]),expected["steps"],len(expected["functions"]),expected["parameters"],expected["links"],expected.get("labels",0),case.get("target_bits",64)]:
            raise ValueError("typed table sizes or target differ")
        if [data[f"n{i}"]["type_id"] for i in range(data["nodes"])]!=expected["types"]:raise ValueError("chosen types differ")
        names=[source[data[f"f{i}"]["name"]["start"]:data[f"f{i}"]["name"]["end"]].decode("ascii") for i in range(data["functions"])]
        if names!=expected["functions"]:raise ValueError("function table differs")
        model=validate(data,source)
        for entry in expected.get("runs",[]):
            actual=execute(model,source,{**entry,"bits":data["bits"]})
            oracle={k:v for k,v in entry.items() if k not in {"entry","args"}}
            if actual!=oracle:raise ValueError(f"expected execution {oracle}, observed {actual}")
    except (KeyError,ValueError,TypeError,IndexError,StopIteration) as error:
        raise LexerFailure("outcome_mismatch",f"{case['id']}: {error}") from error


def accept(recorder,binary,cc):
    from compiler.verify_shared_queries import accept_queries
    return accept_queries(recorder,binary,cc,"typed",check_output)
