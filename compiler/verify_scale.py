"""Bound F0 analysis fuel on fixed generated sources and actual native drivers."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
import uuid

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler.verify_lexer import COMPILER_MANIFEST, LexerFailure, build_all, QUERY_BUILD

FIXTURES = COMPILER_MANIFEST.parent / "fixtures" / "analysis-scale" / "cases.json"
REQUIRED = {"context-1000", "context-1024", "context-2048", "functions-256", "chain-128", "chain-256",
            "duplicate-chain-128", "mixed-order", "cycle-128", "range-1024"}


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def fixtures():
    data = json.loads(FIXTURES.read_text(encoding="utf-8"))
    cases = data["cases"]
    names = [c["name"] for c in cases]
    if data["schema"] != 1 or len(set(names)) != len(names) or not REQUIRED <= set(names):
        raise LexerFailure("manifest_error", "missing or repeated analysis scale cases")
    for c in cases:
        if not re.fullmatch(r"[a-z][a-z0-9-]*", c["name"]) or not isinstance(c["fuel"], int) or c["fuel"] <= 0:
            raise LexerFailure("manifest_error", "invalid analysis scale case")
    return cases


def source(case):
    kind = case["kind"]
    if kind == "mixed":
        return ("fn a()->i32{return c()+c();}fn b()->i32{return 1;}"
                "fn c()->i32{return e();}fn d()->i32{return b();}fn e()->i32{return 1;}\n").encode()
    n = case["size"]
    if not isinstance(n, int) or not 1 <= n <= 4096:
        raise LexerFailure("manifest_error", "invalid analysis source size")
    if kind in {"context", "range"}:
        first = "256" if kind == "range" else "1"
        terms = [first]+["1"]*(n-1)
        group = case.get("group_size", n)
        if not isinstance(group, int) or not 1 <= group <= n:
            raise LexerFailure("manifest_error", "invalid expression group size")
        expression = "+".join(terms)
        if group < n:
            expression = "+".join("("+"+".join(terms[i:i+group])+")" for i in range(0,n,group))
        return ("fn f(x:u8)->bool{return " + expression + "==x;}\n").encode()
    if kind == "functions":
        return "\n".join(f"fn f{i}(x:u8)->bool{{return 1+1+1+1+1==x;}}" for i in range(n)).encode()
    if kind in {"chain", "duplicate", "cycle"}:
        items = []
        for i in range(n):
            target = f"f{(i+1)%n}()"
            body = target+"+"+target if kind == "duplicate" else target
            if i+1 == n and kind != "cycle":
                body = "1"
            items.append(f"fn f{i}()->i32{{return {body};}}")
        return "\n".join(items).encode()
    raise LexerFailure("manifest_error", f"unknown analysis source kind: {kind}")


def driver(case):
    expected = case["expected"]
    order = expected.get("order", "ascending")
    if isinstance(order, list):
        choose = "".join(f"if at=={i}{{return {value};}}" for i, value in enumerate(order))
        choose += "return count;"
    else:
        if order not in {"ascending", "descending"}:
            raise LexerFailure("manifest_error", "invalid fixed dependency order")
        choose = "return count-1-at;" if order == "descending" else "return at;"
    return """import compiler::source as text;
