"""Actual Cappu union declaration identities/layouts; no active-member body proof."""
import argparse
import copy
import json
import os
from pathlib import Path
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from compiler import verify_types as types
from compiler import verify_scalar_reference as protocol
from compiler.verify_lexer import digest

FIXTURES = ROOT / "compiler/fixtures/variants/types.json"


def fixtures():
    d=protocol.decode(FIXTURES.read_text(encoding="utf-8"))
    types.require(type(d.get("schema")) is int and d["schema"]==1 and d.get("component")=="variant-types"
                  and d.get("range")=="C1650-C1699", "wrong union type manifest")
    cases=d["cases"]
    types.require([c["id"] for c in cases]==[f"C{i}"for i in range(1650,1684)]
                  and len({c["name"]for c in cases})==34, "incomplete union type matrix")
    types.require(sum("types"in c["expected"]for c in cases)==22, "missing union layout or rejection coverage")
    for c in cases:
        types.require(type(c["target_bits"])is int and c["target_bits"]in{32,64},"wrong target width")
        types.require(c["seed_exit"]is None or type(c["seed_exit"])is int and c["seed_exit"]in{0,1,2},"invalid seed decision")
        types.require(type(c["source"])is str and c["source"],"missing union source")
    return cases


def negative_controls(data, source, expected):
    changes=[]
    for value in [1,False,0.0]:
        bad=copy.deepcopy(data);bad["f1"]["offset"]={"Some":value};changes.append(("nonzero-or-noninteger-offset-"+repr(value),bad))
    for kind in [1,2,True,3.0]:
        bad=copy.deepcopy(data);bad["t7"]["kind"]=kind;changes.append(("type-kind-"+repr(kind),bad))
    bad=copy.deepcopy(data);bad["t7"]["size"]=8;changes.append(("sum-members-instead-of-max",bad))
    bad=copy.deepcopy(data);bad["t7"]["alignment"]=1;changes.append(("ignore-largest-alignment",bad))
    bad=copy.deepcopy(data);bad["t7"]["copyable"]=1;changes.append(("nonboolean-copy",bad))
    bad=copy.deepcopy(data);bad["f1"]["type_id"]=1;changes.append(("wrong-complete-member-type",bad))
    for name,bad in changes:
        try:types.validate(bad,source,expected)
        except (ValueError,KeyError,IndexError,TypeError):continue
        raise protocol.ReferenceFailure("negative_control_failure",name+" accepted")
    return [name for name,_ in changes]


def accept(recorder,compiler,cc,result):
    cases=fixtures()
    types.accept(recorder,compiler,cc,result,cases=cases,directory="variant-types")
    result.update(status="incomplete",mode="actual-cappu-union-layout",active_member_semantics_verified=False,
                  user_union_codegen_verified=False,reference_decisions=[])
    root=recorder.directory/"variant-types"
    c=cases[0];folder=root/c["id"];raw=protocol.decode((folder/"native.json").read_text(encoding="utf-8"))["value"]["data"]["Some"]
    result["negative_controls"]=negative_controls(raw,(folder/"input.cappu").read_bytes(),c["expected"])
    for c in cases:
        if c["seed_exit"]is None:continue
        source=root/c["id"]/"input.cappu"
        recorder.run([compiler,"check",source],expected=c["seed_exit"],kind="reference_decision_mismatch")
        result["reference_decisions"].append(dict(id=c["id"],status="passed",exit=c["seed_exit"]))
    result.update(status="passed",union_layout_verified=True)


def main(argv=None):
    import verify
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--cappu",type=Path,required=True);p.add_argument("--cc");p.add_argument("--output",type=Path);p.add_argument("--timeout",type=float,default=600);args=p.parse_args(argv)
    if args.timeout<=0:p.error("--timeout must be positive")
    def run(ctx):
        compiler=args.cappu.resolve()
        if not compiler.is_file():raise verify.Failure("tool_missing","Stage 0 executable missing",incomplete=True)
        ctx.report.update(compiler_sha256=digest(compiler),variant_types_manifest_sha256=digest(FIXTURES),variant_types={});accept(ctx.recorder,compiler,ctx.cc,ctx.report["variant_types"])
    previous=os.environ.get("CC")
    try:
        if args.cc is not None:os.environ["CC"]=args.cc
        directory=(args.output or ROOT/"build/variant-types"/uuid.uuid4().hex).resolve();report=verify.run_gates(directory,args.timeout,gates=(verify.Gate("variant-types",run,tools=("cc",)),),complete_acceptance=False)
    finally:
        if previous is None:os.environ.pop("CC",None)
        else:os.environ["CC"]=previous
    print("Union declaration layouts",report["status"],"(not active-member body verification)");return {"passed":0,"failed":1,"incomplete":2}[report["status"]]

if __name__=="__main__":raise SystemExit(main())
