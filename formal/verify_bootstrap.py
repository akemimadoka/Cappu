"""Cross-check a bounded source projection against the existing Coq P1 checker.

The fixture manifest supplies expected decisions independently of both checkers.
Generated target typing lemmas do not prove source-to-target preservation.
"""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from verify import AssumptionFailure, audit_modules, coq_environment


ROOT = Path(__file__).resolve().parent.parent
MANIFEST = ROOT / "formal" / "bootstrap-cases.json"
CALL_MANIFEST = ROOT / "formal" / "call-cases.json"

class VerificationError(RuntimeError):
    def __init__(self, kind, message):
        super().__init__(message)
        self.kind = kind


def checked(args, *, cwd=ROOT, env=None):
    return subprocess.run(
        [str(arg) for arg in args], cwd=cwd, env=env,
        text=True, encoding="utf-8", errors="replace",
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=True,
    ).stdout


def proof(expected):
    literal = "true" if expected else "false"
    result = (
        f"\nExample cappu_expected_decision : cappu_all_checked = {literal}.\n"
        "Proof. vm_compute. reflexivity. Qed.\n"
    )
    if expected:
        result += (
            "Example cappu_generated_typing : Forall projected_typed cappu_functions.\n"
            "Proof. apply (proj1 (check_bundle_spec cappu_functions)).\n"
            "  exact cappu_expected_decision. Qed.\n"
            "Print Assumptions cappu_expected_decision.\n"
            "Print Assumptions cappu_generated_typing.\n"
        )
    else:
        result += (
            "Example cappu_generated_rejection : ~ Forall projected_typed cappu_functions.\n"
            "Proof. intro H.\n"
            "  apply (proj2 (check_bundle_spec cappu_functions)) in H.\n"
            "  change (cappu_all_checked = true) in H.\n"
            "  rewrite cappu_expected_decision in H. discriminate. Qed.\n"
            "Print Assumptions cappu_expected_decision.\n"
            "Print Assumptions cappu_generated_rejection.\n"
        )
    return result


def call_proof(expected, signatures=None, routes=None, core=None):
    literal = "true" if expected else "false"
    result = (
        "From ResourceCore Require Import Safety CallSimulation.\n"
        "Import ResourceCore.CallSimulation.CallSimulation.\n"
        f"\nExample cappu_call_expected_decision : cappu_calls_checked = {literal}.\n"
        "Proof. vm_compute. reflexivity. Qed.\n"
        "Print Assumptions cappu_call_expected_decision.\n"
    )
    for label, decision, expression in [
        ("signatures", signatures, "forallb check_signature (map declared_signature cappu_call_program)"),
        ("routes", routes, "check_source_routes cappu_call_program cappu_route_counts"),
        ("core", core, "check_program cappu_call_program"),
    ]:
        if decision is not None:
            literal = "true" if decision else "false"
            result += (
                f"Example cappu_{label}_expected : {expression} = {literal}.\n"
                "Proof. vm_compute. reflexivity. Qed.\n"
                f"Print Assumptions cappu_{label}_expected.\n"
            )
    if expected:
        result += (
            "Lemma cappu_call_core_checked : check_program cappu_call_program = true.\n"
            "Proof. pose proof cappu_call_expected_decision as H.\n"
            "  unfold cappu_calls_checked in H. apply andb_true_iff in H. exact (proj1 H). Qed.\n"
            "Print Assumptions cappu_call_core_checked.\n"
            "Theorem cappu_call_modules : table_implements\n"
            "  (program_signatures cappu_call_program) (program_bodies cappu_call_program).\n"
            "Proof. apply checked_program_implements. exact cappu_call_core_checked. Qed.\n"
            "Theorem cappu_call_total : table_total\n"
            "  (program_signatures cappu_call_program) (program_bodies cappu_call_program).\n"
            "Proof. apply checked_program_total. exact cappu_call_core_checked. Qed.\n"
            "Print Assumptions cappu_call_modules.\n"
            "Print Assumptions cappu_call_total.\n"
            "Theorem cappu_call_p1_simulation : forall cap, simulation_table cap\n"
            "  (program_signatures cappu_call_program) (program_bodies cappu_call_program)\n"
            "  (lower_program cappu_call_program cap).\n"
            "Proof. intro cap. apply checked_program_simulation.\n"
            "  exact cappu_call_core_checked. Qed.\n"
            "Theorem cappu_call_p1_checked : forall function s cap,\n"
            "  program_signatures cappu_call_program function = Some s ->\n"
            "  check (result_type cap s) [project_type cap (entry_caps s)]\n"
            "    (lower_program cappu_call_program cap function Return) = true.\n"
            "Proof. intros. eapply compiled_function_checked;\n"
            "  eauto using cappu_call_core_checked. Qed.\n"
            "Theorem cappu_call_p1_returns : forall function s input,\n"
            "  program_signatures cappu_call_program function = Some s -> accepts s input ->\n"
            "  exists output spent, program_bodies cappu_call_program function input output spent /\\\n"
            "    forall cap l, reaches\n"
            "      (Running (lower_program cappu_call_program cap function Return) [project_owned cap input] l)\n"
            "      (Returned (project_result cap output) (extend_log cap spent l)).\n"
            "Proof. intros. eapply checked_program_returns;\n"
            "  eauto using cappu_call_core_checked. Qed.\n"
            "Print Assumptions cappu_call_p1_simulation.\n"
            "Print Assumptions cappu_call_p1_checked.\n"
            "Print Assumptions cappu_call_p1_returns.\n"
        )
    else:
        result += (
            "Example cappu_call_rejected : cappu_calls_checked <> true.\n"
            "Proof.\n"
            "  rewrite cappu_call_expected_decision. discriminate. Qed.\n"
            "Print Assumptions cappu_call_rejected.\n"
        )
        if core is False:
            result += (
                "Example cappu_call_core_rejected : check_program cappu_call_program <> true.\n"
                "Proof. rewrite cappu_core_expected. discriminate. Qed.\n"
                "Print Assumptions cappu_call_core_rejected.\n"
            )
    return result


