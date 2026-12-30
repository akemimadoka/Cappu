"""Verify F0 A5.3 multi-file checking, J2 build orchestration, real C11 compilation, and artifact preservation."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import uuid

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler import f0_build
from compiler.verify_lexer import COMPILER_MANIFEST, LexerFailure, all_manifests, QUERY_BUILD

DRIVER_MANIFEST = ROOT / "compiler" / "build-driver" / "cappu.toml"
FIXTURES = COMPILER_MANIFEST.parent / "fixtures" / "multifile-build" / "cases.json"
REQUIRED = {f"C{i}" for i in range(1350, 1392)}
ENVELOPE_KEYS = frozenset({
    "status",
    "value",
    "issued",
    "consumed",
    "capabilities_consumed",
    "choices_used",
})
OUTCOME_KEYS = frozenset({
    "stage",
    "ok",
    "code",
    "reason",
    "line",
    "column",
    "modules",
    "functions",
    "interfaces",
})
SENTINEL_EXE = b"CAPPU-SENTINEL-OLD-EXECUTABLE-BYTES-v1\n"
SENTINEL_C = b"/* CAPPU-SENTINEL-OLD-C-BYTES-v1 */\n"


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def digest_bytes(data):
    return hashlib.sha256(data).hexdigest()


def _strict_int(value):
    return type(value) is int


def _loads_strict_json(text):
    def hook(pairs):
        obj = {}
        for k, v in pairs:
            if k in obj:
                raise LexerFailure("outcome_mismatch", f"duplicate JSON key: {k!r}")
            obj[k] = v
        return obj

    return json.loads(text, object_pairs_hook=hook)


def _check_driver_envelope(env, context):
    if (
        not isinstance(env, dict)
        or set(env.keys()) != ENVELOPE_KEYS
        or env.get("status") != "returned"
        or env.get("issued") != []
        or env.get("consumed") != []
        or env.get("capabilities_consumed") != []
        or not _strict_int(env.get("choices_used"))
        or env.get("choices_used") != 0
    ):
        raise LexerFailure("outcome_mismatch", f"{context}: unexpected build-driver envelope: {env!r}")
    val = env.get("value")
    if not isinstance(val, dict) or set(val.keys()) != OUTCOME_KEYS:
        raise LexerFailure("outcome_mismatch", f"{context}: unexpected DriverOutcome keys: {val!r}")
    if type(val["ok"]) is not bool:
        raise LexerFailure("outcome_mismatch", f"{context}: DriverOutcome.ok must be bool")
    for field in ("stage", "code", "reason", "line", "column", "modules", "functions", "interfaces"):
        if not _strict_int(val[field]) or val[field] < 0:
            raise LexerFailure("outcome_mismatch", f"{context}: DriverOutcome.{field} must be non-negative int")
    if val["stage"] != 0:
        raise LexerFailure("outcome_mismatch", f"{context}: DriverOutcome.stage != 0: {val!r}")
    return val


def fixtures():
    data = json.loads(FIXTURES.read_text(encoding="utf-8"))
    if (
        not isinstance(data, dict)
        or data.get("schema") != 1
        or data.get("component") != "multifile-build"
        or data.get("status") != "active"
        or not isinstance(data.get("cases"), list)
    ):
        raise LexerFailure("manifest_error", "multifile-build gate requires an active schema-1 manifest")
    cases = data["cases"]
    ids = [c["id"] for c in cases]
    if len(set(ids)) != len(ids) or not REQUIRED <= set(ids):
        raise LexerFailure("manifest_error", "missing or repeated multifile-build fixture cases")
    for c in cases:
        if not re.fullmatch(r"C13[5-9][0-9]", c["id"]):
            raise LexerFailure("manifest_error", f"multifile-build case ID outside C1350-C1399: {c['id']}")
    other_ids = set()
    for _, other_path in all_manifests().items():
        if other_path.resolve() == FIXTURES.resolve():
            continue
        other_data = json.loads(other_path.read_text(encoding="utf-8"))
        for other_case in other_data.get("cases", []):
            if isinstance(other_case, dict) and isinstance(other_case.get("id"), str):
                other_ids.add(other_case["id"])
    for extra in ("module-graph/cases.json", "interfaces/cases.json"):
        p = COMPILER_MANIFEST.parent / "fixtures" / extra
        if p.is_file():
            for c in json.loads(p.read_text(encoding="utf-8")).get("cases", []):
                if isinstance(c, dict) and isinstance(c.get("id"), str):
                    other_ids.add(c["id"])
    overlap = set(ids) & other_ids
    if overlap:
        raise LexerFailure("manifest_error", f"multifile-build case IDs collide with other fixtures: {sorted(overlap)}")
    return cases


def materialize_case(base_dir, case):
    for rel, content in case["files"].items():
        path = base_dir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8", newline="\n")
    return base_dir / case["manifest"]


def accept(recorder, binary, cc):
    recorder.run([binary, "check", DRIVER_MANIFEST], kind="decision_mismatch")
    root = recorder.directory / "f0-multifile-build"
    root.mkdir()
    suffix = ".exe" if os.name == "nt" else ""
    driver_artifact = root / ("build-driver" + suffix)
    recorder.run([binary, "build", DRIVER_MANIFEST, "-o", driver_artifact, "--cc", cc, *QUERY_BUILD], kind="native_build_failure")
    standalone_driver_dir = root / "driver-standalone"
    standalone_driver_dir.mkdir()
    driver_exe = standalone_driver_dir / driver_artifact.name
    shutil.copy2(driver_artifact, driver_exe)

    interfaces_by_case = {}
    records = []

    for case in fixtures():
        cid = case["id"]
        expected = case["expected"]
        case_dir = root / cid
        proj_dir = case_dir / "project"
        out_dir = case_dir / "out"
        art_dir = case_dir / "artifacts"
        proj_dir.mkdir(parents=True)
        out_dir.mkdir()
        manifest_path = materialize_case(proj_dir, case)

        target_exe = out_dir / ("app" + suffix)
        target_c = target_exe.with_suffix(".c")
        if case.get("artifacts_dir_is_project"):
            art_dir = proj_dir
        use_cc = case.get("cc_override", cc)
        extra_cc_args = tuple(case.get("cc_args", ()))

        if case.get("artifacts_dir_is_project"):
            src_snapshots = {
                rel: (proj_dir / rel).read_bytes()
                for rel in case["files"]
            }
            if case.get("preserve_existing"):
                target_exe.write_bytes(SENTINEL_EXE)
                target_c.write_bytes(SENTINEL_C)
            res = f0_build.build_project(
                manifest_path,
                target_exe,
                build_driver_exe=driver_exe,
                cc=use_cc,
                cc_args=extra_cc_args,
                emit_c_path=target_c,
                artifacts_dir=art_dir,
            )
            if res["status"] != "error" or res["category"] != expected["category"] or res["exit_code"] != expected["exit_code"]:
                raise LexerFailure("outcome_mismatch", f"{cid}: expected {expected}, observed {res}")
            for rel, before_bytes in src_snapshots.items():
                if (proj_dir / rel).read_bytes() != before_bytes:
                    raise LexerFailure("outcome_mismatch", f"{cid}: project input {rel} modified on artifact alias rejection")
            if case.get("preserve_existing"):
                if target_exe.read_bytes() != SENTINEL_EXE or target_c.read_bytes() != SENTINEL_C:
                    raise LexerFailure("outcome_mismatch", f"{cid}: pre-existing .c or exe modified on artifact alias rejection")
            records.append({"id": cid, "name": case["name"], "status": "passed", "category": res["category"]})
            continue

        if case.get("hardlink_output_to"):
            src_target = proj_dir / case["hardlink_output_to"]
            src_before = src_target.read_bytes()
            os.link(src_target, target_exe)
            res = f0_build.build_project(
                manifest_path,
                target_exe,
                build_driver_exe=driver_exe,
                cc=use_cc,
                cc_args=extra_cc_args,
                emit_c_path=target_c,
                artifacts_dir=art_dir,
            )
            if res["status"] != "error" or res["category"] != expected["category"] or res["exit_code"] != expected["exit_code"]:
                raise LexerFailure("outcome_mismatch", f"{cid}: expected {expected}, observed {res}")
            if src_target.read_bytes() != src_before or target_c.exists():
                raise LexerFailure("outcome_mismatch", f"{cid}: aliased source or .c modified on alias rejection")
            records.append({"id": cid, "name": case["name"], "status": "passed", "category": res["category"]})
            continue

        if expected["status"] == "ok":
            # 1. Stage 0 independent reference run
            s0_raw = recorder.run(
                [binary, "run", manifest_path],
                expected=expected["runtime_exit"],
                kind="execution_failure",
            )
            s0_out = None if expected.get("runtime_trap") else _loads_strict_json(s0_raw)

            # 2. F0 real multi-file build (Cappu check + .cappui/.cappui.check + C11 emit + external CC)
            res = f0_build.build_project(
                manifest_path,
                target_exe,
                build_driver_exe=driver_exe,
                cc=use_cc,
                cc_args=extra_cc_args,
                emit_c_path=target_c,
                artifacts_dir=art_dir,
            )
            if res["status"] != "ok" or res["exit_code"] != 0:
                raise LexerFailure("native_build_failure", f"{cid}: F0 build failed: {res}")
            val = _check_driver_envelope(res["driver_outcome"], cid)
            if not val["ok"] or val["code"] != 0 or val["modules"] != len(res["modules"]) or val["interfaces"] != len(res["modules"]):
                raise LexerFailure("outcome_mismatch", f"{cid}: unexpected DriverOutcome {val}")

            # Ensure no leftover staging directories exist in out_dir
            stray = [p.name for p in out_dir.iterdir() if p.name.startswith(".cappu-stage-")]
            if stray:
                raise LexerFailure("outcome_mismatch", f"{cid}: leftover staging directories: {stray}")

            # 3. Copy built binary to isolated directory and run with PATH=""
            run_dir = case_dir / "standalone-run"
            run_dir.mkdir()
            copied_app = run_dir / target_exe.name
            shutil.copy2(target_exe, copied_app)
            runtime_timeout = case.get("runtime_timeout")

            def _run_native(exe_path, label):
                if runtime_timeout is not None:
                    try:
                        proc = subprocess.run(
                            [str(exe_path)],
                            cwd=str(run_dir),
                            env={**os.environ, "PATH": ""},
                            capture_output=True,
                            text=True,
                            timeout=runtime_timeout,
                        )
                    except subprocess.TimeoutExpired as exc:
                        raise LexerFailure(
                            "execution_failure",
                            f"{cid} ({label}): timed out after {runtime_timeout}s",
                        ) from exc
                    if proc.returncode != expected["runtime_exit"]:
                        raise LexerFailure(
                            "execution_failure",
                            f"{cid} ({label}): expected exit {expected['runtime_exit']}, got {proc.returncode}: stdout={proc.stdout!r} stderr={proc.stderr!r}",
                        )
                    return proc.stdout
                return recorder.run(
                    [exe_path],
                    expected=expected["runtime_exit"],
                    kind="execution_failure",
                    cwd=run_dir,
                    env={**os.environ, "PATH": ""},
                )

            def _check_app_out(stdout_text, label):
                out_obj = _loads_strict_json(stdout_text)
                if expected.get("runtime_trap"):
                    if "error[E40" not in s0_raw or out_obj.get("status") != "trap":
                        raise LexerFailure("outcome_mismatch", f"{cid} ({label}): expected trap, stage0={s0_raw!r}, f0={out_obj}")
                else:
                    if (
                        s0_out.get("status") != "returned"
                        or out_obj.get("status") != "returned"
                        or s0_out.get("value") != expected["runtime_value"]
                        or out_obj.get("value") != expected["runtime_value"]
                        or type(out_obj.get("value")) is not type(expected["runtime_value"])
                    ):
                        raise LexerFailure(
                            "outcome_mismatch",
                            f"{cid} ({label}): runtime value mismatch: expected={expected['runtime_value']!r}, stage0={s0_out}, f0={out_obj}",
                        )
                return out_obj

            app_stdout = _run_native(copied_app, "default")
            app_out = _check_app_out(app_stdout, "default")

            for opt in case.get("check_opt_levels", []):
                opt_tag = re.sub(r"[^A-Za-z0-9]+", "", opt)
                opt_exe = run_dir / f"app_{opt_tag}{target_exe.suffix}"
                recorder.run(
                    [use_cc, "-std=c11", "-Wall", "-Wextra", "-Wno-unused-function", "-Werror", "-pedantic", opt, str(target_c), "-o", str(opt_exe)],
                    expected=0,
                    kind="native_build_failure",
                )
                opt_stdout = _run_native(opt_exe, opt)
                _check_app_out(opt_stdout, opt)

            mod_map = {m["id"]: m for m in res["published_interfaces"]}
            seen_ui_paths = set()
            seen_chk_paths = set()
            for mod_id, entry in mod_map.items():
                ui_path = Path(entry["cappui"]).resolve(strict=True)
                chk_path = Path(entry["check"]).resolve(strict=True)
                if ui_path in seen_ui_paths or chk_path in seen_chk_paths:
                    raise LexerFailure("outcome_mismatch", f"{cid}: duplicate published interface path for {mod_id}")
                seen_ui_paths.add(ui_path)
                seen_chk_paths.add(chk_path)
                ui_lines = ui_path.read_text(encoding="utf-8").splitlines()
                if not ui_lines:
                    raise LexerFailure("outcome_mismatch", f"{cid}: empty .cappui for {mod_id}")
                ui_header = _loads_strict_json(ui_lines[0])
                chk_obj = _loads_strict_json(chk_path.read_text(encoding="utf-8"))
                if (
                    ui_header.get("module") != mod_id
                    or chk_obj.get("module") != mod_id
                    or chk_obj.get("interface_sha256") != entry["interface_sha256"]
                    or chk_obj.get("source_sha256") != entry["source_sha256"]
                    or digest(ui_path) != entry["interface_sha256"]
                ):
                    raise LexerFailure(
                        "outcome_mismatch",
                        f"{cid}: published artifact identity/hash mismatch for {mod_id}",
                    )
            expected_modules = case.get("expected_modules")
            if expected_modules is not None and set(mod_map.keys()) != set(expected_modules):
                raise LexerFailure(
                    "outcome_mismatch",
                    f"{cid}: expected modules {sorted(expected_modules)}, got {sorted(mod_map.keys())}",
                )
            interfaces_by_case[cid] = mod_map

            same_dep = case.get("same_dep_interface_as")
            if same_dep is not None:
                peer_mod = interfaces_by_case[same_dep["case"]][same_dep["module"]]
                cur_mod = mod_map[same_dep["module"]]
                if (
                    cur_mod["interface_sha256"] != peer_mod["interface_sha256"]
                    or Path(cur_mod["cappui"]).read_bytes() != Path(peer_mod["cappui"]).read_bytes()
                    or cur_mod["source_sha256"] == peer_mod["source_sha256"]
                ):
                    raise LexerFailure("outcome_mismatch", f"{cid}: private body edit violated .cappui stability")

            records.append({
                "id": cid,
                "name": case["name"],
                "status": "passed",
                "c_sha256": res["c_sha256"],
                "exe_sha256": res["exe_sha256"],
                "runtime_exit": expected["runtime_exit"],
                "runtime_out": app_out,
            })
        else:
            # Optional Stage 0 differential check for frontend errors
            if "stage0_exit" in expected:
                recorder.run([binary, "check", manifest_path], expected=expected["stage0_exit"], kind="decision_mismatch")

            # First test clean target dir (frontend error must create zero outputs)
            if expected["category"] == "frontend_error":
                clean_dir = case_dir / "clean-out"
                clean_dir.mkdir()
                clean_exe = clean_dir / ("app" + suffix)
                clean_c = clean_exe.with_suffix(".c")
                clean_res = f0_build.build_project(
                    manifest_path,
                    clean_exe,
                    build_driver_exe=driver_exe,
                    cc=use_cc,
                    cc_args=extra_cc_args,
                    emit_c_path=clean_c,
                )
                if clean_res["status"] != "error" or clean_exe.exists() or clean_c.exists():
                    raise LexerFailure("outcome_mismatch", f"{cid}: frontend error created output in clean dir")

            # Seed pre-existing .c and executable to verify byte-for-byte failure preservation
            if case.get("preserve_existing"):
                target_exe.write_bytes(SENTINEL_EXE)
                target_c.write_bytes(SENTINEL_C)

            res = f0_build.build_project(
                manifest_path,
                target_exe,
                build_driver_exe=driver_exe,
                cc=use_cc,
                cc_args=extra_cc_args,
                emit_c_path=target_c,
                artifacts_dir=art_dir,
            )
            if (
                res["status"] != "error"
                or res["category"] != expected["category"]
                or res["exit_code"] != expected["exit_code"]
            ):
                raise LexerFailure("outcome_mismatch", f"{cid}: expected {expected}, observed {res}")
            if "code" in expected and res.get("code") != expected["code"]:
                raise LexerFailure("outcome_mismatch", f"{cid}: expected code {expected['code']}, observed {res}")
            if "driver_outcome" in res:
                val = _check_driver_envelope(res["driver_outcome"], cid)
                if val["ok"]:
                    raise LexerFailure("outcome_mismatch", f"{cid}: DriverOutcome.ok was True on error")
            if case.get("preserve_existing"):
                if target_exe.read_bytes() != SENTINEL_EXE or target_c.read_bytes() != SENTINEL_C:
                    raise LexerFailure("outcome_mismatch", f"{cid}: pre-existing .c or executable was modified on failure")
            stray = [p.name for p in out_dir.iterdir() if p.name.startswith(".cappu-stage-")]
            if stray:
                raise LexerFailure("outcome_mismatch", f"{cid}: leftover staging directories after failure: {stray}")

            records.append({
                "id": cid,
                "name": case["name"],
                "status": "passed",
                "category": res["category"],
                "exit_code": res["exit_code"],
                "preserved_existing": bool(case.get("preserve_existing")),
            })

    # A5/J2 Slice 1: aggregate project consumption directly reading frozen A6-01, A6-04, A6-05 priors
    # plus cross-module structural record equality, nominal class identity isolation, ZST/void fields, and E0002 boundaries.
    priors_path = COMPILER_MANIFEST.parent / "fixtures" / "project-priors" / "cases.json"
    priors_data = json.loads(priors_path.read_text(encoding="utf-8"))
    priors_by_id = {c["id"]: c for c in priors_data["cases"]}
    s1_cases = [
        {
            "id": "A6-01",
            "files": {
                "cappu.toml": priors_data["manifest"],
                "api.cappu": priors_data["providers"][priors_by_id["A6-01"]["provider"]],
                "main.cappu": priors_by_id["A6-01"]["main"],
            },
            "expected": {"status": "ok", "value": priors_by_id["A6-01"]["project_outcome"]},
        },
        {
            "id": "A6-04",
            "files": {
                "cappu.toml": priors_data["manifest"],
                "api.cappu": priors_data["providers"][priors_by_id["A6-04"]["provider"]],
                "main.cappu": priors_by_id["A6-04"]["main"],
            },
            "expected": {"status": "ok", "value": priors_by_id["A6-04"]["project_outcome"]},
        },
        {
            "id": "A6-05",
            "files": {
                "cappu.toml": priors_data["manifest"],
                "api.cappu": priors_data["providers"][priors_by_id["A6-05"]["provider"]],
                "main.cappu": priors_by_id["A6-05"]["main"],
            },
            "expected": {
                "status": "error",
                "category": "frontend_error",
                "exit_code": 1,
                "code": "E1012",
                "file": "main",
                "line": 5,
            },
        },
        {
            "id": "A6-02-s1-unsup",
            "files": {
                "cappu.toml": priors_data["manifest"],
                "api.cappu": priors_data["providers"][priors_by_id["A6-02"]["provider"]],
                "main.cappu": priors_by_id["A6-02"]["main"],
            },
            "expected": {"status": "error", "category": "unsupported_feature", "exit_code": 2, "code": "E0002"},
        },
        {
            "id": "A6-03-s1-unsup",
            "files": {
                "cappu.toml": priors_data["manifest"],
                "api.cappu": priors_data["providers"][priors_by_id["A6-03"]["provider"]],
                "main.cappu": priors_by_id["A6-03"]["main"],
            },
            "expected": {"status": "error", "category": "unsupported_feature", "exit_code": 2, "code": "E0002"},
        },
        {
            "id": "s1-structural-record-cross-mod",
            "files": {
                "cappu.toml": "[modules]\nmain = \"main.cappu\"\na = \"a.cappu\"\nb = \"b.cappu\"\n",
                "a.cappu": "pub type Pair = { x: i32, y: i32 };\npub fn make(x: i32, y: i32) -> Pair { return Pair { x: x, y: y }; }\n",
                "b.cappu": "pub type Pair = { x: i32, y: i32 };\npub fn total(p: Pair) -> i32 { return p.x + p.y; }\n",
                "main.cappu": "import root::a as a;\nimport root::b as b;\nfn main() -> i32 { let p = a::make(17, 25); return b::total(p); }\n",
            },
            "expected": {"status": "ok", "value": 42},
        },
        {
            "id": "s1-nominal-class-same-name-ok",
            "files": {
                "cappu.toml": "[modules]\nmain = \"main.cappu\"\na = \"a.cappu\"\nb = \"b.cappu\"\n",
                "a.cappu": "pub class Box { priv v: i32 }\npub fn make(n: i32) -> Box { return Box { v: n }; }\npub fn reveal(b: Box) -> i32 { return b.v; }\n",
                "b.cappu": "pub class Box { priv v: i32 }\npub fn make(n: i32) -> Box { return Box { v: n }; }\npub fn reveal(b: Box) -> i32 { return b.v; }\n",
                "main.cappu": "import root::a as a;\nimport root::b as b;\nfn main() -> i32 { return a::reveal(a::make(10)) + b::reveal(b::make(32)); }\n",
            },
            "expected": {"status": "ok", "value": 42},
        },
        {
            "id": "s1-nominal-class-mismatch-reject",
            "files": {
                "cappu.toml": "[modules]\nmain = \"main.cappu\"\na = \"a.cappu\"\nb = \"b.cappu\"\n",
                "a.cappu": "pub class Box { pub v: i32 }\npub fn make(n: i32) -> Box { return Box { v: n }; }\n",
                "b.cappu": "pub class Box { pub v: i32 }\npub fn reveal(b: Box) -> i32 { return b.v; }\n",
                "main.cappu": "import root::a as a;\nimport root::b as b;\nfn main() -> i32 { return b::reveal(a::make(10)); }\n",
            },
            "expected": {"status": "error", "category": "frontend_error", "exit_code": 1},
        },
        {
            "id": "s1-zst-and-nested-record",
            "files": {
                "cappu.toml": "[modules]\nmain = \"main.cappu\"\napi = \"api.cappu\"\n",
                "api.cappu": (
                    "pub type Empty = {};\n"
                    "pub type WithEmpty = { a: i32, e: Empty, b: i32 };\n"
                    "pub fn make_empty() -> Empty { return Empty {}; }\n"
                    "pub fn make_we(x: i32, y: i32) -> WithEmpty { return WithEmpty { a: x, e: make_empty(), b: y }; }\n"
                    "pub fn sum_we(e: Empty, w: WithEmpty) -> i32 { let _ = e; return w.a + w.b; }\n"
                ),
                "main.cappu": (
                    "import root::api as api;\n"
                    "fn main() -> i32 { let e = api::make_empty(); let w = api::make_we(17, 25); return api::sum_we(e, w); }\n"
                ),
            },
            "expected": {"status": "ok", "value": 42},
        },
        {
            "id": "s1-main-import-alias-reject",
            "files": {
                "cappu.toml": "[modules]\nmain = \"main.cappu\"\na = \"a.cappu\"\n",
                "a.cappu": "pub type X = { v: i32 };\npub fn go() -> i32 { return 3; }\n",
                "main.cappu": "import root::a::{go as main};\n",
            },
            "expected": {"status": "error", "category": "frontend_error", "exit_code": 1},
        },
        {
            "id": "s1-main-import-direct-reject",
            "files": {
                "cappu.toml": "[modules]\nmain = \"main.cappu\"\na = \"a.cappu\"\n",
                "a.cappu": "pub type X = { v: i32 };\npub fn main() -> i32 { return 3; }\n",
                "main.cappu": "import root::a::{main};\n",
            },
            "expected": {"status": "error", "category": "frontend_error", "exit_code": 1},
        },
        {
            "id": "s1-main-calls-imported-fn-ok",
            "files": {
                "cappu.toml": "[modules]\nmain = \"main.cappu\"\na = \"a.cappu\"\n",
                "a.cappu": "pub type X = { v: i32 };\npub fn go() -> i32 { return 3; }\n",
                "main.cappu": "import root::a::{go};\nfn main() -> i32 { return go(); }\n",
            },
            "expected": {"status": "ok", "value": 3},
        },
        {
            "id": "s1-main-return-agg-unsup",
            "files": {
                "cappu.toml": "[modules]\nmain = \"main.cappu\"\n",
                "main.cappu": "type R = { x: i32 };\nfn main() -> R { return R { x: 42 }; }\n",
            },
            "expected": {"status": "error", "category": "unsupported_feature", "exit_code": 2, "code": "E0002"},
        },
        {
            "id": "s1-class-copy-before-bare-field",
            "files": {
                "cappu.toml": "[modules]\nmain = \"main.cappu\"\napi = \"api.cappu\"\n",
                "api.cappu": (
                    "pub class C { pub copy, v: i32 }\n"
                    "pub fn make(n: i32) -> C { return C { v: n }; }\n"
                    "pub fn sum2(c: C) -> i32 { return c.v + c.v; }\n"
                ),
                "main.cappu": "import root::api as api;\nfn main() -> i32 { let c = api::make(21); return api::sum2(c); }\n",
            },
            "expected": {"status": "ok", "value": 42},
        },
        {
            "id": "s1-field-assign-unsup",
            "files": {
                "cappu.toml": "[modules]\nmain = \"main.cappu\"\n",
                "main.cappu": "type R = { x: i32 };\nfn main() -> i32 { let mut r = R { x: 1 }; r.x = 2; return r.x; }\n",
            },
            "expected": {"status": "error", "category": "unsupported_feature", "exit_code": 2, "code": "E0002"},
        },
        {
            "id": "s1-void-field-unsup",
            "files": {
                "cappu.toml": "[modules]\nmain = \"main.cappu\"\n",
                "main.cappu": "type R = { a: i32, u: void };\nfn main() -> i32 { return 0; }\n",
            },
            "expected": {"status": "error", "category": "unsupported_feature", "exit_code": 2, "code": "E0002"},
        },
        {
            "id": "s1-deep-nested-record-structural-eq",
            "files": {
                "cappu.toml": "[modules]\nmain = \"main.cappu\"\na = \"a.cappu\"\nb = \"b.cappu\"\n",
                "a.cappu": (
                    "pub type T0 = { x: i32 };\n"
                    "pub type T1 = { a: T0, b: T0 };\n"
                    "pub type T2 = { a: T1, b: T1 };\n"
                    "pub type T3 = { a: T2, b: T2 };\n"
                    "pub fn make(n: i32) -> T3 { let t0 = T0 { x: n }; let t1 = T1 { a: t0, b: t0 }; let t2 = T2 { a: t1, b: t1 }; return T3 { a: t2, b: t2 }; }\n"
                ),
                "b.cappu": (
                    "pub type T0 = { x: i32 };\n"
                    "pub type T1 = { a: T0, b: T0 };\n"
                    "pub type T2 = { a: T1, b: T1 };\n"
                    "pub type T3 = { a: T2, b: T2 };\n"
                    "pub fn get(t: T3) -> i32 { return t.a.a.a.x + t.b.b.b.x; }\n"
                ),
                "main.cappu": "import root::a as a;\nimport root::b as b;\nfn main() -> i32 { return b::get(a::make(21)); }\n",
            },
            "expected": {"status": "ok", "value": 42},
        },
    ]

    s1_records = []
    for sc in s1_cases:
        sid = sc["id"]
        exp = sc["expected"]
        sdir = root / f"s1-{sid}"
        pdir = sdir / "project"
        odir = sdir / "out"
        adir = odir / "interfaces"
        odir.mkdir(parents=True, exist_ok=True)
        for rel, content in sc["files"].items():
            fp = pdir / rel
            fp.parent.mkdir(parents=True, exist_ok=True)
            fp.write_text(content, encoding="utf-8", newline="\n")
        man = pdir / "cappu.toml"
        texe = odir / ("app" + suffix)
        tc = odir / "app.c"
        if exp["status"] == "ok":
            res = f0_build.build_project(
                man, texe, build_driver_exe=driver_exe, cc=cc, emit_c_path=tc, artifacts_dir=adir,
            )
            if res["status"] != "ok" or res["exit_code"] != 0:
                raise LexerFailure("outcome_mismatch", f"{sid}: expected ok, observed {res}")
            _check_driver_envelope(res["driver_outcome"], sid)
            run_dir = sdir / "run"
            run_dir.mkdir()
            copied_app = run_dir / texe.name
            shutil.copy2(texe, copied_app)
            proc = subprocess.run(
                [str(copied_app)], capture_output=True, text=True, cwd=str(run_dir),
                env={**os.environ, "PATH": ""}, timeout=30, check=False,
            )
            if proc.returncode != 0:
                raise LexerFailure("outcome_mismatch", f"{sid}: standalone app exited {proc.returncode}: {proc.stderr!r}")
            got = _loads_strict_json(proc.stdout)
            if got.get("status") != "returned" or got.get("value") != exp["value"]:
                raise LexerFailure("outcome_mismatch", f"{sid}: expected value {exp['value']!r}, got {got!r}")
            s0_out = _loads_strict_json(recorder.run([binary, "run", man], expected=0, kind="decision_mismatch"))
            if s0_out.get("status") != "returned" or s0_out.get("value") != exp["value"]:
                raise LexerFailure("outcome_mismatch", f"{sid}: Stage 0 returned {s0_out!r}, expected {exp['value']!r}")
            s1_records.append({"id": sid, "status": "passed", "value": got["value"], "modules": len(res["modules"])})
        else:
            texe.write_bytes(SENTINEL_EXE)
            tc.write_bytes(SENTINEL_C)
            res = f0_build.build_project(
                man, texe, build_driver_exe=driver_exe, cc=cc, emit_c_path=tc, artifacts_dir=adir,
            )
            if res["status"] != "error" or res["category"] != exp["category"] or res["exit_code"] != exp["exit_code"]:
                raise LexerFailure("outcome_mismatch", f"{sid}: expected {exp}, observed {res}")
            if "code" in exp and res.get("code") != exp["code"]:
                raise LexerFailure("outcome_mismatch", f"{sid}: expected code {exp['code']}, observed {res}")
            if "file" in exp and res.get("payload", {}).get("file") != exp["file"]:
                raise LexerFailure("outcome_mismatch", f"{sid}: expected file {exp['file']}, observed {res.get('payload')}")
            if "line" in exp and res.get("payload", {}).get("line") != exp["line"]:
                raise LexerFailure("outcome_mismatch", f"{sid}: expected line {exp['line']}, observed {res.get('payload')}")
            if texe.read_bytes() != SENTINEL_EXE or tc.read_bytes() != SENTINEL_C:
                raise LexerFailure("outcome_mismatch", f"{sid}: existing .c or executable was modified on failure")
            if adir.exists() and any(adir.iterdir()):
                raise LexerFailure("outcome_mismatch", f"{sid}: interface artifacts emitted on failure")
            s1_records.append({"id": sid, "status": "passed", "category": res["category"], "code": res.get("code")})

    return {
        "status": "passed",
        "driver_binary": driver_exe.relative_to(recorder.directory).as_posix(),
        "driver_binary_sha256": digest(driver_exe),
        "driver_c_sha256": digest(driver_artifact.with_suffix(".c")),
        "cases": records,
        "slice1_cases": s1_records,
    }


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
        ctx.report["f0_multifile_build_manifest_sha256"] = digest(FIXTURES)
        ctx.report["f0_multifile_build"] = accept(ctx.recorder, binary, ctx.cc)

    gate = verify.Gate("f0-multifile-build", run, tools=("cc",))
    directory = (args.output or ROOT / "build/multifile-build" / uuid.uuid4().hex).resolve()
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
    print(f"Multi-file build verification {report['status']} (scoped): {directory / 'report.json'}")
    return {"passed": 0, "failed": 1, "incomplete": 2}[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
