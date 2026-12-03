"""Check raw aggregate signature exports against fixed Coq structure/decision oracles.

This checks signatures, not function-body correctness or translation preservation.
Standalone runs are scoped evidence; full acceptance calls accept via the registry.
"""
import argparse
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

import verify
from formal.verify import AssumptionFailure, coq_environment, require_closed_context

MANIFEST = ROOT / "formal/aggregate-cases.json"
FRONTEND_EXITS = {"accepted": 0, "invalid": 1, "unsupported": 2}


def manifest_error(message):
    raise verify.Failure("manifest_error", message)


def natural(value):
    if type(value) is not int or value < 0:
        manifest_error(f"expected a nonnegative integer, got {value!r}")
    return str(value)


def coq_list(values):
    return "[" + ";".join(values) + "]"


def render_signature(signature):
    if not isinstance(signature, dict) or set(signature) != {"inputs", "outputs", "routes", "consumed"}:
        manifest_error("signature needs inputs, outputs, routes and consumed")
    if any(not isinstance(value, list) for value in signature.values()):
        manifest_error("signature components must be lists")

    def caps(values):
        if not isinstance(values, list):
            manifest_error("capabilities must be a list")
        return coq_list(natural(c) for c in values)

    def slot(value):
        if not isinstance(value, dict) or set(value) != {"class", "caps", "optional"}:
            manifest_error("leaf needs class, caps and optional")
        if type(value["optional"]) is not bool:
            manifest_error("leaf optionality must be boolean")
        return f"(LeafSlot {natural(value['class'])} {caps(value['caps'])} {str(value['optional']).lower()})"

    def edge(value, consumption=False):
        if not isinstance(value, list) or len(value) != 2:
            manifest_error("route/consumption must be a pair")
        second = caps(value[1]) if consumption else natural(value[1])
        return f"({natural(value[0])},{second})"

    components = [coq_list(slot(v) for v in signature["inputs"]),
                  coq_list(slot(v) for v in signature["outputs"]),
                  coq_list(edge(v) for v in signature["routes"]),
                  coq_list(edge(v, True) for v in signature["consumed"])]
    return "(AggSignature " + " ".join(components) + ")"


def fixtures(path=MANIFEST):
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("schema") != 1 or data.get("scope") != "aggregate-signatures":
        manifest_error("unknown aggregate manifest schema or scope")
    cases = data.get("cases")
    if not isinstance(cases, list) or not cases:
        manifest_error("aggregate fixtures must not be empty")
    names, decisions = set(), set()
    body_boundary = unsupported = False
    for case in cases:
        if not isinstance(case, dict):
            manifest_error("fixture must be an object")
        name = case.get("name")
        if not isinstance(name, str) or not re.fullmatch(r"[a-z][a-z0-9_]*", name) or name in names:
            manifest_error(f"invalid or duplicate aggregate fixture name: {name!r}")
        names.add(name)
        if case.get("frontend") not in FRONTEND_EXITS or type(case.get("projectable")) is not bool:
            manifest_error(f"{name}: explicit frontend and projection decisions required")
        source = case.get("source")
        if not isinstance(source, str) or Path(source).is_absolute():
            manifest_error(f"{name}: source must be a repository-relative path")
        source = (ROOT / source).resolve()
        if not source.is_relative_to(ROOT) or not source.is_file():
            manifest_error(f"{name}: missing or escaping source path")
        if case["projectable"]:
            if type(case.get("signature_valid")) is not bool or not isinstance(case.get("signatures"), list):
                manifest_error(f"{name}: explicit signature structure and boolean verdict required")
            for signature in case["signatures"]:
                render_signature(signature)
            decisions.add(case["signature_valid"])
            body_boundary |= case["signature_valid"] and case["frontend"] == "invalid"
        else:
            if "signature_valid" in case or "signatures" in case:
                manifest_error(f"{name}: unsupported scope has no Coq verdict")
            unsupported = True
    if decisions != {True, False} or not body_boundary or not unsupported:
        manifest_error("corpus needs valid/invalid signatures, body-proof boundary and unsupported scope")
    return cases


def proof(case):
    signatures = coq_list(render_signature(s) for s in case["signatures"])
    literal = str(case["signature_valid"]).lower()
    result = f"""
Example cappu_expected_shapes : cappu_agg_signatures = {signatures}.
Proof. vm_compute. reflexivity. Qed.
Example cappu_expected_signature_decision : cappu_agg_checked = {literal}.
Proof. vm_compute. reflexivity. Qed.
"""
    if case["signature_valid"]:
        result += """
Theorem cappu_signatures_valid : Forall valid_agg_signature cappu_agg_signatures.
Proof.
  rewrite Forall_forall. intros s Hin.
  apply (proj1 (check_agg_signature_spec s)).
  pose proof cappu_expected_signature_decision as H.
  unfold cappu_agg_checked in H. rewrite forallb_forall in H.
  exact (H s Hin).
Qed.
Print Assumptions cappu_signatures_valid.
"""
    else:
        result += """
Theorem cappu_signatures_rejected : ~ Forall valid_agg_signature cappu_agg_signatures.
Proof.
  intro Hall.
  assert (H : cappu_agg_checked = true).
  { unfold cappu_agg_checked. rewrite forallb_forall. intros s Hin.
    apply (proj2 (check_agg_signature_spec s)).
    rewrite Forall_forall in Hall. exact (Hall s Hin). }
  rewrite cappu_expected_signature_decision in H. discriminate.
Qed.
Print Assumptions cappu_signatures_rejected.
"""
    return result + "Print Assumptions cappu_expected_shapes.\nPrint Assumptions cappu_expected_signature_decision.\n"