def verify_call_profile(binary, build, mapping, env, modules):
    """R06 source-call checking, separate from the legacy target projection."""
    cases = json.loads(CALL_MANIFEST.read_text(encoding="utf-8"))["cases"]
    if len({case["name"] for case in cases}) != len(cases):
        raise RuntimeError("duplicate call-profile fixture names")
    projected = unsupported = 0
    for index, case in enumerate(cases):
        source = (ROOT / case["source"]).resolve()
        if not source.is_relative_to(ROOT) or not source.is_file():
            raise RuntimeError(f"invalid call fixture path: {source}")
        expected = case["frontend"]
        if not isinstance(expected, bool):
            raise RuntimeError("call frontend decision must be a boolean")
        if any(key in case and not isinstance(case[key], bool)
               for key in ("signatures_valid", "routes_valid", "core_valid")):
            raise RuntimeError("call signature and route decisions must be booleans")
        frontend = subprocess.run([str(binary), "check", str(source)], cwd=ROOT,
                                  text=True, encoding="utf-8", capture_output=True)
        if frontend.returncode != (0 if expected else 1):
            raise VerificationError("decision_mismatch",
                f"calls/{case['name']}: unexpected frontend result\n{frontend.stdout}{frontend.stderr}")
        args = [str(binary), "emit-coq-calls", str(source)]
        for name, op in sorted(case["bindings"].items()):
            args.extend(["--bind", f"{name}={op}"])
        exported = subprocess.run(args, cwd=ROOT, text=True, encoding="utf-8", capture_output=True)
        if not case.get("projectable", True):
            if exported.returncode != 2 or "E0002" not in exported.stderr or exported.stdout:
                raise VerificationError("profile_mismatch",
                    f"calls/{case['name']}: expected unsupported\n{exported.stderr}")
            unsupported += 1
            print(f"calls/{case['name']}: profile=unsupported", flush=True)
            continue
        if exported.returncode != 0:
            raise VerificationError("profile_mismatch",
                f"calls/{case['name']}: export failed\n{exported.stderr}")
        module = f"SourceCallCase{index}"
        target = build / "theories" / f"{module}.v"
        target.write_text(exported.stdout + call_proof(expected, case.get("signatures_valid"),
                          case.get("routes_valid"), case.get("core_valid")),
                          encoding="utf-8", newline="\n")
        assumptions = checked(["coqc", "-q", *mapping, target.relative_to(build)], cwd=build, env=env)
        if assumptions.count("Closed under the global context") < (6 if expected else 2):
            raise VerificationError("proof_failure", f"calls/{case['name']}: missing closed lemmas")
        modules.append(f"ResourceCore.{module}")
        projected += 1
        print(f"calls/{case['name']}: frontend={expected}, Coq={expected}, source-call lemmas closed", flush=True)
    return projected, unsupported