import compiler::typed as typed;
type Output = {
 phase:u8,code:u8,byte_offset:usize,functions:usize,nodes:usize,steps:usize,
 labels:usize,order_ok:bool,known_types:bool,
 t0:usize,t1:usize,t2:usize,t3:usize,t4:usize,t5:usize,t6:usize
};
fn failed(phase:u8,code:u8,at:usize)->Output {
 return Output{phase:phase,code:code,byte_offset:at,functions:0,nodes:0,steps:0,
 labels:0,order_ok:false,known_types:false,t0:0,t1:0,t2:0,t3:0,t4:0,t5:0,t6:0};
}
fn expected_order(at:usize,count:usize)->usize { CHOOSE }
fn main()->Output {
 let mut bytes=vec_new::<u8>();
 let input=io_read_input(&mut bytes);
 if input!=0{return failed(0,input,0);}
 match text::from_bytes(bytes){
  Err(at)=>{return failed(0,254,at.byte_offset);},
  Ok(source)=>{match typed::analyze(source,64){
   Err(error)=>{return failed(error.phase,error.code,error.position.byte_offset);},
   Ok(program)=>{
    let functions=typed::function_count(&program);let nodes=typed::node_count(&program);
    let mut ordered=true;let mut known=true;let mut i=0usize;
    let mut t0=0usize;let mut t1=0usize;let mut t2=0usize;let mut t3=0usize;
    let mut t4=0usize;let mut t5=0usize;let mut t6=0usize;
    while i<functions{
     if typed::dependency(&program,i)!=expected_order(i,functions){ordered=false;}
     i=i+1;
    }
    i=0;
    while i<nodes{
     let node=typed::node(&program,i);
     if node.type_id==0{t0=t0+1;}else if node.type_id==1{t1=t1+1;}
     else if node.type_id==2{t2=t2+1;}else if node.type_id==3{t3=t3+1;}
     else if node.type_id==4{t4=t4+1;}else if node.type_id==5{t5=t5+1;}
     else if node.type_id==6{t6=t6+1;}else{known=false;}
     i=i+1;
    }
    return Output{phase:0,code:0,byte_offset:0,functions:functions,nodes:nodes,
     steps:typed::step_count(&program),labels:typed::label_count(&program),
     order_ok:ordered,known_types:known,t0:t0,t1:t1,t2:t2,t3:t3,t4:t4,t5:t5,t6:t6};
   },
  };},
 };
}
""".replace("CHOOSE", choose)


def check(case, result):
    e = case["expected"]
    if result["status"] != "returned":
        raise LexerFailure("outcome_mismatch", "scale driver did not return")
    outcome = result["value"]
    expected = dict(phase=0, code=0, byte_offset=0, functions=0, nodes=0, steps=0,
                    labels=0, order_ok=False, known_types=False, **{f"t{i}": 0 for i in range(7)})
    if "diagnostic" in e:
        expected.update(phase=e["phase"], code=e["diagnostic"], byte_offset=e["byte_offset"])
    else:
        expected.update(functions=e["functions"], nodes=e["nodes"], steps=e["steps"],
                        order_ok=True, known_types=True, **{f"t{i}": n for i, n in enumerate(e["types"])})
    if outcome != expected:
        raise LexerFailure("outcome_mismatch", f"{case['name']}: expected {expected}, observed {outcome}")


def accept(recorder, binary, cc):
    recorder.run([binary, "check", COMPILER_MANIFEST], kind="decision_mismatch")
    # Prepare each case, build the independent drivers in parallel, then run
    # and compare in manifest order.
    prepared = []
    for case in fixtures():
        directory = recorder.directory / ("f0-scale-"+case["name"])
        directory.mkdir()
        input_file = directory / "input.cappu"
        input_file.write_bytes(source(case))
        control_exit = case.get("bootstrap_exit", 0)
        control = recorder.run([binary, "check", input_file], expected=control_exit, kind="decision_mismatch")
        for required in (case.get("bootstrap_diagnostic"), case.get("bootstrap_reason")):
            if required and required not in control:
                raise LexerFailure("decision_mismatch", "scale control lacks the expected diagnostic")
        (directory/"main.cappu").write_text(driver(case), encoding="utf-8", newline="\n")
        manifest = directory / "cappu.toml"
        manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler='
                            + json.dumps(COMPILER_MANIFEST.as_posix(), ensure_ascii=False)+"\n", encoding="utf-8")
        artifact = directory / ("scale-driver.exe" if os.name == "nt" else "scale-driver")
        prepared.append((case, directory, input_file, control_exit, manifest, artifact))
    build_all(recorder, [([binary, "build", manifest, "-o", artifact, "--cc", cc, *QUERY_BUILD], {"kind": "native_build_failure"})
                         for _, _, _, _, manifest, artifact in prepared])
    records = []
    for case, directory, input_file, control_exit, manifest, artifact in prepared:
        isolated = directory / "standalone"
        isolated.mkdir()
        copied = isolated / artifact.name
        shutil.copy2(artifact, copied)
        options = ["--input", str(input_file), "--fuel", str(case["fuel"])]
        vm = json.loads(recorder.run([binary, "run", manifest, *options], kind="scale_execution_failure"))
        native = json.loads(recorder.run([copied, *options], cwd=isolated,
                            env={**os.environ, "PATH": ""}, kind="scale_execution_failure"))
        check(case, vm)
        check(case, native)
        if vm != native:
            raise LexerFailure("outcome_mismatch", "scale driver backends differ")
        records.append(dict(name=case["name"], status="passed", fuel=case["fuel"],
                            bootstrap_decision={0: "accepted", 1: "invalid", 2: "unsupported"}[control_exit],
                            input_sha256=digest(input_file), binary_sha256=digest(copied),
                            c_sha256=digest(artifact.with_suffix(".c")), outcome=native["value"], directory=directory.name))
    return records


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cappu", type=Path, required=True)
    parser.add_argument("--cc", help="override the CC environment variable")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--timeout", type=float, default=600)
    args = parser.parse_args(argv)
    if args.timeout <= 0:
        parser.error("--timeout must be positive")
    import verify
    def run(ctx):
        binary = args.cappu.resolve()
        if not binary.is_file():
            raise verify.Failure("tool_missing", "requires a stage 0 binary", incomplete=True)
        ctx.report["compiler_sha256"] = digest(binary)
        ctx.report["f0_scale_manifest_sha256"] = digest(FIXTURES)
        ctx.report["f0_scale"] = accept(ctx.recorder, binary, ctx.cc)
    gate = verify.Gate("f0-analysis-scale", run, tools=("cc",))
    directory = (args.output or ROOT/"build/analysis-scale"/uuid.uuid4().hex).resolve()
    previous_cc = os.environ.get("CC")
    try:
        if args.cc is not None:
            os.environ["CC"] = args.cc
        report = verify.run_gates(directory, args.timeout, gates=(gate,), complete_acceptance=False)
    except (OSError, ValueError) as error:
        print(f"verification[incomplete]: {error}", file=sys.stderr)
        return 2
    finally:
        if previous_cc is None:
            os.environ.pop("CC", None)
        else:
            os.environ["CC"] = previous_cc
    print(f"Analysis scale verification {report['status']} (scoped): {directory/'report.json'}")
    return {"passed": 0, "failed": 1, "incomplete": 2}[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