def accept(recorder, binary):
    cases = fixtures()
    build = recorder.directory / "coq-aggregate"
    theories = build / "theories"
    theories.mkdir(parents=True, exist_ok=False)
    mapping = ["-Q", "theories", "ResourceCore"]
    env = coq_environment(build)
    modules, models, results = [], {}, []
    for name in ("CallContracts", "CallAggregateContracts"):
        source = ROOT / "formal/coq/theories" / f"{name}.v"
        target = theories / source.name
        shutil.copyfile(source, target)
        models[name] = verify.digest(source)
        recorder.run(["coqc", "-q", *mapping, target.relative_to(build)],
                     cwd=build, env=env, kind="proof_failure")
        modules.append(f"ResourceCore.{name}")
    try:
        for index, case in enumerate(cases):
            source = (ROOT / case["source"]).resolve()
            item = {"name": case["name"], "source": case["source"],
                    "source_sha256": verify.digest(source), "frontend": case["frontend"],
                    "projectable": case["projectable"]}
            recorder.run([binary, "check", source], expected=FRONTEND_EXITS[case["frontend"]],
                         kind="decision_mismatch")
            output = recorder.run([binary, "emit-coq-aggregates", source],
                                  expected=0 if case["projectable"] else 2, kind="profile_mismatch",
                                  separate_stderr=True)
            stderr = (recorder.directory / recorder.commands[-1]["stderr_log"]).read_text(encoding="utf-8")
            if not case["projectable"]:
                if output or "E0002" not in stderr:
                    raise verify.Failure("profile_mismatch", f"{case['name']}: missing clean unsupported diagnostic")
            else:
                if stderr:
                    raise verify.Failure("profile_mismatch", f"{case['name']}: unexpected export diagnostic")
                module = f"AggregateCase{index}"
                target = theories / f"{module}.v"
                target.write_text(output + proof(case), encoding="utf-8", newline="\n")
                assumptions = recorder.run(["coqc", "-q", *mapping, target.relative_to(build)],
                                           cwd=build, env=env, kind="proof_failure")
                if assumptions.count("Closed under the global context") < 3:
                    raise verify.Failure("proof_failure", f"{case['name']}: missing closed signature lemmas")
                modules.append(f"ResourceCore.{module}")
                item.update(signature_valid=case["signature_valid"], coq=target.relative_to(recorder.directory).as_posix(),
                            coq_sha256=verify.digest(target), vo_sha256=verify.digest(target.with_suffix(".vo")))
            item["status"] = "passed"
            results.append(item)
            print(f"aggregate/{case['name']}: frontend={case['frontend']}, signature="
                  f"{case.get('signature_valid', 'unsupported')}", flush=True)
        audit = recorder.run(["coqchk", "-silent", "-o", *mapping, *modules],
                             cwd=build, env=env, kind="proof_failure")
        require_closed_context(audit)
    except AssumptionFailure as error:
        raise verify.Failure("proof_failure", str(error)) from error
    finally:
        (build / "cases.json").write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    return {"scope": "aggregate-signatures", "manifest_sha256": verify.digest(MANIFEST),
            "models": models, "cases": results, "audit": "closed"}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cappu", type=Path, help="existing stage 0 binary; otherwise build debug")
    parser.add_argument("--output", type=Path, help="new evidence directory")
    parser.add_argument("--timeout", type=float, default=600)
    args = parser.parse_args(argv)
    if args.timeout <= 0:
        parser.error("--timeout must be positive")
    def run(ctx):
        binary = args.cappu
        if binary is None:
            ctx.recorder.run(["cargo", "build", "--offline", "--bin", "cappu"])
            binary = ROOT / "build/stage0/debug" / ("cappu.exe" if os.name == "nt" else "cappu")
        ctx.report["aggregate_calls"] = accept(ctx.recorder, binary.resolve())
    gate = verify.Gate("coq-aggregate", run, tools=("coqc", "coqchk") + (() if args.cappu else ("cargo", "rustc")))
    directory = args.output or ROOT / "build/verification" / uuid.uuid4().hex
    try:
        report = verify.run_gates(directory.resolve(), args.timeout, gates=(gate,), complete_acceptance=False)
    except (OSError, ValueError) as error:
        print(f"verification[incomplete]: {error}", file=sys.stderr)
        return 2
    print(f"Aggregate signature check {report['status']} (scoped): {directory.resolve() / 'report.json'}")
    return {"passed": 0, "failed": 1, "incomplete": 2}[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