def verify(binary=None, selected=()):
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    cases = manifest["cases"]
    names = [case["name"] for case in cases]
    if len(set(names)) != len(names):
        raise RuntimeError("duplicate fixture names")
    if set(selected) - set(names):
        raise RuntimeError(f"unknown cases: {sorted(set(selected) - set(names))}")
    if selected:
        cases = [case for case in cases if case["name"] in selected]
    if binary is None:
        checked(["cargo", "build", "--offline", "--bin", "cappu"])
        binary = ROOT / "build" / "stage0" / "debug" / ("cappu.exe" if os.name == "nt" else "cappu")
    binary = Path(binary).resolve()
    if not binary.is_file():
        raise RuntimeError(f"missing Cappu binary: {binary}")
    with tempfile.TemporaryDirectory(prefix="cappu-coq-") as directory:
        build = Path(directory)
        env = coq_environment(build)
        (build / "theories").mkdir()
        mapping = ["-Q", "theories", "ResourceCore"]
        core = ["Calculus", "Typing", "BootstrapBridge", "Machine", "Safety",
                "CallContracts", "CallSimulation"]
        for name in core:
            source = ROOT / "formal" / "coq" / "theories" / f"{name}.v"
            target = build / "theories" / source.name
            shutil.copyfile(source, target)
            checked(["coqc", "-q", *mapping, target.relative_to(build)], cwd=build, env=env)
        modules = [f"ResourceCore.{name}" for name in core]
        projected = unsupported = 0
        for index, case in enumerate(cases):
            source = (ROOT / case["source"]).resolve()
            if not source.is_relative_to(ROOT) or not source.is_file():
                raise RuntimeError(f"invalid fixture path: {source}")
            expected = case["frontend"]
            if not isinstance(expected, bool):
                raise RuntimeError("fixture frontend decision must be a boolean")
            frontend = subprocess.run(
                [str(binary), "check", str(source)], cwd=ROOT,
                text=True, encoding="utf-8", capture_output=True,
            )
            wanted = 0 if expected else 1
            if frontend.returncode != wanted:
                raise VerificationError("decision_mismatch",
                    f"{case['name']}: expected frontend exit {wanted}, got {frontend.returncode}\n"
                    f"{frontend.stdout}{frontend.stderr}"
                )
            bindings = case.get("bindings", manifest["default_bindings"])
            args = [binary, "emit-coq", source]
            for name, operation in sorted(bindings.items()):
                args.extend(["--bind", f"{name}={operation}"])
            exported = subprocess.run(
                [str(arg) for arg in args], cwd=ROOT,
                text=True, encoding="utf-8", capture_output=True,
            )
            if not case.get("projectable", True):
                if exported.returncode != 2 or "E0002" not in exported.stderr or exported.stdout:
                    raise VerificationError("profile_mismatch", f"{case['name']}: expected an explicit unsupported-profile diagnostic\n{exported.stderr}")
                unsupported += 1
                print(f"{case['name']}: frontend={expected}, projection=unsupported", flush=True)
                continue
            if exported.returncode != 0:
                raise RuntimeError(f"{case['name']}: projection failed\n{exported.stderr}")
            module = f"BootstrapCase{index}"
            target = build / "theories" / f"{module}.v"
            target.write_text(exported.stdout + proof(expected), encoding="utf-8", newline="\n")
            assumptions = checked(["coqc", "-q", *mapping, target.relative_to(build)], cwd=build, env=env)
            if assumptions.count("Closed under the global context") < 2:
                raise RuntimeError(f"{case['name']}: expected closed target lemmas\n{assumptions}")
            modules.append(f"ResourceCore.{module}")
            projected += 1
            print(f"{case['name']}: frontend={expected}, Coq={expected}, target lemma closed", flush=True)
        calls = verify_call_profile(binary, build, mapping, env, modules) if not selected else None
        audit_modules(mapping, modules, cwd=build, env=env)
    print(f"{projected} source projections matched Coq; {unsupported} profile boundaries checked; coqchk passed.", flush=True)
    if calls is not None:
        print(f"{calls[0]} source-call cases matched Coq; {calls[1]} call-profile boundaries checked; modular source-body theorems passed.", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cappu", type=Path, help="use an already built Cappu binary")
    parser.add_argument("--case", action="append", default=[], help="select a named fixture (repeatable)")
    args = parser.parse_args()
    try:
        verify(args.cappu, args.case)
    except AssumptionFailure as error:
        raise SystemExit(f"verification[proof_failure]: {error}") from error
    except subprocess.CalledProcessError as error:
        print(error.stdout, end="")
        kind = "proof_failure" if str(error.cmd[0]) in {"coqc", "coqchk"} else "command_failure"
        raise SystemExit(f"verification[{kind}]: command failed: {error.cmd}")
    except VerificationError as error:
        raise SystemExit(f"verification[{error.kind}]: {error}")
    except OSError as error:
        raise SystemExit(f"verification[tool_or_io_failure]: {error}")
    except (RuntimeError, ValueError) as error:
        raise SystemExit(f"verification[profile_or_configuration_failure]: {error}")


if __name__ == "__main__":
    main()
