"""Verify F0 A5.2 canonical J1 v1 (.cappui / .cappui.check) reader, emitter, and provenance validator."""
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

from compiler.verify_lexer import COMPILER_MANIFEST, LexerFailure, all_manifests, QUERY_BUILD

DRIVER_MANIFEST = ROOT / "compiler" / "interface-driver" / "cappu.toml"
FIXTURES = COMPILER_MANIFEST.parent / "fixtures" / "interfaces" / "cases.json"
REQUIRED = {f"C{i}" for i in range(1300, 1346)}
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
    "category",
    "code",
    "reason",
    "line",
    "column",
    "exports",
    "deps",
})
CATEGORY_MAP = {
    1: ("malformed_format", "E0001"),
    2: ("unsupported_feature", "E0002"),
    3: ("semantic_mismatch", "E1012"),
    4: ("provenance_mismatch", "E1013"),
}
EMIT_OK_KEYS = ("cappui", "check", "deps", "exports", "interface_sha256", "mode", "source_sha256", "status")
CHECK_OK_KEYS = ("canonical_cappui", "deps", "exports", "interface_sha256", "mode", "status")
ERR_KEYS = ("category", "code", "column", "line", "reason", "status")
SCALAR_TYPES = frozenset({"bool", "i32", "u8", "u32", "usize"})
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def digest_bytes(data):
    return hashlib.sha256(data).hexdigest()


def _strict_int(value):
    return type(value) is int


def _parse_driver_stdout(raw_text, context):
    def no_dup(pairs):
        obj = {}
        for k, v in pairs:
            if k in obj:
                raise LexerFailure("outcome_mismatch", f"{context}: duplicate key {k!r} in driver stdout")
            obj[k] = v
        return obj

    try:
        parsed = json.loads(raw_text, object_pairs_hook=no_dup)
    except ValueError as error:
        raise LexerFailure("outcome_mismatch", f"{context}: malformed driver stdout JSON: {error}") from error
    if not isinstance(parsed, dict):
        raise LexerFailure("outcome_mismatch", f"{context}: driver stdout root must be an object")
    return parsed


def _parse_strict_json(raw_bytes, context):
    if raw_bytes.startswith(b"\xef\xbb\xbf"):
        raise LexerFailure("outcome_mismatch", f"{context}: JSON output contains UTF-8 BOM")
    if not raw_bytes.endswith(b"\n") or raw_bytes.endswith(b"\r\n") or raw_bytes.endswith(b"\n\n"):
        raise LexerFailure("outcome_mismatch", f"{context}: JSON output must end with a single LF")
    try:
        text = raw_bytes[:-1].decode("utf-8")
    except UnicodeDecodeError as error:
        raise LexerFailure("outcome_mismatch", f"{context}: JSON output is not valid UTF-8: {error}") from error

    def no_dup(pairs):
        obj = {}
        for k, v in pairs:
            if k in obj:
                raise LexerFailure("outcome_mismatch", f"{context}: duplicate JSON key {k!r}")
            obj[k] = v
        return obj

    try:
        parsed = json.loads(text, object_pairs_hook=no_dup)
    except ValueError as error:
        raise LexerFailure("outcome_mismatch", f"{context}: malformed JSON output: {error}") from error
    if not isinstance(parsed, dict):
        raise LexerFailure("outcome_mismatch", f"{context}: JSON root must be an object")
    canonical = json.dumps(parsed, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8") + b"\n"
    if raw_bytes != canonical:
        raise LexerFailure("outcome_mismatch", f"{context}: JSON output is not canonical sorted compact JSON")
    return parsed


def _check_driver_outcome(f0_outcome, context):
    if (
        not isinstance(f0_outcome, dict)
        or set(f0_outcome.keys()) != ENVELOPE_KEYS
        or f0_outcome.get("status") != "returned"
        or f0_outcome.get("issued") != []
        or f0_outcome.get("consumed") != []
        or f0_outcome.get("capabilities_consumed") != []
        or not _strict_int(f0_outcome.get("choices_used"))
        or f0_outcome.get("choices_used") != 0
    ):
        raise LexerFailure("outcome_mismatch", f"{context}: unexpected driver envelope: {f0_outcome!r}")
    val = f0_outcome.get("value")
    if not isinstance(val, dict) or set(val.keys()) != OUTCOME_KEYS:
        raise LexerFailure("outcome_mismatch", f"{context}: unexpected DriverOutcome keys: {val!r}")
    if type(val["ok"]) is not bool:
        raise LexerFailure("outcome_mismatch", f"{context}: DriverOutcome.ok must be bool")
    for field in ("stage", "category", "code", "reason", "line", "column", "exports", "deps"):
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
        or data.get("component") != "interface"
        or data.get("status") != "active"
        or not isinstance(data.get("cases"), list)
    ):
        raise LexerFailure("manifest_error", "interface gate requires an active schema-1 manifest")
    cases = data["cases"]
    ids = [c["id"] for c in cases]
    if len(set(ids)) != len(ids) or not REQUIRED <= set(ids):
        raise LexerFailure("manifest_error", "missing or repeated interface fixture cases")
    for c in cases:
        if not re.fullmatch(r"C13[0-4][0-9]", c["id"]):
            raise LexerFailure("manifest_error", f"interface case ID outside C1300-C1349: {c['id']}")
    other_ids = set()
    for _, other_path in all_manifests().items():
        if other_path.resolve() == FIXTURES.resolve():
            continue
        other_data = json.loads(other_path.read_text(encoding="utf-8"))
        for other_case in other_data.get("cases", []):
            if isinstance(other_case, dict) and isinstance(other_case.get("id"), str):
                other_ids.add(other_case["id"])
    mg_path = COMPILER_MANIFEST.parent / "fixtures" / "module-graph" / "cases.json"
    if mg_path.is_file():
        for mg_case in json.loads(mg_path.read_text(encoding="utf-8")).get("cases", []):
            if isinstance(mg_case, dict) and isinstance(mg_case.get("id"), str):
                other_ids.add(mg_case["id"])
    overlap = set(ids) & other_ids
    if overlap:
        raise LexerFailure("manifest_error", f"interface case IDs collide with other fixtures: {sorted(overlap)}")
    return cases


def build_bundle(mode, context, *, source=None, cappui=None, check=None):
    """Assemble CAPPU-INTERFACE-BUNDLE 1 wire bytes."""
    buf = bytearray()
    buf.extend(b"CAPPU-INTERFACE-BUNDLE 1\n")
    buf.extend(f"MODE {mode.upper()}\n".encode("ascii"))

    def add_single(tag, text):
        raw = text.encode("utf-8") if isinstance(text, str) else bytes(text)
        buf.extend(f"{tag} {len(raw)}\n".encode("ascii"))
        buf.extend(raw)
        buf.extend(b"\n")

    add_single("EXPECT_PKG", context["package"])
    add_single("EXPECT_MOD", context["module"])
    add_single("EXPECT_SPEC", context["spec"])

    t = context["target"]
    abi_b = t["abi"].encode("utf-8")
    end_b = t["endian"].encode("utf-8")
    lay_b = t["layout"].encode("utf-8")
    buf.extend(f"EXPECT_TARGET {len(abi_b)} {len(end_b)} {len(lay_b)} {t['ptr_bits']}\n".encode("ascii"))
    buf.extend(abi_b + b"\n" + end_b + b"\n" + lay_b + b"\n")

    add_single("EXPECT_GRAPH", context["graph_digest"])
    add_single("EXPECT_TOOL", context["tool_fingerprint"])
    add_single("EXPECT_TRUST", context["trust_binding"])
    add_single("EXPECT_MANIFEST_SHA", context["manifest_sha256"])

    for dep in context.get("deps", []):
        m_b = dep["module"].encode("utf-8")
        s_b = dep["sha256"].encode("utf-8")
        buf.extend(f"EXPECT_DEP {len(m_b)} {len(s_b)}\n".encode("ascii"))
        buf.extend(m_b + b"\n" + s_b + b"\n")

    if mode == "emit":
        add_single("SOURCE", source)
    else:
        add_single("EXPECT_SOURCE_SHA", context["source_sha256"])
        add_single("INTERFACE", cappui)
        if check is None:
            buf.extend(b"CHECK_RECORD 0 0\n\n")
        else:
            c_b = check.encode("utf-8") if isinstance(check, str) else bytes(check)
            buf.extend(f"CHECK_RECORD 1 {len(c_b)}\n".encode("ascii"))
            buf.extend(c_b + b"\n")

    buf.extend(b"END\n")
    return bytes(buf)


def reference_validate_emitted(cappui_bytes, check_bytes, context, source_bytes):
    """Independent Python reference verification of canonical J1 v1 .cappui and .cappui.check."""
    if cappui_bytes.startswith(b"\xef\xbb\xbf") or not cappui_bytes.endswith(b"\n") or b"\r" in cappui_bytes:
        raise LexerFailure("outcome_mismatch", "emitted .cappui violates UTF-8 no-BOM / LF-only rule")
    lines = cappui_bytes[:-1].split(b"\n")
    if not lines or any(not ln for ln in lines):
        raise LexerFailure("outcome_mismatch", "emitted .cappui has empty line")
    header = _parse_strict_json(lines[0] + b"\n", "ref:header")
    if header["kind"] != "header" or header["format"] != 1 or header["features"] != ["scalar-v1"]:
        raise LexerFailure("outcome_mismatch", f"emitted header invalid: {header}")
    if header["package"] != context["package"] or header["module"] != context["module"]:
        raise LexerFailure("outcome_mismatch", "emitted header identity mismatch")
    if header["target"] != context["target"]:
        raise LexerFailure("outcome_mismatch", "emitted header target mismatch")
    expected_deps = sorted(context["deps"], key=lambda d: d["module"])
    if header["deps"] != expected_deps:
        raise LexerFailure("outcome_mismatch", "emitted header deps not sorted or mismatched")

    prev_name = None
    for idx, raw_ln in enumerate(lines[1:], start=2):
        rec = _parse_strict_json(raw_ln + b"\n", f"ref:fn:{idx}")
        if rec["kind"] != "fn" or rec["visibility"] != "pub":
            raise LexerFailure("outcome_mismatch", f"invalid fn record: {rec}")
        if prev_name is not None and not (prev_name < rec["name"]):
            raise LexerFailure("outcome_mismatch", "emitted fn records are not strictly sorted")
        prev_name = rec["name"]
        if any(ty not in SCALAR_TYPES for ty in rec["params"]):
            raise LexerFailure("outcome_mismatch", f"non-scalar param in emitted record: {rec}")
        if rec["ret"] not in (SCALAR_TYPES | {"void"}):
            raise LexerFailure("outcome_mismatch", f"non-scalar ret in emitted record: {rec}")
        for empty_k in ("effects", "ownership", "reads", "writes"):
            if rec[empty_k] != []:
                raise LexerFailure("outcome_mismatch", f"non-empty {empty_k} in scalar-v1 record")

    check_obj = _parse_strict_json(check_bytes, "ref:check")
    exp_iface_sha = digest_bytes(cappui_bytes)
    exp_src_sha = digest_bytes(source_bytes)
    if (
        check_obj["kind"] != "check"
        or check_obj["format"] != 1
        or check_obj["interface_sha256"] != exp_iface_sha
        or check_obj["source_sha256"] != exp_src_sha
        or check_obj["graph_digest"] != context["graph_digest"]
        or check_obj["manifest_sha256"] != context["manifest_sha256"]
        or check_obj["tool_fingerprint"] != context["tool_fingerprint"]
        or check_obj["trust_binding"] != context["trust_binding"]
        or check_obj["package"] != context["package"]
        or check_obj["module"] != context["module"]
        or check_obj["target"] != context["target"]
        or check_obj["deps"] != expected_deps
    ):
        raise LexerFailure("outcome_mismatch", f"emitted .cappui.check provenance mismatch: {check_obj}")
    return exp_iface_sha, exp_src_sha


def check_case_output(case, f0_outcome, f0_json_bytes):
    cid = case["id"]
    expected = case["expected"]
    payload = _parse_strict_json(f0_json_bytes, cid)
    val = _check_driver_outcome(f0_outcome, cid)

    if expected["status"] == "ok":
        if (
            not val["ok"]
            or val["category"] != 0
            or val["code"] != 0
            or val["reason"] != 0
            or val["line"] != 0
            or val["column"] != 0
            or val["exports"] != expected["exports"]
            or val["deps"] != expected["deps"]
        ):
            raise LexerFailure("outcome_mismatch", f"{cid}: unexpected ok DriverOutcome {val}")
        if case["mode"] == "emit":
            if tuple(payload.keys()) != EMIT_OK_KEYS:
                raise LexerFailure("outcome_mismatch", f"{cid}: unexpected emit payload keys {list(payload.keys())}")
            if (
                payload["status"] != "ok"
                or payload["mode"] != "emit"
                or not _strict_int(payload["exports"])
                or payload["exports"] != expected["exports"]
                or not _strict_int(payload["deps"])
                or payload["deps"] != expected["deps"]
                or not isinstance(payload["cappui"], str)
                or not isinstance(payload["check"], str)
                or payload["cappui"] != expected["cappui"]
                or payload["check"] != expected["cappui_check"]
                or payload["interface_sha256"] != expected["interface_sha256"]
                or payload["source_sha256"] != expected["source_sha256"]
            ):
                raise LexerFailure("outcome_mismatch", f"{cid}: emitted payload mismatch: {payload}")
            if b"$p" in payload["cappui"].encode("utf-8"):
                raise LexerFailure("outcome_mismatch", f"{cid}: unstable $p prefix in emitted .cappui")
            reference_validate_emitted(
                payload["cappui"].encode("utf-8"),
                payload["check"].encode("utf-8"),
                case["context"],
                case["source"].encode("utf-8"),
            )
        else:
            if tuple(payload.keys()) != CHECK_OK_KEYS:
                raise LexerFailure("outcome_mismatch", f"{cid}: unexpected check payload keys {list(payload.keys())}")
            if (
                payload["status"] != "ok"
                or payload["mode"] != "check"
                or not _strict_int(payload["exports"])
                or payload["exports"] != expected["exports"]
                or not _strict_int(payload["deps"])
                or payload["deps"] != expected["deps"]
                or not isinstance(payload["canonical_cappui"], str)
                or payload["canonical_cappui"] != expected["cappui"]
                or payload["interface_sha256"] != expected["interface_sha256"]
            ):
                raise LexerFailure("outcome_mismatch", f"{cid}: check payload mismatch: {payload}")
    else:
        exp_cat = expected["category"]
        exp_code = expected["code"]
        cat_info = CATEGORY_MAP.get(val["category"])
        if (
            val["ok"]
            or cat_info is None
            or cat_info != (exp_cat, exp_code)
            or f"E{val['code']:04d}" != exp_code
            or val["exports"] != 0
            or val["deps"] != 0
            or tuple(payload.keys()) != ERR_KEYS
            or payload["status"] != "error"
            or payload["category"] != exp_cat
            or payload["code"] != exp_code
            or not _strict_int(payload["reason"])
            or payload["reason"] <= 0
            or payload["reason"] != val["reason"]
            or not _strict_int(payload["line"])
            or payload["line"] != val["line"]
            or not _strict_int(payload["column"])
            or payload["column"] != val["column"]
        ):
            raise LexerFailure(
                "outcome_mismatch",
                f"{cid}: expected ({exp_cat}, {exp_code}), observed outcome={val} payload={payload}",
            )
    return payload


def _vm_driver_batch(recorder, binary, specs):
    """Run independent interface-driver VM queries via ``Recorder.run_batch``.

    Each spec is ``(bundle_path, out_path, fuel, expected_exit)``.
    Any stderr output is rejected explicitly so valid stdout cannot hide errors.
    """
    if not specs:
        return []
    start = len(recorder.commands)
    outputs = recorder.run_batch(
        binary,
        DRIVER_MANIFEST,
        [
            (
                ["--input", bundle_path, "--output", out_path, "--fuel", str(fuel)],
                {"expected": exp_exit, "kind": "execution_failure", "separate_stderr": True},
            )
            for bundle_path, out_path, fuel, exp_exit in specs
        ],
    )
    records = [r for r in recorder.commands[start:] if not r.get("batch_transport")]
    if len(outputs) != len(specs) or len(records) != len(specs):
        raise LexerFailure("outcome_mismatch", "missing VM driver batch observation")
    for record in records:
        stderr_path = recorder.directory / record["stderr_log"]
        if stderr_path.read_bytes():
            raise LexerFailure("outcome_mismatch", f"unexpected VM driver stderr: {stderr_path}")
    return outputs


def accept(recorder, binary, cc):
    recorder.run([binary, "check", DRIVER_MANIFEST], kind="decision_mismatch")
    root = recorder.directory / "f0-interface"
    root.mkdir()
    suffix = ".exe" if os.name == "nt" else ""
    artifact = root / ("interface-driver" + suffix)
    recorder.run([binary, "build", DRIVER_MANIFEST, "-o", artifact, "--cc", cc, *QUERY_BUILD], kind="native_build_failure")
    standalone = root / "standalone"
    standalone.mkdir()
    copied = standalone / artifact.name
    shutil.copy2(artifact, copied)

    # Shared fixtures whose v1 expected rejection predates an A5.5 slice F0 now implements
    # (mirrors STAGE0_AHEAD in compiler/verify_interface_stage0.py).
    f0_v2_ahead = {"C1315": 2}

    prepared = []
    for case in fixtures():
        cid = case["id"]
        case_dir = root / cid
        case_dir.mkdir()
        bundle_bytes = build_bundle(
            case["mode"],
            case["context"],
            source=case.get("source"),
            cappui=case.get("cappui"),
            check=case.get("check"),
        )
        bundle_path = case_dir / "bundle.txt"
        bundle_path.write_bytes(bundle_bytes)
        vm_out = case_dir / "vm.json"
        nat_out = case_dir / "native.json"
        expected = case["expected"]
        if cid in f0_v2_ahead:
            exp_exit = 0
        else:
            exp_exit = 0 if expected["status"] == "ok" else (2 if expected["code"] == "E0002" else 1)
        prepared.append((case, cid, case_dir, bundle_path, vm_out, nat_out, exp_exit))

    vm_outputs = _vm_driver_batch(
        recorder,
        binary,
        [(bundle_path, vm_out, 20000000, exp_exit) for _, _, _, bundle_path, vm_out, _, exp_exit in prepared],
    )

    emitted_by_id = {}
    records = []
    roundtrip_pending = []
    for (case, cid, case_dir, bundle_path, vm_out, nat_out, exp_exit), vm_raw in zip(prepared, vm_outputs):
        expected = case["expected"]
        vm = _parse_driver_stdout(vm_raw, f"{cid}:vm")
        native = _parse_driver_stdout(recorder.run(
            [copied, "--input", bundle_path, "--output", nat_out, "--fuel", "20000000"],
            expected=exp_exit,
            kind="execution_failure",
            cwd=standalone,
            env={**os.environ, "PATH": ""},
        ), f"{cid}:native")
        vm_bytes = vm_out.read_bytes()
        nat_bytes = nat_out.read_bytes()
        if vm != native or vm_bytes != nat_bytes:
            raise LexerFailure("outcome_mismatch", f"{cid}: F0 interpreter and native backends differ")
        if cid in f0_v2_ahead:
            payload = _parse_strict_json(nat_bytes, f"{cid}:v2-ahead")
            if payload.get("status") != "ok":
                raise LexerFailure("outcome_mismatch", f"{cid}: expected v2 emit ok, got {payload}")
            hdr = json.loads(payload["cappui"].splitlines()[0])
            chk = json.loads(payload["check"])
            if hdr["format"] != f0_v2_ahead[cid] or chk["format"] != f0_v2_ahead[cid]:
                raise LexerFailure("outcome_mismatch", f"{cid}: expected format {f0_v2_ahead[cid]}, got {hdr['format']}/{chk['format']}")
            s0_text = recorder.run(
                [binary, "interface", bundle_path],
                expected=0,
                kind="decision_mismatch",
                separate_stderr=True,
            )
            s0_payload = _parse_strict_json(s0_text.encode("utf-8"), f"{cid}:s0-v2-ahead")
            if payload["cappui"] != s0_payload["cappui"] or payload["interface_sha256"] != s0_payload["interface_sha256"]:
                raise LexerFailure("outcome_mismatch", f"{cid}: F0 and Stage 0 v2-ahead .cappui differ")
        else:
            payload = check_case_output(case, native, nat_bytes)

        # Independent Stage 0 `cappu check` differential oracle on EMIT fixtures
        if case["mode"] == "emit" and "stage0_exit" in case:
            s0_dir = case_dir / "stage0-check"
            s0_dir.mkdir()
            src_text = case["source"]
            (s0_dir / "target.cappu").write_text(src_text, encoding="utf-8", newline="\n")
            (s0_dir / "main.cappu").write_text(
                "import root::target as t;\nfn main() {}\n",
                encoding="utf-8",
                newline="\n",
            )
            s0_target = s0_dir / "cappu.toml"
            if "import dep_a::core as a;" in src_text:
                (s0_dir / "dep_a").mkdir()
                (s0_dir / "dep_a" / "core.cappu").write_text("pub fn stub() {}\n", encoding="utf-8", newline="\n")
                (s0_dir / "dep_a" / "cappu.toml").write_text(
                    "[modules]\ncore = \"core.cappu\"\n",
                    encoding="utf-8",
                    newline="\n",
                )
                s0_target.write_text(
                    "[modules]\nmain = \"main.cappu\"\ntarget = \"target.cappu\"\n[dependencies]\ndep_a = \"dep_a/cappu.toml\"\n",
                    encoding="utf-8",
                    newline="\n",
                )
            else:
                s0_target.write_text(
                    "[modules]\nmain = \"main.cappu\"\ntarget = \"target.cappu\"\n",
                    encoding="utf-8",
                    newline="\n",
                )
            recorder.run(
                [binary, "check", s0_target],
                expected=case["stage0_exit"],
                kind="decision_mismatch",
            )

        roundtrip_ok = None
        if case["mode"] == "emit" and expected["status"] == "ok":
            emitted_by_id[cid] = payload
            rt_ctx = {**case["context"], "source_sha256": payload["source_sha256"]}
            # Independent round-trip: feed F0-emitted .cappui and .cappui.check into MODE CHECK
            rt_bundle = build_bundle(
                "check",
                rt_ctx,
                cappui=payload["cappui"],
                check=payload["check"],
            )
            rt_in = case_dir / "roundtrip-bundle.txt"
            rt_in.write_bytes(rt_bundle)
            rt_vm_out = case_dir / "rt-vm.json"
            rt_nat_out = case_dir / "rt-native.json"
            roundtrip_pending.append((len(records), cid, rt_ctx, expected, rt_in, rt_vm_out, rt_nat_out))

        same_peer = case.get("same_interface_as")
        if same_peer is not None:
            peer_payload = emitted_by_id[same_peer]
            if (
                payload["cappui"] != peer_payload["cappui"]
                or payload["interface_sha256"] != peer_payload["interface_sha256"]
            ):
                raise LexerFailure("outcome_mismatch", f"{cid}: interface differs from {same_peer}")
        diff_src_peer = case.get("different_source_sha_from")
        if diff_src_peer is not None:
            peer_payload = emitted_by_id[diff_src_peer]
            if payload["source_sha256"] == peer_payload["source_sha256"]:
                raise LexerFailure("outcome_mismatch", f"{cid}: source_sha256 did not change from {diff_src_peer}")
            # Stale .cappui.check from peer must be REJECTED against this module's new source_sha256!
            stale_ctx = {**case["context"], "source_sha256": payload["source_sha256"]}
            stale_bundle = build_bundle(
                "check",
                stale_ctx,
                cappui=peer_payload["cappui"],
                check=peer_payload["check"],
            )
            stale_in = case_dir / "stale-check-bundle.txt"
            stale_in.write_bytes(stale_bundle)
            stale_out = case_dir / "stale-check.json"
            stale_nat = _parse_driver_stdout(recorder.run(
                [copied, "--input", stale_in, "--output", stale_out, "--fuel", "20000000"],
                expected=1,
                kind="execution_failure",
                cwd=standalone,
                env={**os.environ, "PATH": ""},
            ), f"{cid}:stale-check")
            stale_case = {
                "id": f"{cid}-stale-check",
                "mode": "check",
                "expected": {"status": "error", "category": "provenance_mismatch", "code": "E1013"},
            }
            check_case_output(stale_case, stale_nat, stale_out.read_bytes())

        records.append({
            "id": cid,
            "name": case["name"],
            "mode": case["mode"],
            "status": "passed",
            "f0_outcome": native["value"],
            "output_sha256": digest_bytes(nat_bytes),
            "roundtrip_checked": roundtrip_ok,
        })

    rt_vm_outputs = _vm_driver_batch(
        recorder,
        binary,
        [(rt_in, rt_vm_out, 20000000, 0) for _, _, _, _, rt_in, rt_vm_out, _ in roundtrip_pending],
    )
    for (rec_idx, cid, rt_ctx, expected, rt_in, rt_vm_out, rt_nat_out), rt_vm_raw in zip(roundtrip_pending, rt_vm_outputs):
        rt_vm = _parse_driver_stdout(rt_vm_raw, f"{cid}:rt-vm")
        rt_nat = _parse_driver_stdout(recorder.run(
            [copied, "--input", rt_in, "--output", rt_nat_out, "--fuel", "20000000"],
            expected=0,
            kind="execution_failure",
            cwd=standalone,
            env={**os.environ, "PATH": ""},
        ), f"{cid}:rt-native")
        if rt_vm != rt_nat or rt_vm_out.read_bytes() != rt_nat_out.read_bytes():
            raise LexerFailure("outcome_mismatch", f"{cid}: round-trip VM/native differ")
        rt_case = {
            "id": f"{cid}-roundtrip",
            "mode": "check",
            "context": rt_ctx,
            "expected": expected,
        }
        check_case_output(rt_case, rt_nat, rt_nat_out.read_bytes())
        records[rec_idx]["roundtrip_checked"] = True

    # Controls: corrupt bundle header, UTF-8 BOM in .cappui, CRLF in .cappui.
    c1300 = next(c for c in fixtures() if c["id"] == "C1300")
    valid_cappui_b = c1300["expected"]["cappui"].encode("utf-8")
    ctrl_ctx = {**c1300["context"], "source_sha256": c1300["expected"]["source_sha256"]}
    controls = [
        ("corrupt-bundle-control", b"CAPPU-INTERFACE-BUNDLE 99\nEND\n"),
        (
            "bom-cappui-control",
            build_bundle("check", ctrl_ctx, cappui=b"\xef\xbb\xbf" + valid_cappui_b, check=None),
        ),
        (
            "crlf-cappui-control",
            build_bundle("check", ctrl_ctx, cappui=valid_cappui_b.replace(b"\n", b"\r\n"), check=None),
        ),
    ]
    for label, ctrl_bytes in controls:
        ctrl_dir = root / label
        ctrl_dir.mkdir()
        ctrl_in = ctrl_dir / "input.txt"
        ctrl_in.write_bytes(ctrl_bytes)
        ctrl_out = ctrl_dir / "out.json"
        ctrl_res = _parse_driver_stdout(recorder.run(
            [copied, "--input", ctrl_in, "--output", ctrl_out, "--fuel", "5000000"],
            expected=1,
            kind="execution_failure",
            cwd=standalone,
            env={**os.environ, "PATH": ""},
        ), label)
        ctrl_case = {
            "id": label,
            "mode": "check",
            "expected": {"status": "error", "category": "malformed_format", "code": "E0001"},
        }
        check_case_output(ctrl_case, ctrl_res, ctrl_out.read_bytes())

    # A5.5 Slice 1: J1 v2 aggregate-v1 transparent shapes — byte-for-byte differential
    # and cross-tool MODE CHECK round-trip against Stage 0 B6, plus v2 mutation controls.
    v2_base_ctx = {
        "package": "root",
        "module": "root::main",
        "spec": "0.4.35",
        "target": {"abi": "c11-v1", "endian": "little", "layout": "c11-v1", "ptr_bits": 64},
        "graph_digest": "d8e909f3d05bc102a250a1a4361679d3aa298db4e3d6379f11c1267da0fb3b18",
        "manifest_sha256": "ea112f63155e5abc9605fa6dd6369253de17c30f76c9a37116dea263a2cdc0b1",
        "tool_fingerprint": "f0-a5.5@slice1",
        "trust_binding": "none-v1",
        "deps": [],
    }
    v2_s0_ctx = {**v2_base_ctx, "tool_fingerprint": "stage0-b6@diff"}
    v2_probes = (
        ("v2-aggregate-records", 2,
         "pub type P = { x: i32, y: u8 };\ntype Q = { p: P, z: usize };\npub type U = union { a: u32, b: u8 };\n"
         "pub fn f(p: P, q: Q) -> Q { let r = Q { p: p, z: q.z + 1 }; return r; }\npub fn g(x: i32) -> i32 { return x; }\n"),
        ("v2-private-shape-stays-v1", 1,
         "type P = { x: i32 };\npub fn f() -> i32 { let p = P { x: 1 }; return p.x; }\n"),
        ("v2-empty-shape", 2,
         "pub type E = {};\npub fn f(e: E) -> i32 { return 1; }\n"),
        ("v2-forward-and-mut-field", 2,
         "pub type Outer = { inner: Inner, flag: bool };\ntype Inner = { a: u8, b: i32 };\n"
         "pub type Choice = union { small: u8, big: u32 };\n"
         "pub fn bump(o: Outer) -> Outer { let mut m: Outer = o; m.inner.b = m.inner.b + 1; return m; }\n"
         "pub fn pick(x: u32) -> Choice { return Choice { big: x }; }\n"),
        # A5.5 Slice 2: nominal classes & finite tag tables
        ("v2-private-class-stays-v1", 1,
         "class P { x: i32 }\npub fn f() -> i32 { return 1; }\n"),
        ("v2-aggregate-classes", 2,
         "pub class Counter { priv n: u32, pub copy }\npub class Plain { priv v: i32 }\n"
         "type Inner = { x: u8, y: bool };\npub class Pair { pub a: Counter, priv b: Inner, priv p: Plain }\n"
         "pub type Wrap = { c: Counter, z: i32 };\n"
         "pub fn counter(n: u32) -> Counter { return Counter { n: n }; }\n"
         "pub fn count(c: Counter) -> u32 { return c.n; }\n"
         "pub fn pair(c: Counter, p: Plain) -> Pair { return Pair { a: c, b: Inner { x: 1, y: true }, p: p }; }\n"
         "pub fn wrap(w: Wrap) -> i32 { return w.z; }\n"),
        ("v2-aggregate-tagged-classes", 2,
         "type Payload = union { none: u8, some: i32 };\n"
         "pub class Opt {\n    priv tag: u8,\n    priv payload: Payload,\n"
         "    invariant((self.tag == 0 && active(self.payload.none)) || (self.tag == 1 && active(self.payload.some)))\n"
         "    pub match { None: none, Some: some }\n}\n"
         "type Sign = union { neg: i32, pos: u32 };\n"
         "pub class Signed {\n    priv t: i32,\n    priv v: Sign,\n"
         "    invariant((self.t == -1 && active(self.v.neg)) || (self.t == 1 && active(self.v.pos)))\n    pub copy\n}\n"
         "pub fn some(x: i32) -> Opt { return Opt { tag: 1, payload: Payload { some: x } }; }\n"
         "pub fn get(o: Opt) -> i32 { match o { Some(x) => { return x; }, None(_) => { return 0; } }; }\n"
         "pub fn pick(o: Opt) -> i32 { let v = match o { Some(x) => x, None(_) => 0 }; return v; }\n"
         "pub fn neg(x: i32) -> Signed { return Signed { t: -1, v: Sign { neg: x } }; }\n"),
        ("v2-class-forward-reference", 2,
         "pub class A { pub z: Z }\npub class Z { priv v: i32 }\npub fn a(x: A) -> i32 { return 1; }\n"),
        ("v2-empty-class-handle", 2,
         "pub class Handle {}\npub fn id(h: Handle) -> Handle { return h; }\n"),
        ("v2-copy-class-reuse-and-tag-ok", 2,
         "pub class H { x: i32, pub copy }\npub type P = { a: H, b: H };\n"
         "type U = union { a: i32, b: i32 };\n"
         "pub class V {\n    priv t: u8, priv p: U,\n"
         "    invariant((self.t == 0 && active(self.p.a)) || (self.t == 1 && active(self.p.b)))\n"
         "    pub match { A: a, B: b }\n}\n"
         "pub fn dup(h: H) -> P { return P { a: h, b: h }; }\n"
         "pub fn mk() -> V { return V { t: 0, p: U { a: 1 } }; }\n"
         "pub fn disc(o: V) -> i32 { match o { A(_) => { return 0; }, B(_) => { return 1; } }; }\n"),
        ("v2-while-move-controls-ok", 2,
         "pub class H { x: i32 }\nfn eat(h: H) {}\n"
         "pub fn loop_restore(h: H, c: bool) -> H { let mut m = h; while c { eat(m); m = H { x: 1 }; } return m; }\n"
         "pub fn loop_no_backedge(h: H, c: bool) -> H { while c { eat(h); return H { x: 0 }; } return h; }\n"),
        ("v2-priv-class-bare-copy-stays-v1", 1,
         "class P { x: i32, copy }\npub fn f() -> i32 { let p = P { x: 1 }; let q = p; return p.x + q.x; }\n"),
    )
    v2_emitted = {}
    for label, expected_fmt, source in v2_probes:
        pdir = root / label
        pdir.mkdir()
        f0_in = pdir / "f0-emit.bundle"
        f0_in.write_bytes(build_bundle("emit", v2_base_ctx, source=source))
        f0_out = pdir / "f0-emit.json"
        _parse_driver_stdout(recorder.run(
            [copied, "--input", f0_in, "--output", f0_out, "--fuel", "20000000"],
            expected=0,
            kind="execution_failure",
            cwd=standalone,
            env={**os.environ, "PATH": ""},
        ), f"{label}:f0-emit")
        f0_payload = _parse_strict_json(f0_out.read_bytes(), f"{label}:f0-emit")
        if f0_payload.get("status") != "ok":
            raise LexerFailure("outcome_mismatch", f"{label}: F0 emit failed: {f0_payload}")

        s0_in = pdir / "s0-emit.bundle"
        s0_in.write_bytes(build_bundle("emit", v2_s0_ctx, source=source))
        s0_text = recorder.run(
            [binary, "interface", s0_in],
            expected=0,
            kind="decision_mismatch",
            separate_stderr=True,
        )
        s0_payload = _parse_strict_json(s0_text.encode("utf-8"), f"{label}:s0-emit")
        if (
            f0_payload["cappui"] != s0_payload["cappui"]
            or f0_payload["interface_sha256"] != s0_payload["interface_sha256"]
            or f0_payload["source_sha256"] != s0_payload["source_sha256"]
        ):
            raise LexerFailure(
                "outcome_mismatch",
                f"{label}: F0 and Stage 0 .cappui differ:\nF0: {f0_payload['cappui']!r}\nS0: {s0_payload['cappui']!r}",
            )
        hdr = json.loads(f0_payload["cappui"].splitlines()[0])
        chk = json.loads(f0_payload["check"])
        if hdr["format"] != expected_fmt or chk["format"] != expected_fmt:
            raise LexerFailure("outcome_mismatch", f"{label}: expected format {expected_fmt}, got {hdr['format']}/{chk['format']}")

        # Cross-tool MODE CHECK: F0 reads Stage 0's output, Stage 0 reads F0's output.
        f0_reads_s0_ctx = {**v2_s0_ctx, "source_sha256": s0_payload["source_sha256"]}
        f0_chk_in = pdir / "f0-reads-s0.bundle"
        f0_chk_in.write_bytes(build_bundle("check", f0_reads_s0_ctx, cappui=s0_payload["cappui"], check=s0_payload["check"]))
        f0_chk_out = pdir / "f0-reads-s0.json"
        _parse_driver_stdout(recorder.run(
            [copied, "--input", f0_chk_in, "--output", f0_chk_out, "--fuel", "20000000"],
            expected=0,
            kind="execution_failure",
            cwd=standalone,
            env={**os.environ, "PATH": ""},
        ), f"{label}:f0-reads-s0")
        f0_chk_payload = _parse_strict_json(f0_chk_out.read_bytes(), f"{label}:f0-reads-s0")
        if f0_chk_payload.get("status") != "ok" or f0_chk_payload.get("canonical_cappui") != s0_payload["cappui"]:
            raise LexerFailure("outcome_mismatch", f"{label}: F0 cross-tool check failed: {f0_chk_payload}")

        s0_reads_f0_ctx = {**v2_base_ctx, "source_sha256": f0_payload["source_sha256"]}
        s0_chk_in = pdir / "s0-reads-f0.bundle"
        s0_chk_in.write_bytes(build_bundle("check", s0_reads_f0_ctx, cappui=f0_payload["cappui"], check=f0_payload["check"]))
        s0_chk_text = recorder.run(
            [binary, "interface", s0_chk_in],
            expected=0,
            kind="decision_mismatch",
            separate_stderr=True,
        )
        s0_chk_payload = _parse_strict_json(s0_chk_text.encode("utf-8"), f"{label}:s0-reads-f0")
        if s0_chk_payload.get("status") != "ok" or s0_chk_payload.get("canonical_cappui") != f0_payload["cappui"]:
            raise LexerFailure("outcome_mismatch", f"{label}: Stage 0 cross-tool check failed: {s0_chk_payload}")

        v2_emitted[label] = (f0_payload, s0_reads_f0_ctx)

    tag_decl = (
        "type U = union { a: i32, b: i32 };\n"
        "pub class V {\n    priv t: u8, priv p: U,\n"
        "    invariant((self.t == 0 && active(self.p.a)) || (self.t == 1 && active(self.p.b)))\n"
        "    pub match { A: a, B: b }\n}\n"
    )
    v2_source_probes = (
        ("v2-recursive-type-cycle", "pub type A = { x: A };\npub fn f() -> i32 { return 1; }\n", "semantic_mismatch", "E1012"),
        ("v2-generic-type-decl", "pub type Cell<T> = { v: T };\npub fn f() -> i32 { return 1; }\n", "unsupported_feature", "E0002"),
        ("v2-option-field-shape", "pub type W = { x: Option<i32> };\npub fn f() -> i32 { return 1; }\n", "unsupported_feature", "E0002"),
        ("v2-pub-read-field", "pub class R { pub read v: i32 }\npub fn f() -> i32 { return 1; }\n", "unsupported_feature", "E0002"),
        ("v2-private-class-leak", "class Hidden { priv v: i32 }\npub fn h(x: Hidden) -> i32 { return 1; }\n", "unsupported_feature", "E0002"),
        ("v2-empty-class-copy", "pub class Handle { pub copy }\npub fn f() -> i32 { return 1; }\n", "unsupported_feature", "E0002"),
        ("v2-class-copy-non-copy-field", "pub class Plain { priv v: i32 }\npub class Bad { priv p: Plain, pub copy }\npub fn f() -> i32 { return 1; }\n", "semantic_mismatch", "E1012"),
        ("v2-class-self-cycle", "pub class Loop { priv next: Loop }\npub fn f() -> i32 { return 1; }\n", "semantic_mismatch", "E1012"),
        # PR #326 review regressions: move tracking, tagged class invariant proofs, handle forging, match binding
        ("v2-double-move-class", "pub class H { x: i32 }\npub type P = { a: H, b: H };\npub fn dup(h: H) -> P { return P { a: h, b: h }; }\n", "semantic_mismatch", "E1012"),
        ("v2-double-move-match", tag_decl + "pub fn f(o: V) -> i32 { let m = match o { A(x) => x, B(y) => y }; return match o { A(x) => x, B(y) => y }; }\n", "semantic_mismatch", "E1012"),
        ("v2-tag-member-mismatch", tag_decl + "pub fn f() -> V { return V { t: 0, p: U { b: 1 } }; }\n", "semantic_mismatch", "E1012"),
        ("v2-unproven-union-read", tag_decl + "pub fn f(o: V) -> i32 { return o.p.a; }\n", "semantic_mismatch", "E1012"),
        ("v2-dynamic-tag-lit", tag_decl + "pub fn f(x: u8) -> V { return V { t: x, p: U { b: 1 } }; }\n", "unsupported_feature", "E0002"),
        ("v2-inplace-tag-write", tag_decl + "pub fn f(o: V) -> V { let mut m = o; m.t = 1; return m; }\n", "unsupported_feature", "E0002"),
        ("v2-forge-empty-handle", "pub class H {}\npub fn f() -> H { return H {}; }\n", "semantic_mismatch", "E1012"),
        ("v2-match-missing-binding", tag_decl + "pub fn f(o: V) -> i32 { match o { A => { return 0; }, B => { return 1; } }; }\n", "semantic_mismatch", "E1012"),
        ("v2-while-cond-move", "pub class H { x: i32 }\nfn g(h: H) -> bool { return true; }\npub fn f(h: H) { while g(h) {} }\n", "semantic_mismatch", "E1012"),
        ("v2-while-zero-iter-unmoved", "pub class H { x: i32 }\nfn eat(h: H) {}\npub fn f(h: H, c: bool) -> H { let mut m = h; eat(m); while c { m = H { x: 4 }; } return m; }\n", "semantic_mismatch", "E1012"),
        # PR #326 Lane B fuzz regressions: builtin type shadowing, missing comma in class, duplicate copy, pub priv
        ("v2-class-shadows-i32", "pub class i32 { pub x: u8 }\npub fn g() -> i32 { return 1; }\n", "semantic_mismatch", "E1012"),
        ("v2-type-shadows-bool", "pub type bool = { x: u8 };\npub fn g() -> i32 { return 1; }\n", "semantic_mismatch", "E1012"),
        ("v2-class-missing-comma-fields", "pub class A { x: i32 y: i32 }\npub fn g() -> i32 { return 1; }\n", "malformed_format", "E0001"),
        ("v2-class-missing-comma-copy", "pub class A { x: i32 pub copy }\npub fn g() -> i32 { return 1; }\n", "malformed_format", "E0001"),
        ("v2-class-missing-comma-invariant", "type U = union { a: i32, b: i32 };\npub class A { priv t: u8, priv p: U invariant((self.t == 0 && active(self.p.a)) || (self.t == 1 && active(self.p.b))) }\npub fn g() -> i32 { return 1; }\n", "malformed_format", "E0001"),
        ("v2-class-duplicate-copy", "pub class A { x: i32, pub copy, pub copy }\npub fn g() -> i32 { return 1; }\n", "semantic_mismatch", "E1012"),
        ("v2-class-pub-priv-field", "pub class A { pub priv: i32 }\npub fn g() -> i32 { return 1; }\n", "unsupported_feature", "E0002"),
        ("v2-pub-class-bare-copy", "pub class A { x: i32, copy }\npub fn g() -> i32 { return 1; }\n", "semantic_mismatch", "E1012"),
        ("v2-stmt-match-missing-comma", tag_decl + "pub fn f(o: V) -> i32 { match o { A(x) => { return x; } B(y) => { return y; } }; }\n", "malformed_format", "E0001"),
        ("v2-stmt-match-missing-semicolon", tag_decl + "pub fn f(o: V) -> i32 { match o { A(x) => { return x; }, B(y) => { return y; } } }\n", "malformed_format", "E0001"),
        *tuple(
            (f"v2-builtin-class-{bname}", f"class {bname} {{ x: u8 }}\npub fn g() -> i32 {{ return 1; }}\n", "semantic_mismatch", "E1012")
            for bname in ("char", "str", "u16", "u64", "u128", "i8", "i16", "i64", "i128", "isize", "f32", "f64", "HeapSlot")
        ),
        *tuple(
            (f"v2-builtin-type-{bname}", f"type {bname} = {{ x: u8 }};\npub fn g() -> i32 {{ return 1; }}\n", "semantic_mismatch", "E1012")
            for bname in ("char", "str", "u16", "u64", "u128", "i8", "i16", "i64", "i128", "isize", "f32", "f64", "HeapSlot")
        ),
    )
    for label, source, category, code in v2_source_probes:
        pdir = root / label
        pdir.mkdir()
        exp_exit = 2 if category == "unsupported_feature" else 1
        f0_in = pdir / "f0-emit.bundle"
        f0_in.write_bytes(build_bundle("emit", v2_base_ctx, source=source))
        f0_out = pdir / "f0-emit.json"
        f0_res = _parse_driver_stdout(recorder.run(
            [copied, "--input", f0_in, "--output", f0_out, "--fuel", "20000000"],
            expected=exp_exit,
            kind="execution_failure",
            cwd=standalone,
            env={**os.environ, "PATH": ""},
        ), f"{label}:f0")
        f0_err = check_case_output(
            {"id": label, "mode": "emit", "expected": {"status": "error", "category": category, "code": code}},
            f0_res,
            f0_out.read_bytes(),
        )
        if "cappui" in f0_err or "check" in f0_err:
            raise LexerFailure("outcome_mismatch", f"{label}: rejected F0 emit must not mint cappui/check")
        s0_in = pdir / "s0-emit.bundle"
        s0_in.write_bytes(build_bundle("emit", v2_s0_ctx, source=source))
        s0_text = recorder.run([binary, "interface", s0_in], expected=exp_exit, kind="decision_mismatch", separate_stderr=True)
        s0_err = _parse_strict_json(s0_text.encode("utf-8"), f"{label}:s0")
        if s0_err.get("status") != "error" or s0_err.get("category") != category or s0_err.get("code") != code:
            raise LexerFailure("outcome_mismatch", f"{label}: Stage 0 returned {s0_err}, expected {category}/{code}")

    rec_payload, rec_ctx = v2_emitted["v2-aggregate-records"]
    v2_mutations = (
        ("v2-resource-feature", '"features":["aggregate-v1","scalar-v1"]',
         '"features":["aggregate-v1","resource-v1","scalar-v1"]', "semantic_mismatch", "E1012"),
        ("v2-unknown-feature", '"features":["aggregate-v1","scalar-v1"]',
         '"features":["aggregate-v1","generic-v1","scalar-v1"]', "unsupported_feature", "E0002"),
        ("v2-wrong-offset", '"name":"y","offset":4', '"name":"y","offset":5', "semantic_mismatch", "E1012"),
        ("v2-wrong-layout", '"layout":{"align":4,"size":8}', '"layout":{"align":4,"size":12}', "semantic_mismatch", "E1012"),
        ("v2-not-copy", '"allow_drop":true,"capabilities":[],"copy":true,"destructor":null,"fields":[{"align":4,"name":"x"',
         '"allow_drop":true,"capabilities":[],"copy":false,"destructor":null,"fields":[{"align":4,"name":"x"',
         "semantic_mismatch", "E1012"),
        ("v2-not-droppable", '"allow_drop":true,"capabilities":[],"copy":true,"destructor":null,"fields":[{"align":4,"name":"x"',
         '"allow_drop":false,"capabilities":[],"copy":true,"destructor":null,"fields":[{"align":4,"name":"x"',
         "semantic_mismatch", "E1012"),
        ("v2-capabilities", '"capabilities":[],"copy":true,"destructor":null,"fields":[{"align":4,"name":"x"',
         '"capabilities":[{"linear":true,"name":"Live"}],"copy":true,"destructor":null,"fields":[{"align":4,"name":"x"',
         "unsupported_feature", "E0002"),
        ("v2-borrows", '{"borrows":[],"effects":[],"kind":"fn","name":"f"',
         '{"borrows":[{"kind":"static"}],"effects":[],"kind":"fn","name":"f"', "semantic_mismatch", "E1012"),
        ("v2-reference-param", '"params":["i32"]', '"params":["&i32"]', "semantic_mismatch", "E1012"),
        ("v2-foreign-class-param", '"params":["i32"]', '"params":["root::dep::C"]', "semantic_mismatch", "E1012"),
        ("v2-broken-shape", '"params":["i32"]', '"params":["{x:i32"]', "malformed_format", "E0001"),
        ("v2-missing-borrows", '{"borrows":[],"effects":[],"kind":"fn","name":"g"',
         '{"effects":[],"kind":"fn","name":"g"', "malformed_format", "E0001"),
        ("v2-priv-field-on-record", '"name":"x","offset":0,"size":4,"ty":"i32","visibility":"pub"',
         '"name":"x","offset":0,"size":4,"ty":"i32","visibility":"priv"', "semantic_mismatch", "E1012"),
        ("v2-tag-on-record", '"name":"P","shape":"record","tag":null',
         '"name":"P","shape":"record","tag":{"field":"x","members":[],"payload":"y"}', "semantic_mismatch", "E1012"),
        ("v2-type-after-fn", None, None, "malformed_format", "E0001"),
    )
    for label, old, new, category, code in v2_mutations:
        if old is None:
            lines = rec_payload["cappui"].splitlines(keepends=True)
            mutated = lines[0] + lines[3] + lines[1] + lines[2] + "".join(lines[4:])
        else:
            if rec_payload["cappui"].count(old) != 1:
                raise LexerFailure("outcome_mismatch", f"{label}: mutation anchor is not unique")
            mutated = rec_payload["cappui"].replace(old, new, 1)
        mdir = root / label
        mdir.mkdir()
        exp_exit = 2 if category == "unsupported_feature" else 1
        m_in = mdir / "input.bundle"
        m_in.write_bytes(build_bundle("check", rec_ctx, cappui=mutated, check=rec_payload["check"]))
        m_out = mdir / "out.json"
        m_res = _parse_driver_stdout(recorder.run(
            [copied, "--input", m_in, "--output", m_out, "--fuel", "20000000"],
            expected=exp_exit,
            kind="execution_failure",
            cwd=standalone,
            env={**os.environ, "PATH": ""},
        ), label)
        check_case_output(
            {"id": label, "mode": "check", "expected": {"status": "error", "category": category, "code": code}},
            m_res,
            m_out.read_bytes(),
        )

    # A5.5 Slice 2 mutation controls: nominal classes, empty-class resource handles, and finite tag tables.
    cls_payload, cls_ctx = v2_emitted["v2-aggregate-classes"]
    tag_payload, tag_ctx = v2_emitted["v2-aggregate-tagged-classes"]
    hdl_payload, hdl_ctx = v2_emitted["v2-empty-class-handle"]
    slice2_mutations = (
        # Nominal class controls (mirrors CLASS_CONTROLS in verify_interface_stage0.py)
        (cls_payload, cls_ctx, "class-copy-with-non-copy-field",
         '"copy":false,"destructor":null,"fields":[{"align":4,"name":"a"',
         '"copy":true,"destructor":null,"fields":[{"align":4,"name":"a"', "semantic_mismatch", "E1012"),
        (cls_payload, cls_ctx, "class-transparent-copy-mismatch",
         '"copy":true,"destructor":null,"fields":[{"align":4,"name":"c"',
         '"copy":false,"destructor":null,"fields":[{"align":4,"name":"c"', "semantic_mismatch", "E1012"),
        (cls_payload, cls_ctx, "class-not-droppable",
         '{"allow_drop":true,"capabilities":[],"copy":true,"destructor":null,"fields":[{"align":4,"name":"n"',
         '{"allow_drop":false,"capabilities":[],"copy":true,"destructor":null,"fields":[{"align":4,"name":"n"',
         "semantic_mismatch", "E1012"),
        (cls_payload, cls_ctx, "class-private-field-in-shape",
         '"name":"z","offset":4,"size":4,"ty":"i32","visibility":"pub"',
         '"name":"z","offset":4,"size":4,"ty":"i32","visibility":"priv"', "semantic_mismatch", "E1012"),
        (cls_payload, cls_ctx, "class-unknown-own-class",
         '"params":["root::main::Counter"]', '"params":["root::main::Missing"]', "semantic_mismatch", "E1012"),
        (cls_payload, cls_ctx, "class-contains-itself",
         '"name":"v","offset":0,"size":4,"ty":"i32","visibility":"priv"',
         '"name":"v","offset":0,"size":4,"ty":"root::main::Plain","visibility":"priv"', "semantic_mismatch", "E1012"),
        (cls_payload, cls_ctx, "class-foreign-class",
         '"params":["root::main::Counter"]', '"params":["root::other::Counter"]', "semantic_mismatch", "E1012"),
        (cls_payload, cls_ctx, "class-capability-modifier",
         '"params":["root::main::Counter"]', '"params":["root::main::Counter +root::other::Live"]',
         "semantic_mismatch", "E1012"),
        (cls_payload, cls_ctx, "class-tag-on-public-field",
         '"name":"Pair","shape":"class","tag":null',
         '"name":"Pair","shape":"class","tag":{"field":"a","members":[],"payload":"b"}', "semantic_mismatch", "E1012"),
        (cls_payload, cls_ctx, "class-tag-on-record",
         '"name":"Wrap","shape":"record","tag":null',
         '"name":"Wrap","shape":"record","tag":{"field":"z","members":[],"payload":"c"}', "semantic_mismatch", "E1012"),
        # Empty-class handle controls
        (hdl_payload, hdl_ctx, "empty-class-copy",
         '"allow_drop":true,"capabilities":[],"copy":false,"destructor":null,"fields":[]',
         '"allow_drop":true,"capabilities":[],"copy":true,"destructor":null,"fields":[]', "semantic_mismatch", "E1012"),
        (hdl_payload, hdl_ctx, "empty-class-layout",
         '"fields":[],"kind":"type","layout":{"align":8,"size":8}',
         '"fields":[],"kind":"type","layout":{"align":1,"size":0}', "semantic_mismatch", "E1012"),
        # Finite tag table controls (mirrors TAG_CONTROLS in verify_interface_stage0.py)
        (tag_payload, tag_ctx, "tag-duplicate-value",
         '{"member":"some","name":"Some","tag_value":1}',
         '{"member":"some","name":"Some","tag_value":0}', "semantic_mismatch", "E1012"),
        (tag_payload, tag_ctx, "tag-value-out-of-range",
         '{"member":"some","name":"Some","tag_value":1}',
         '{"member":"some","name":"Some","tag_value":256}', "semantic_mismatch", "E1012"),
        (tag_payload, tag_ctx, "tag-unknown-member",
         '{"member":"some","name":"Some","tag_value":1}',
         '{"member":"other","name":"Some","tag_value":1}', "semantic_mismatch", "E1012"),
        (tag_payload, tag_ctx, "tag-missing-member",
         ',{"member":"some","name":"Some","tag_value":1}', '', "semantic_mismatch", "E1012"),
        (tag_payload, tag_ctx, "tag-partial-names",
         '{"member":"some","name":"Some","tag_value":1}',
         '{"member":"some","name":null,"tag_value":1}', "semantic_mismatch", "E1012"),
        (tag_payload, tag_ctx, "tag-repeated-name",
         '{"member":"some","name":"Some","tag_value":1}',
         '{"member":"some","name":"None","tag_value":1}', "semantic_mismatch", "E1012"),
        (tag_payload, tag_ctx, "tag-payload-not-union",
         '"payload":"payload"}', '"payload":"tag"}', "semantic_mismatch", "E1012"),
        (tag_payload, tag_ctx, "tag-malformed-value",
         '{"member":"some","name":"Some","tag_value":1}',
         '{"member":"some","name":"Some","tag_value":"1"}', "malformed_format", "E0001"),
    )
    for base_payload, base_ctx, label, old, new, category, code in slice2_mutations:
        if base_payload["cappui"].count(old) != 1:
            raise LexerFailure("outcome_mismatch", f"{label}: mutation anchor is not unique")
        mutated = base_payload["cappui"].replace(old, new, 1)
        mdir = root / label
        mdir.mkdir()
        exp_exit = 2 if category == "unsupported_feature" else 1
        m_in = mdir / "input.bundle"
        m_in.write_bytes(build_bundle("check", base_ctx, cappui=mutated, check=base_payload["check"]))
        m_out = mdir / "out.json"
        m_res = _parse_driver_stdout(recorder.run(
            [copied, "--input", m_in, "--output", m_out, "--fuel", "20000000"],
            expected=exp_exit,
            kind="execution_failure",
            cwd=standalone,
            env={**os.environ, "PATH": ""},
        ), label)
        check_case_output(
            {"id": label, "mode": "check", "expected": {"status": "error", "category": category, "code": code}},
            m_res,
            m_out.read_bytes(),
        )

    # A5.5 Slice 3a: DEP_INTERFACE eager validation, EXPECT_ALIAS import classification,
    # and MODE CHECK foreign class resolution (all differential against Stage 0 B6).
    dep_src = "pub class C { pub v: i32, pub copy }\npub fn g() -> i32 { return 1; }\n"
    dep_ctx = {**v2_base_ctx, "module": "root::dep"}
    dep_dir = root / "slice3a-dep-base"
    dep_dir.mkdir()
    dep_in = dep_dir / "dep-emit.bundle"
    dep_in.write_bytes(build_bundle("emit", dep_ctx, source=dep_src))
    dep_out = dep_dir / "dep-emit.json"
    _parse_driver_stdout(recorder.run(
        [copied, "--input", dep_in, "--output", dep_out, "--fuel", "20000000"],
        expected=0,
        kind="execution_failure",
        cwd=standalone,
        env={**os.environ, "PATH": ""},
    ), "slice3a-dep-base")
    dep_payload = _parse_strict_json(dep_out.read_bytes(), "slice3a-dep-base")
    dep_block = dep_payload["cappui"].encode("utf-8")

    def _with_dep_iface(bundle_bytes, mod_name, sha_hex, block_bytes, placement="valid"):
        expect_hdr = f"EXPECT_DEP {len(mod_name)} 64\n{mod_name}\n{sha_hex}\n".encode("ascii")
        item = f"DEP_INTERFACE {len(block_bytes)}\n".encode("ascii") + block_bytes + b"\n"
        if placement == "orphan":
            hdr_line = b"CAPPU-INTERFACE-BUNDLE 1\n"
            return hdr_line + item + bundle_bytes[len(hdr_line):]
        if bundle_bytes.count(expect_hdr) != 1:
            raise LexerFailure("outcome_mismatch", "slice3a: dependency anchor not unique")
        return bundle_bytes.replace(expect_hdr, expect_hdr + item * (2 if placement == "repeated" else 1), 1)

    def _with_aliases(bundle_bytes, aliases):
        hdr_line = b"CAPPU-INTERFACE-BUNDLE 1\n"
        lines = b"".join(f"EXPECT_ALIAS {len(a)} {len(p)}\n{a}\n{p}\n".encode("ascii") for a, p in aliases)
        return hdr_line + lines + bundle_bytes[len(hdr_line):]

    # 1. DEP_CONTROLS (8 cases mirroring verify_interface_stage0.py)
    dep_controls = (
        ("dep-interface-accepted", "valid", dep_block, None, None),
        ("dep-interface-digest", "digest", dep_block, "semantic_mismatch", "E1012"),
        ("dep-interface-identity", "valid", dep_block.replace(b'"module":"root::dep"', b'"module":"root::other"'), "semantic_mismatch", "E1012"),
        ("dep-interface-spec", "valid", dep_block.replace(b'"spec":"0.4.35"', b'"spec":"0.0.0"'), "semantic_mismatch", "E1012"),
        ("dep-interface-corrupt", "valid", b"{not-json}\n", "malformed_format", "E0001"),
        ("dep-interface-unsupported", "valid", dep_block.replace(b'"aggregate-v1","scalar-v1"', b'"aggregate-v1","generic-v1","scalar-v1"'), "unsupported_feature", "E0002"),
        ("dep-interface-orphan", "orphan", dep_block, "malformed_format", "E0001"),
        ("dep-interface-repeated", "repeated", dep_block, "malformed_format", "E0001"),
    )
    simple_src = "pub fn f() -> i32 { return 1; }\n"
    for label, placement, blk, category, code in dep_controls:
        cdir = root / label
        cdir.mkdir()
        sha_hex = ("0" * 64) if placement == "digest" else digest_bytes(blk)
        c_ctx = {**v2_base_ctx, "deps": [{"module": "root::dep", "sha256": sha_hex}]}
        s0_c_ctx = {**v2_s0_ctx, "deps": [{"module": "root::dep", "sha256": sha_hex}]}
        b_f0 = _with_dep_iface(build_bundle("emit", c_ctx, source=simple_src), "root::dep", sha_hex, blk, placement)
        b_s0 = _with_dep_iface(build_bundle("emit", s0_c_ctx, source=simple_src), "root::dep", sha_hex, blk, placement)
        exp_exit = 0 if category is None else (2 if category == "unsupported_feature" else 1)
        f0_in = cdir / "f0.bundle"
        f0_in.write_bytes(b_f0)
        f0_out = cdir / "f0.json"
        f0_res = _parse_driver_stdout(recorder.run(
            [copied, "--input", f0_in, "--output", f0_out, "--fuel", "20000000"],
            expected=exp_exit,
            kind="execution_failure",
            cwd=standalone,
            env={**os.environ, "PATH": ""},
        ), f"{label}:f0")
        s0_in = cdir / "s0.bundle"
        s0_in.write_bytes(b_s0)
        s0_text = recorder.run([binary, "interface", s0_in], expected=exp_exit, kind="decision_mismatch", separate_stderr=True)
        s0_obj = _parse_strict_json(s0_text.encode("utf-8"), f"{label}:s0")
        if category is None:
            f0_obj = _parse_strict_json(f0_out.read_bytes(), f"{label}:f0")
            if f0_obj.get("status") != "ok" or f0_obj["cappui"] != s0_obj["cappui"]:
                raise LexerFailure("outcome_mismatch", f"{label}: F0/Stage 0 emit differ")
        else:
            f0_err = check_case_output(
                {"id": label, "mode": "emit", "expected": {"status": "error", "category": category, "code": code}},
                f0_res,
                f0_out.read_bytes(),
            )
            if "cappui" in f0_err or "check" in f0_err:
                raise LexerFailure("outcome_mismatch", f"{label}: rejected F0 emit minted cappui/check")
            if s0_obj.get("status") != "error" or s0_obj.get("category") != category or s0_obj.get("code") != code:
                raise LexerFailure("outcome_mismatch", f"{label}: Stage 0 returned {s0_obj}, expected {category}/{code}")

    # 2. ALIAS_PROBES (10 cases mirroring verify_interface_stage0.py)
    alias_src = "import dep_a::core as a;\npub fn f() -> i32 { return a::g(); }\n"
    root_imp_src = "import root::util as u;\npub fn f() -> i32 { return u::g(); }\n"
    dummy_sha = "a" * 64
    alias_probes = (
        ("alias-expected-no-interface", alias_src, [("dep_a", "dep:alpha")], ["dep:alpha::core"], "unsupported_feature", "E0002"),
        ("alias-unexpected-module", alias_src, [("dep_a", "dep:alpha")], ["dep:alpha::other"], "semantic_mismatch", "E1012"),
        ("alias-other-package", alias_src, [("dep_a", "dep:beta")], ["dep:alpha::core"], "semantic_mismatch", "E1012"),
        ("root-expected-no-interface", root_imp_src, [], ["root::util"], "unsupported_feature", "E0002"),
        ("root-unexpected-module", root_imp_src, [], [], "semantic_mismatch", "E1012"),
        ("alias-unmapped", alias_src, [("dep_b", "dep:alpha")], ["dep:alpha::core"], "unsupported_feature", "E0002"),
        ("alias-unused", "import dep_a::core as a;\npub fn f() -> i32 { return 1; }\n", [], [], None, None),
        ("alias-root", root_imp_src, [("root", "root")], ["root::util"], "malformed_format", "E0001"),
        ("alias-repeated", alias_src, [("dep_a", "dep:alpha"), ("dep_a", "dep:alpha")], [], "malformed_format", "E0001"),
        ("alias-bad-package", alias_src, [("dep_a", "alpha")], [], "malformed_format", "E0001"),
        # Qualified type positions (fn param, fn ret, class field, type field, let annotation)
        ("alias-qual-param-unexpected", "import dep_a::core as a;\npub fn f(x: a::T) -> i32 { return 1; }\n", [("dep_a", "dep:alpha")], ["dep:alpha::other"], "semantic_mismatch", "E1012"),
        ("alias-qual-param-expected", "import dep_a::core as a;\npub fn f(x: a::T) -> i32 { return 1; }\n", [("dep_a", "dep:alpha")], ["dep:alpha::core"], "unsupported_feature", "E0002"),
        ("alias-qual-param-undeclared", "pub fn f(x: a::T) -> i32 { return 1; }\n", [("dep_a", "dep:alpha")], ["dep:alpha::core"], "semantic_mismatch", "E1012"),
        ("alias-qual-ret-unexpected", "import dep_a::core as a;\npub fn f() -> a::T { return 1; }\n", [("dep_a", "dep:alpha")], ["dep:alpha::other"], "semantic_mismatch", "E1012"),
        ("alias-qual-ret-expected", "import dep_a::core as a;\npub fn f() -> a::T { return 1; }\n", [("dep_a", "dep:alpha")], ["dep:alpha::core"], "unsupported_feature", "E0002"),
        ("alias-qual-class-field-unexpected", "import dep_a::core as a;\npub class C { pub x: a::T }\n", [("dep_a", "dep:alpha")], ["dep:alpha::other"], "semantic_mismatch", "E1012"),
        ("alias-qual-class-field-expected", "import dep_a::core as a;\npub class C { pub x: a::T }\n", [("dep_a", "dep:alpha")], ["dep:alpha::core"], "unsupported_feature", "E0002"),
        ("alias-qual-type-field-unexpected", "import dep_a::core as a;\npub type R = { x: a::T };\n", [("dep_a", "dep:alpha")], ["dep:alpha::other"], "semantic_mismatch", "E1012"),
        ("alias-qual-type-field-expected", "import dep_a::core as a;\npub type R = { x: a::T };\n", [("dep_a", "dep:alpha")], ["dep:alpha::core"], "unsupported_feature", "E0002"),
        ("alias-qual-let-unexpected", "import dep_a::core as a;\npub fn f() -> i32 { let x: a::T = 1; return 1; }\n", [("dep_a", "dep:alpha")], ["dep:alpha::other"], "semantic_mismatch", "E1012"),
        ("alias-qual-let-expected", "import dep_a::core as a;\npub fn f() -> i32 { let x: a::T = 1; return 1; }\n", [("dep_a", "dep:alpha")], ["dep:alpha::core"], "unsupported_feature", "E0002"),
    )
    for label, src_t, aliases, dep_mods, category, code in alias_probes:
        adir = root / label
        adir.mkdir()
        deps_l = [{"module": m, "sha256": dummy_sha} for m in dep_mods]
        b_f0 = _with_aliases(build_bundle("emit", {**v2_base_ctx, "deps": deps_l}, source=src_t), aliases)
        b_s0 = _with_aliases(build_bundle("emit", {**v2_s0_ctx, "deps": deps_l}, source=src_t), aliases)
        exp_exit = 0 if category is None else (2 if category == "unsupported_feature" else 1)
        f0_in = adir / "f0.bundle"
        f0_in.write_bytes(b_f0)
        f0_out = adir / "f0.json"
        f0_res = _parse_driver_stdout(recorder.run(
            [copied, "--input", f0_in, "--output", f0_out, "--fuel", "20000000"],
            expected=exp_exit,
            kind="execution_failure",
            cwd=standalone,
            env={**os.environ, "PATH": ""},
        ), f"{label}:f0")
        s0_in = adir / "s0.bundle"
        s0_in.write_bytes(b_s0)
        s0_text = recorder.run([binary, "interface", s0_in], expected=exp_exit, kind="decision_mismatch", separate_stderr=True)
        s0_obj = _parse_strict_json(s0_text.encode("utf-8"), f"{label}:s0")
        if category is None:
            f0_obj = _parse_strict_json(f0_out.read_bytes(), f"{label}:f0")
            if f0_obj.get("status") != "ok" or f0_obj["cappui"] != s0_obj["cappui"]:
                raise LexerFailure("outcome_mismatch", f"{label}: F0/Stage 0 emit differ")
        else:
            f0_err = check_case_output(
                {"id": label, "mode": "emit", "expected": {"status": "error", "category": category, "code": code}},
                f0_res,
                f0_out.read_bytes(),
            )
            if "cappui" in f0_err or "check" in f0_err:
                raise LexerFailure("outcome_mismatch", f"{label}: rejected F0 emit minted cappui/check")
            if s0_obj.get("status") != "error" or s0_obj.get("category") != category or s0_obj.get("code") != code:
                raise LexerFailure("outcome_mismatch", f"{label}: Stage 0 returned {s0_obj}, expected {category}/{code}")

    # 3. FOREIGN_CHECKS (MODE CHECK foreign class resolution & two-hop boundary, differential against Stage 0)
    fmain_src = "pub class C { pub v: i32, pub copy }\npub class Box { pub c: C, pub copy }\npub fn f(c: C) -> i32 { return c.v; }\n"
    fmain_dir = root / "slice3a-foreign-base"
    fmain_dir.mkdir()
    dep_sha = digest_bytes(dep_block)
    fmain_ctx = {**v2_base_ctx, "deps": [{"module": "root::dep", "sha256": dep_sha}]}
    fmain_in = fmain_dir / "fmain.bundle"
    fmain_in.write_bytes(build_bundle("emit", fmain_ctx, source=fmain_src))
    fmain_out = fmain_dir / "fmain.json"
    _parse_driver_stdout(recorder.run(
        [copied, "--input", fmain_in, "--output", fmain_out, "--fuel", "20000000"],
        expected=0,
        kind="execution_failure",
        cwd=standalone,
        env={**os.environ, "PATH": ""},
    ), "slice3a-foreign-base")
    fmain_payload = _parse_strict_json(fmain_out.read_bytes(), "slice3a-foreign-base")
    fmain_lines = fmain_payload["cappui"].split("\n")
    own_c_line = [ln for ln in fmain_lines if '"name":"C"' in ln][0]
    fmain_no_c = "\n".join(ln for ln in fmain_lines if ln != own_c_line)
    fmain_chk_ctx = {**fmain_ctx, "source_sha256": fmain_payload["source_sha256"]}

    foreign_checks = (
        ("foreign-class-resolved", "root::dep::C", True, None, None),
        ("foreign-class-not-public", "root::dep::D", True, "semantic_mismatch", "E1012"),
        ("foreign-class-no-interface", "root::dep::C", False, "unsupported_feature", "E0002"),
        ("foreign-class-unexpected-module", "root::else::C", True, "semantic_mismatch", "E1012"),
    )
    for label, class_ref, supplied, category, code in foreign_checks:
        fdir = root / label
        fdir.mkdir()
        fcappui = fmain_no_c.replace('"root::main::C"', f'"{class_ref}"')
        new_sha = digest_bytes(fcappui.encode("utf-8"))
        fcheck = fmain_payload["check"].replace(fmain_payload["interface_sha256"], new_sha)
        bundle_b = build_bundle("check", fmain_chk_ctx, cappui=fcappui, check=fcheck)
        if supplied:
            bundle_b = _with_dep_iface(bundle_b, "root::dep", dep_sha, dep_block, "valid")
        exp_exit = 0 if category is None else (2 if category == "unsupported_feature" else 1)
        f0_in = fdir / "f0.bundle"
        f0_in.write_bytes(bundle_b)
        f0_out = fdir / "f0.json"
        f0_res = _parse_driver_stdout(recorder.run(
            [copied, "--input", f0_in, "--output", f0_out, "--fuel", "20000000"],
            expected=exp_exit,
            kind="execution_failure",
            cwd=standalone,
            env={**os.environ, "PATH": ""},
        ), f"{label}:f0")
        s0_text = recorder.run([binary, "interface", f0_in], expected=exp_exit, kind="decision_mismatch", separate_stderr=True)
        s0_obj = _parse_strict_json(s0_text.encode("utf-8"), f"{label}:s0")
        if category is None:
            f0_obj = _parse_strict_json(f0_out.read_bytes(), f"{label}:f0")
            if f0_obj.get("status") != "ok" or f0_obj.get("canonical_cappui") != fcappui or s0_obj.get("canonical_cappui") != fcappui:
                raise LexerFailure("outcome_mismatch", f"{label}: foreign class CHECK roundtrip mismatch")
        else:
            check_case_output(
                {"id": label, "mode": "check", "expected": {"status": "error", "category": category, "code": code}},
                f0_res,
                f0_out.read_bytes(),
            )
            if s0_obj.get("status") != "error" or s0_obj.get("category") != category or s0_obj.get("code") != code:
                raise LexerFailure("outcome_mismatch", f"{label}: Stage 0 returned {s0_obj}, expected {category}/{code}")

    # Two-hop DEP_INTERFACE boundary: dep interface naming a third module's class -> E0002
    two_hop_dir = root / "foreign-two-hop-dep"
    two_hop_dir.mkdir()
    two_hop_dep_cappui = (
        '{"deps":[{"module":"root::third","sha256":"' + dummy_sha + '"}],"features":["aggregate-v1","scalar-v1"],"format":2,'
        '"kind":"header","module":"root::dep","package":"root","spec":"0.4.35",'
        '"target":{"abi":"c11-v1","endian":"little","layout":"c11-v1","ptr_bits":64}}\n'
        '{"borrows":[],"effects":[],"kind":"fn","name":"g","ownership":[],"params":["root::third::X"],"reads":[],"ret":"i32","visibility":"pub","writes":[]}\n'
    ).encode("utf-8")
    th_sha = digest_bytes(two_hop_dep_cappui)
    th_ctx = {**v2_base_ctx, "deps": [{"module": "root::dep", "sha256": th_sha}]}
    th_s0_ctx = {**v2_s0_ctx, "deps": [{"module": "root::dep", "sha256": th_sha}]}
    th_f0_in = two_hop_dir / "f0.bundle"
    th_f0_in.write_bytes(_with_dep_iface(build_bundle("emit", th_ctx, source=simple_src), "root::dep", th_sha, two_hop_dep_cappui, "valid"))
    th_f0_out = two_hop_dir / "f0.json"
    th_f0_res = _parse_driver_stdout(recorder.run(
        [copied, "--input", th_f0_in, "--output", th_f0_out, "--fuel", "20000000"],
        expected=2,
        kind="execution_failure",
        cwd=standalone,
        env={**os.environ, "PATH": ""},
    ), "foreign-two-hop-dep:f0")
    check_case_output(
        {"id": "foreign-two-hop-dep", "mode": "emit", "expected": {"status": "error", "category": "unsupported_feature", "code": "E0002"}},
        th_f0_res,
        th_f0_out.read_bytes(),
    )
    th_s0_in = two_hop_dir / "s0.bundle"
    th_s0_in.write_bytes(_with_dep_iface(build_bundle("emit", th_s0_ctx, source=simple_src), "root::dep", th_sha, two_hop_dep_cappui, "valid"))
    th_s0_text = recorder.run([binary, "interface", th_s0_in], expected=2, kind="decision_mismatch", separate_stderr=True)
    th_s0_obj = _parse_strict_json(th_s0_text.encode("utf-8"), "foreign-two-hop-dep:s0")
    if th_s0_obj.get("status") != "error" or th_s0_obj.get("category") != "unsupported_feature" or th_s0_obj.get("code") != "E0002":
        raise LexerFailure("outcome_mismatch", f"foreign-two-hop-dep: Stage 0 returned {th_s0_obj}")

    # Non-canonical format: 2 interfaces (scalar-only fn or header-only) must be rejected as E0001 in CHECK.
    v2_hdr_only = (
        '{"deps":[],"features":["aggregate-v1","scalar-v1"],"format":2,'
        '"kind":"header","module":"root::main","package":"root","spec":"0.4.35",'
        '"target":{"abi":"c11-v1","endian":"little","layout":"c11-v1","ptr_bits":64}}\n'
    )
    v2_scalar_only = (
        v2_hdr_only
        + '{"borrows":[],"effects":[],"kind":"fn","name":"f","ownership":[],"params":["i32"],"reads":[],"ret":"i32","visibility":"pub","writes":[]}\n'
    )
    noncanon_v2_cases = (
        ("v2-header-only-rejected", v2_hdr_only),
        ("v2-scalar-only-fn-rejected", v2_scalar_only),
    )
    for label, nc_cappui in noncanon_v2_cases:
        ndir = root / label
        ndir.mkdir()
        nc_sha = digest_bytes(nc_cappui.encode("utf-8"))
        nc_check = json.dumps({
            "deps": [],
            "format": 2,
            "graph_digest": v2_base_ctx["graph_digest"],
            "interface_sha256": nc_sha,
            "kind": "check",
            "manifest_sha256": v2_base_ctx["manifest_sha256"],
            "module": "root::main",
            "package": "root",
            "source_sha256": dummy_sha,
            "target": v2_base_ctx["target"],
            "tool_fingerprint": v2_base_ctx["tool_fingerprint"],
            "trust_binding": v2_base_ctx["trust_binding"],
        }, sort_keys=True, separators=(",", ":")) + "\n"
        nc_ctx = {**v2_base_ctx, "source_sha256": dummy_sha}
        nc_in = ndir / "f0.bundle"
        nc_in.write_bytes(build_bundle("check", nc_ctx, cappui=nc_cappui, check=nc_check))
        nc_out = ndir / "f0.json"
        nc_f0_res = _parse_driver_stdout(recorder.run(
            [copied, "--input", nc_in, "--output", nc_out, "--fuel", "20000000"],
            expected=1,
            kind="execution_failure",
            cwd=standalone,
            env={**os.environ, "PATH": ""},
        ), f"{label}:f0")
        check_case_output(
            {"id": label, "mode": "check", "expected": {"status": "error", "category": "malformed_format", "code": "E0001"}},
            nc_f0_res,
            nc_out.read_bytes(),
        )
        nc_s0_text = recorder.run([binary, "interface", nc_in], expected=1, kind="decision_mismatch", separate_stderr=True)
        nc_s0_obj = _parse_strict_json(nc_s0_text.encode("utf-8"), f"{label}:s0")
        if nc_s0_obj.get("status") != "error" or nc_s0_obj.get("category") != "malformed_format" or nc_s0_obj.get("code") != "E0001":
            raise LexerFailure("outcome_mismatch", f"{label}: Stage 0 returned {nc_s0_obj}")

    # 4. SLICE 3b: resource-v1 references (&T, &mut T, &[u8]), borrows (incl. D077 record leaves), and writes
    res_v1_probes = (
        ("res-static-bytes", 'pub fn tag() -> &[u8] { return b"ok"; }\n'),
        ("res-field-borrows-and-weaken",
         "pub type Pair = { x: i32, y: i32 };\n"
         "pub fn get_x(p: &Pair) -> &i32 ensures borrows { return <- p.x; } { return &p.x; }\n"
         "pub fn get_y_mut(p: &mut Pair) -> &mut i32 ensures borrows { return <- p.y; } { return &mut p.y; }\n"
         "pub fn weaken_x(p: &mut Pair) -> &i32 ensures borrows { return <- p.x; } { let r: &i32 = &mut p.x; return r; }\n"),
        ("res-d077-record-leaves",
         "pub type Pair = { x: i32, y: i32 };\n"
         "pub type Split = { a: &i32, b: &mut i32 };\n"
         "pub fn split(p: &mut Pair) -> Split ensures borrows { return.a <- p.x; return.b <- p.y; } { return Split { a: &p.x, b: &mut p.y }; }\n"),
        ("res-writes-clauses",
         "pub type Pair = { x: i32, y: i32 };\n"
         "pub fn no_write(p: &mut Pair) -> i32 writes() { return p.x; }\n"
         "pub fn write_x(p: &mut Pair) writes(p.x) { p.x = 7; }\n"
         "pub fn write_norm(p: &mut Pair, q: &mut i32) writes(p.x, p, q) { p.y = *q; }\n"),
        ("res-ensures-borrows",
         "pub type Pair = { x: i32, y: i32 };\n"
         "pub fn pick(p: &Pair) -> &i32 ensures borrows { return <- p.y; } { return &p.y; }\n"),
        ("res-call-writes-and-disjoint-borrow",
         "pub type Pair = { x: i32, y: i32 };\n"
         "pub fn g_ro(q: &mut Pair) -> i32 writes() { return q.x; }\n"
         "pub fn f_ro(p: &mut Pair) -> i32 writes() { return g_ro(p); }\n"
         "pub fn g_wy(q: &mut Pair) writes(q.y) { q.y = 0; }\n"
         "pub fn f_wy(p: &mut Pair) writes(p.y) { g_wy(p); }\n"
         "pub fn disjoint_write(p: &mut Pair) -> i32 { let a = &p.x; p.y = 1; return *a; }\n"
         "pub fn sub_borrow_read_sibling(p: &mut Pair) { let a = &mut p.x; let y = p.y; *a = y; }\n"
         "pub fn sub_borrow_then_parent_write(p: &mut Pair) { let a = &mut p.x; *a = 2; p.x = 3; }\n"
         "pub fn branch_disjoint_inv(p: &mut Pair) { let a = &p.x; if p.y == 0 { p.x = 1; } else { let y = *a; } }\n"
         "pub fn writes_x_sub_borrow(p: &mut Pair) writes(p.x) { let a = &mut p.x; *a = 1; }\n"),
        ("res-active-loan-siblings",
         "pub type Pair = { x: i32, y: i32 };\n"
         "pub fn set_i32(a: &mut i32, y: i32) { *a = y; }\n"
         "pub fn call_sibling_ok(p: &mut Pair) { set_i32(&mut p.x, p.y); }\n"
         "pub fn call_local_sibling_ok(p: &mut Pair) { let a = &mut p.x; set_i32(a, p.y); }\n"
         "pub fn assign_sibling_ok(p: &mut Pair) { let a = &mut p.x; *a = p.y; }\n"
         "pub fn writeback_shared_ok(p: &mut Pair) { let a = &p.x; p.x = *a + 1; }\n"
         "pub fn writeback_mut_ok(p: &mut Pair) { let a = &mut p.x; p.x = *a; }\n"
         "pub fn writeback_deref_self_ok(p: &mut Pair) { let a = &mut p.x; *a = *a + 1; }\n"),
        ("res-reborrow-and-loop-ok",
         "pub type I = { u: i32, v: i32 };\n"
         "pub type O = { x: i32, y: i32, i: I };\n"
         "fn sx(p: &mut O) writes(p.x) { p.x = 1; }\n"
         "fn inc(q: &mut i32) { *q = *q + 1; }\n"
         "fn set_i32(a: &mut i32, y: i32) { *a = y; }\n"
         "pub fn e_ok(p: &mut O) { sx(p); p.y = 2; }\n"
         "pub fn f_ok(p: &mut O) { sx(p); sx(p); }\n"
         "pub fn g_ok(p: &mut O) { let q = &mut p.x; inc(q); inc(q); }\n"
         "pub fn h_nested_sibling_ok(p: &mut O) { set_i32(&mut p.i.u, p.i.v); }\n"
         "pub fn loop_disjoint_ok(p: &mut O) { let s = &p.x; let mut i = 0; while i < 2 { i = i + *s; p.y = 3; } }\n"
         "pub fn loop_inner_borrow_ok(p: &mut O) { let mut i = 0; while i < 2 { let s = &p.x; i = i + *s; p.x = 3; } }\n"),
        ("res-shared-arg-and-writeback-ok",
         "pub type Pair = { x: i32, y: i32 };\n"
         "fn see(p: &i32, y: i32) -> i32 { return *p + y; }\n"
         "fn bump(p: &mut i32) -> i32 { *p = *p + 1; return *p; }\n"
         "fn read(p: &i32) -> i32 { return *p; }\n"
         "pub fn see_disjoint_ok(p: &mut Pair) -> i32 { return see(&p.x, bump(&mut p.y)); }\n"
         "pub fn see_read_same_ok(p: &mut Pair) -> i32 { return see(&p.x, read(&p.x)); }\n"
         "pub fn see_shared_parent_ok(p: &mut Pair) -> i32 { return see(&p.x, p.x); }\n"
         "pub fn see_temp_mut_sibling_ok(p: &mut Pair) -> i32 { return see(&mut p.x, p.y); }\n"
         "pub fn see_weak_read_a_ok(p: &mut Pair) -> i32 { let a = &mut p.x; return see(a, read(a)); }\n"
         "pub fn assign_read_self_ok(p: &mut Pair) { p.x = read(&p.x); }\n"
         "pub fn assign_bump_self_ok(p: &mut Pair) { p.x = bump(&mut p.x); }\n"),
        ("res-local-read-ok",
         "pub type Pair = { x: i32, y: i32 };\n"
         "pub type Outer = { a: Pair, b: Pair };\n"
         "pub fn local_read_after_mut_ok(p: &mut Pair) -> i32 { let mut n = 1; let r = &mut n; *r = 2; let m = n; return m; }\n"
         "pub fn local_sibling_field_read_ok(p: &mut Pair) -> i32 { let mut n = Pair { x: 1, y: 2 }; let r = &mut n.x; let m = n.y; *r = 3; return m; }\n"
         "pub fn local_paren_sibling_ok(p: &mut Pair) -> i32 { let mut n = Pair { x: 1, y: 2 }; let r = &mut n.x; let m = ((n)).y; *r = 3; return m; }\n"
         "pub fn local_mid_paren_sibling_ok(p: &mut Outer) -> i32 { let mut n = Outer { a: Pair { x: 1, y: 2 }, b: Pair { x: 3, y: 4 } }; let r = &mut n.a.x; let m = (n.a).y + (n.b).x; *r = 5; return m; }\n"),
    )
    res_emitted = {}
    for label, src_t in res_v1_probes:
        rdir = root / label
        rdir.mkdir()
        f0_in = rdir / "f0-emit.bundle"
        f0_in.write_bytes(build_bundle("emit", v2_base_ctx, source=src_t))
        f0_out = rdir / "f0-emit.json"
        _parse_driver_stdout(recorder.run(
            [copied, "--input", f0_in, "--output", f0_out, "--fuel", "20000000"],
            expected=0,
            kind="execution_failure",
            cwd=standalone,
            env={**os.environ, "PATH": ""},
        ), f"{label}:f0-emit")
        f0_obj = _parse_strict_json(f0_out.read_bytes(), f"{label}:f0-emit")
        s0_in = rdir / "s0-emit.bundle"
        s0_in.write_bytes(build_bundle("emit", v2_s0_ctx, source=src_t))
        s0_text = recorder.run([binary, "interface", s0_in], expected=0, kind="decision_mismatch", separate_stderr=True)
        s0_obj = _parse_strict_json(s0_text.encode("utf-8"), f"{label}:s0-emit")
        if f0_obj.get("status") != "ok" or f0_obj["cappui"] != s0_obj["cappui"] or f0_obj["interface_sha256"] != s0_obj["interface_sha256"]:
            raise LexerFailure("outcome_mismatch", f"{label}: F0 vs Stage 0 resource-v1 cappui mismatch\nF0={f0_obj.get('cappui')!r}\nS0={s0_obj.get('cappui')!r}")
        res_emitted[label] = f0_obj
        # Cross-read: Stage 0 reads F0's output, F0 reads Stage 0's output
        chk_s0_in = rdir / "s0-chk.bundle"
        chk_s0_in.write_bytes(build_bundle("check", {**v2_base_ctx, "source_sha256": f0_obj["source_sha256"]}, cappui=f0_obj["cappui"], check=f0_obj["check"]))
        chk_s0_obj = _parse_strict_json(recorder.run([binary, "interface", chk_s0_in], expected=0, kind="decision_mismatch", separate_stderr=True).encode("utf-8"), f"{label}:s0-chk")
        if chk_s0_obj.get("status") != "ok" or chk_s0_obj.get("canonical_cappui") != f0_obj["cappui"]:
            raise LexerFailure("outcome_mismatch", f"{label}: Stage 0 CHECK failed on F0 output")
        chk_f0_in = rdir / "f0-chk.bundle"
        chk_f0_in.write_bytes(build_bundle("check", {**v2_s0_ctx, "source_sha256": s0_obj["source_sha256"]}, cappui=s0_obj["cappui"], check=s0_obj["check"]))
        chk_f0_out = rdir / "f0-chk.json"
        _parse_driver_stdout(recorder.run(
            [copied, "--input", chk_f0_in, "--output", chk_f0_out, "--fuel", "20000000"],
            expected=0,
            kind="execution_failure",
            cwd=standalone,
            env={**os.environ, "PATH": ""},
        ), f"{label}:f0-chk")
        chk_f0_obj = _parse_strict_json(chk_f0_out.read_bytes(), f"{label}:f0-chk")
        if chk_f0_obj.get("status") != "ok" or chk_f0_obj.get("canonical_cappui") != s0_obj["cappui"]:
            raise LexerFailure("outcome_mismatch", f"{label}: F0 CHECK failed on Stage 0 output")

    res_v1_emit_neg = (
        ("res-write-outside-domain", "pub type Pair = { x: i32, y: i32 };\npub fn f(p: &mut Pair) writes(p.x) { p.y = 1; }\n", [], [], False, "semantic_mismatch", "E1012"),
        ("res-write-through-shared", "pub type Pair = { x: i32, y: i32 };\npub fn f(p: &Pair) { p.x = 1; }\n", [], [], False, "semantic_mismatch", "E1012"),
        ("res-dangling-local-ref", "pub fn f(p: &i32) -> &i32 ensures borrows { return <- p; } { let x = 1; return &x; }\n", [], [], False, "semantic_mismatch", "E1012"),
        ("res-exclusive-from-shared", "pub type Pair = { x: i32, y: i32 };\npub fn f(p: &Pair) -> &mut i32 ensures borrows { return <- p.x; } { return &mut p.x; }\n", [], [], False, "semantic_mismatch", "E1012"),
        ("res-overlapping-d077", "pub type Pair = { x: i32, y: i32 };\npub type Both = { a: &mut i32, b: &i32 };\npub fn f(p: &mut Pair) -> Both ensures borrows { return.a <- p.x; return.b <- p.x; } { return Both { a: &mut p.x, b: &p.x }; }\n", [], [], False, "semantic_mismatch", "E1012"),
        ("res-missing-ensures-borrows", "pub type Pair = { x: i32, y: i32 };\npub fn f(p: &Pair) -> &i32 { return &p.x; }\n", [], [], False, "unsupported_feature", "E0002"),
        ("res-ref-in-class-unsup", "pub class C { pub r: &i32 }\n", [], [], False, "unsupported_feature", "E0002"),
        ("res-ref-in-union-unsup", "pub type U = union { r: &i32 };\n", [], [], False, "unsupported_feature", "E0002"),
        ("res-ref-to-ref-unsup", "pub fn f(r: &&i32) -> i32 { return 1; }\n", [], [], False, "unsupported_feature", "E0002"),
        ("res-slice-i32-unsup", "pub fn f(s: &[i32]) -> i32 { return 1; }\n", [], [], False, "unsupported_feature", "E0002"),
        ("res-qual-ref-unexpected", "import dep_a::core as a;\npub fn f(x: &a::T) -> i32 { return 1; }\n", [("dep_a", "dep:alpha")], ["dep:alpha::other"], False, "semantic_mismatch", "E1012"),
        ("res-qual-ref-expected", "import dep_a::core as a;\npub fn f(x: &a::T) -> i32 { return 1; }\n", [("dep_a", "dep:alpha")], ["dep:alpha::core"], False, "unsupported_feature", "E0002"),
        ("res-dep-missing-item", "import root::dep as d;\npub fn f(x: d::Zz) -> i32 { return 1; }\n", [], ["root::dep"], True, "semantic_mismatch", "E1012"),
        # PR #340 Lane A review regressions: call-site write propagation & live borrow conflict detection
        ("res-call-writes-empty", "pub type Pair = { x: i32, y: i32 };\npub fn g(q: &mut Pair) writes(q.y) { q.y = 0; }\npub fn f(p: &mut Pair) writes() { g(p); }\n", [], [], False, "semantic_mismatch", "E1012"),
        ("res-call-writes-disjoint", "pub type Pair = { x: i32, y: i32 };\npub fn g(q: &mut Pair) writes(q.y) { q.y = 0; }\npub fn f(p: &mut Pair) writes(p.x) { g(p); }\n", [], [], False, "semantic_mismatch", "E1012"),
        ("res-call-writes-default", "pub type Pair = { x: i32, y: i32 };\npub fn g(q: &mut Pair) { q.y = 0; }\npub fn f(p: &mut Pair) writes(p.x) { g(p); }\n", [], [], False, "semantic_mismatch", "E1012"),
        ("res-call-aliasing-mut", "pub type Pair = { x: i32, y: i32 };\npub fn g(a: &mut i32, b: &i32) -> i32 { return *b; }\npub fn f(p: &mut Pair) -> i32 { return g(&mut p.x, &p.x); }\n", [], [], False, "semantic_mismatch", "E1012"),
        ("res-live-borrow-write-conflict", "pub type Pair = { x: i32, y: i32 };\npub fn f(p: &mut Pair) -> i32 { let a = &p.x; p.x = 1; return *a; }\n", [], [], False, "semantic_mismatch", "E1012"),
        ("res-two-overlapping-mut-borrows", "pub type Pair = { x: i32, y: i32 };\npub fn f(p: &mut Pair) { let a = &mut p.x; let b = &mut p.x; *a = 1; *b = 2; }\n", [], [], False, "semantic_mismatch", "E1012"),
        ("res-write-then-return-ref", "pub type Pair = { x: i32, y: i32 };\npub fn f(p: &mut Pair) -> &i32 ensures borrows { return <- p.x; } { let a = &p.x; p.x = 1; return a; }\n", [], [], False, "semantic_mismatch", "E1012"),
        ("res-call-invalidates-live-borrow", "pub type Pair = { x: i32, y: i32 };\npub fn g(q: &mut Pair) { q.x = 0; }\npub fn f(p: &mut Pair) -> i32 { let a = &p.x; g(p); return *a; }\n", [], [], False, "semantic_mismatch", "E1012"),
        # PR #340 r2 regressions: exclusive transfer write-domain check, reassignable ref local E0002, field read conflict
        ("res-mut-reborrow-writes-empty", "pub type Pair = { x: i32, y: i32 };\npub fn f(p: &mut Pair) writes() { let a = &mut p.x; }\n", [], [], False, "semantic_mismatch", "E1012"),
        ("res-mut-move-writes-narrow", "pub type Pair = { x: i32, y: i32 };\npub fn f(p: &mut Pair) writes(p.x) { let a = p; a.x = 1; }\n", [], [], False, "semantic_mismatch", "E1012"),
        ("res-mut-ref-local-unsup", "pub type Pair = { x: i32, y: i32 };\npub fn f(p: &mut Pair) { let mut z = 0; let mut a = &mut z; a = &mut p.y; *a = 1; }\n", [], [], False, "unsupported_feature", "E0002"),
        ("res-sub-borrow-read-same-conflict", "pub type Pair = { x: i32, y: i32 };\npub fn f(p: &mut Pair) { let a = &mut p.x; let y = p.x; *a = y; }\n", [], [], False, "semantic_mismatch", "E1012"),
        # PR #340 r3 regressions: active exclusive loans from earlier call arg or assignment LHS (Issue #330)
        ("res-call-arg-active-loan-reborrow", "pub type Pair = { x: i32, y: i32 };\npub fn set(a: &mut i32, y: i32) { *a = y; }\npub fn f(p: &mut Pair) { set(&mut p.x, p.x); }\n", [], [], False, "semantic_mismatch", "E1012"),
        ("res-call-arg-active-loan-local", "pub type Pair = { x: i32, y: i32 };\npub fn set(a: &mut i32, y: i32) { *a = y; }\npub fn g(p: &mut Pair) { let a = &mut p.x; set(a, p.x); }\n", [], [], False, "semantic_mismatch", "E1012"),
        ("res-assign-lhs-active-loan", "pub type Pair = { x: i32, y: i32 };\npub fn h(p: &mut Pair) { let a = &mut p.x; *a = p.x; }\n", [], [], False, "semantic_mismatch", "E1012"),
        ("res-writeback-shared-then-use", "pub type Pair = { x: i32, y: i32 };\npub fn f(p: &mut Pair) -> i32 { let a = &p.x; p.x = *a + 1; return *a; }\n", [], [], False, "semantic_mismatch", "E1012"),
        ("res-writeback-mut-then-use", "pub type Pair = { x: i32, y: i32 };\npub fn g(p: &mut Pair) -> i32 { let a = &mut p.x; p.x = *a; return *a; }\n", [], [], False, "semantic_mismatch", "E1012"),
        # PR #340 Lane B fuzz regressions: loop back-edge borrow invalidation
        ("res-loop-backedge-a", "pub type O = { x: i32, y: i32 };\npub fn a(p: &mut O) { let s = &p.x; let mut i = 0; while i < 2 { p.x = *s; i = i + 1; } }\n", [], [], False, "semantic_mismatch", "E1012"),
        ("res-loop-backedge-b", "pub type O = { x: i32, y: i32 };\npub fn b(p: &mut O) { let s = &p.x; let mut i = 0; while i < 2 { i = i + *s; p.x = 3; } }\n", [], [], False, "semantic_mismatch", "E1012"),
        ("res-loop-backedge-c", "pub type O = { x: i32, y: i32 };\npub fn c(p: &mut O) { let r = &mut p.x; let mut i = 0; while i < 2 { *r = 1; i = p.x + 1; } }\n", [], [], False, "semantic_mismatch", "E1012"),
        ("res-loop-backedge-d", "pub type O = { x: i32, y: i32 };\npub fn d(p: &mut O) { let s = &p.x; while *s < 2 { p.x = 5; } }\n", [], [], False, "semantic_mismatch", "E1012"),
        # PR #340 r4 regressions: nested call arg lock (g), 2-level overlap, and ref-returning calls fail-closed E0002
        ("res-nested-call-active-lock", "pub type O = { x: i32, y: i32 };\nfn set(a: &mut i32, y: i32) { *a = y; }\nfn get(a: &i32) -> i32 { return *a; }\npub fn g(p: &mut O) { let r = &mut p.x; set(r, get(r)); }\n", [], [], False, "semantic_mismatch", "E1012"),
        ("res-nested-field-active-lock", "pub type I = { u: i32, v: i32 };\npub type O = { x: i32, y: i32, i: I };\nfn set(a: &mut i32, y: i32) { *a = y; }\npub fn h_bad(p: &mut O) { set(&mut p.i.u, p.i.u); }\n", [], [], False, "semantic_mismatch", "E1012"),
        # PR #340 r5 regressions: shared call-arg lock, weakened exclusive source lock, and derived LHS vs parent read
        ("res-shared-arg-nested-bump", "pub type Pair = { x: i32, y: i32 };\nfn see(p: &i32, y: i32) -> i32 { return *p + y; }\nfn bump(p: &mut i32) -> i32 { *p = *p + 1; return *p; }\npub fn f(p: &mut Pair) -> i32 { return see(&p.x, bump(&mut p.x)); }\n", [], [], False, "semantic_mismatch", "E1012"),
        ("res-shared-local-nested-bump", "pub type Pair = { x: i32, y: i32 };\nfn see(p: &i32, y: i32) -> i32 { return *p + y; }\nfn bump(p: &mut i32) -> i32 { *p = *p + 1; return *p; }\npub fn f(p: &mut Pair) -> i32 { let r = &p.x; return see(r, bump(&mut p.x)); }\n", [], [], False, "semantic_mismatch", "E1012"),
        ("res-weakened-mut-arg-parent-read", "pub type Pair = { x: i32, y: i32 };\nfn see(p: &i32, y: i32) -> i32 { return *p + y; }\npub fn f(p: &mut Pair) -> i32 { let a = &mut p.x; return see(a, p.x); }\n", [], [], False, "semantic_mismatch", "E1012"),
        ("res-weakened-mut-arg-nested-bump", "pub type Pair = { x: i32, y: i32 };\nfn see(p: &i32, y: i32) -> i32 { return *p + y; }\nfn bump(p: &mut i32) -> i32 { *p = *p + 1; return *p; }\npub fn f(p: &mut Pair) -> i32 { let a = &mut p.x; return see(a, bump(a)); }\n", [], [], False, "semantic_mismatch", "E1012"),
        ("res-deref-lhs-read-parent-call", "pub type Pair = { x: i32, y: i32 };\nfn read(p: &i32) -> i32 { return *p; }\npub fn f(p: &mut Pair) { let a = &mut p.x; *a = read(&p.x); }\n", [], [], False, "semantic_mismatch", "E1012"),
        # PR #340 r6 regressions: temporary &mut weakened to & must keep ownerless exclusive lock
        ("res-temp-mut-weak-parent-read", "pub type Pair = { x: i32, y: i32 };\nfn see(p: &i32, y: i32) -> i32 { return *p + y; }\npub fn f(p: &mut Pair) -> i32 { return see(&mut p.x, p.x); }\n", [], [], False, "semantic_mismatch", "E1012"),
        ("res-temp-mut-weak-nested-read", "pub type Pair = { x: i32, y: i32 };\nfn see(p: &i32, y: i32) -> i32 { return *p + y; }\nfn read(p: &i32) -> i32 { return *p; }\npub fn f(p: &mut Pair) -> i32 { return see(&mut p.x, read(&p.x)); }\n", [], [], False, "semantic_mismatch", "E1012"),
        ("res-temp-mut-weak-local-read", "fn see(p: &i32, y: i32) -> i32 { return *p + y; }\npub fn f() -> i32 { let mut x = 1; return see(&mut x, x); }\n", [], [], False, "semantic_mismatch", "E1012"),
        # PR #340 Lane B 8000-fn fuzz regressions: whole-local & local-field reads while exclusively borrowed
        ("res-local-scalar-read-while-mut", "pub type O = { x: i32, y: i32 };\npub fn a(p: &mut O) -> i32 { let mut n = 1; let r = &mut n; let m = n; *r = 2; return m; }\n", [], [], False, "semantic_mismatch", "E1012"),
        ("res-local-scalar-if-read-while-mut", "pub type O = { x: i32, y: i32 };\npub fn b(p: &mut O) -> i32 { let mut n = 1; let r = &mut n; if n == 1 { *r = 3; } return n; }\n", [], [], False, "semantic_mismatch", "E1012"),
        ("res-local-scalar-while-read-while-mut", "pub type O = { x: i32, y: i32 };\npub fn c(p: &mut O) -> i32 { let mut n = 1; let r = &mut n; while n < 1 { *r = 3; } return n; }\n", [], [], False, "semantic_mismatch", "E1012"),
        ("res-local-record-read-while-mut", "pub type O = { x: i32, y: i32 };\npub fn d(p: &mut O) -> i32 { let mut n = O { x: 1, y: 2 }; let r = &mut n; let q = n; r.x = 3; return q.x; }\n", [], [], False, "semantic_mismatch", "E1012"),
        ("res-local-field-read-while-mut", "pub type O = { x: i32, y: i32 };\npub fn e(p: &mut O) -> i32 { let mut n = O { x: 1, y: 2 }; let r = &mut n.x; let m = n.x; *r = 3; return m; }\n", [], [], False, "semantic_mismatch", "E1012"),
        ("res-local-paren-same-field-while-mut", "pub type O = { x: i32, y: i32 };\npub fn e2(p: &mut O) -> i32 { let mut n = O { x: 1, y: 2 }; let r = &mut n.x; let m = ((n)).x; *r = 3; return m; }\n", [], [], False, "semantic_mismatch", "E1012"),
        ("res-local-call-field-while-mut", "pub type O = { x: i32, y: i32 };\nfn id_o(v: O) -> O { return v; }\npub fn e3(p: &mut O) -> i32 { let mut n = O { x: 1, y: 2 }; let r = &mut n.x; let m = id_o(n).y; *r = 3; return m; }\n", [], [], False, "semantic_mismatch", "E1012"),
        ("res-local-mid-paren-same-field-while-mut", "pub type P = { x: i32, y: i32 };\npub type O = { a: P, b: P };\npub fn e4(p: &mut O) -> i32 { let mut n = O { a: P { x: 1, y: 2 }, b: P { x: 3, y: 4 } }; let r = &mut n.a.x; let m = (n.a).x; *r = 5; return m; }\n", [], [], False, "semantic_mismatch", "E1012"),
        ("res-local-mid-call-field-while-mut", "pub type P = { x: i32, y: i32 };\npub type O = { a: P, b: P };\nfn id_p(v: P) -> P { return v; }\npub fn e5(p: &mut O) -> i32 { let mut n = O { a: P { x: 1, y: 2 }, b: P { x: 3, y: 4 } }; let r = &mut n.a.x; let m = id_p(n.a).y; *r = 5; return m; }\n", [], [], False, "semantic_mismatch", "E1012"),
    )
    for label, src_t, aliases, dep_mods, attach_dep, category, code in res_v1_emit_neg:
        rdir = root / label
        rdir.mkdir()
        deps_l = [{"module": m, "sha256": (dep_sha if attach_dep else dummy_sha)} for m in dep_mods]
        b_f0 = _with_aliases(build_bundle("emit", {**v2_base_ctx, "deps": deps_l}, source=src_t), aliases)
        b_s0 = _with_aliases(build_bundle("emit", {**v2_s0_ctx, "deps": deps_l}, source=src_t), aliases)
        if attach_dep:
            b_f0 = _with_dep_iface(b_f0, "root::dep", dep_sha, dep_block, "valid")
            b_s0 = _with_dep_iface(b_s0, "root::dep", dep_sha, dep_block, "valid")
        exp_exit = 2 if category == "unsupported_feature" else 1
        f0_in = rdir / "f0.bundle"
        f0_in.write_bytes(b_f0)
        f0_out = rdir / "f0.json"
        f0_res = _parse_driver_stdout(recorder.run(
            [copied, "--input", f0_in, "--output", f0_out, "--fuel", "20000000"],
            expected=exp_exit,
            kind="execution_failure",
            cwd=standalone,
            env={**os.environ, "PATH": ""},
        ), f"{label}:f0")
        f0_err = check_case_output(
            {"id": label, "mode": "emit", "expected": {"status": "error", "category": category, "code": code}},
            f0_res,
            f0_out.read_bytes(),
        )
        if "cappui" in f0_err or "check" in f0_err:
            raise LexerFailure("outcome_mismatch", f"{label}: rejected F0 emit minted cappui/check")
        s0_in = rdir / "s0.bundle"
        s0_in.write_bytes(b_s0)
        s0_obj = _parse_strict_json(recorder.run([binary, "interface", s0_in], expected=exp_exit, kind="decision_mismatch", separate_stderr=True).encode("utf-8"), f"{label}:s0")
        if s0_obj.get("status") != "error" or s0_obj.get("category") != category or s0_obj.get("code") != code:
            raise LexerFailure("outcome_mismatch", f"{label}: Stage 0 returned {s0_obj}, expected {category}/{code}")

    # Slice 3b fail-closed scope boundary probes (F0 E0002 for calls returning references or D077 ref records)
    for label, src_t in (
        ("res-call-ret-mut-ref-unsup", "pub type O = { x: i32, y: i32 };\nfn fx(p: &mut O) -> &mut i32 ensures borrows { return <- p.x; } { return &mut p.x; }\npub fn a(p: &mut O) { let r = fx(p); let s = &mut p.x; let m = *r; }\n"),
        ("res-call-ret-ref-record-unsup", "pub type O = { x: i32, y: i32 };\npub type RR = { a: &mut i32, b: &i32 };\nfn rr(p: &mut O) -> RR ensures borrows { return.a <- p.x; return.b <- p.y; } { return RR { a: &mut p.x, b: &p.y }; }\npub fn c(p: &mut O) { let h = rr(p); p.x = 2; let m = *h.b; }\n"),
    ):
        rdir = root / label
        rdir.mkdir()
        f0_in = rdir / "f0.bundle"
        f0_in.write_bytes(build_bundle("emit", {**v2_base_ctx, "deps": []}, source=src_t))
        f0_out = rdir / "f0.json"
        f0_res = _parse_driver_stdout(recorder.run(
            [copied, "--input", f0_in, "--output", f0_out, "--fuel", "20000000"],
            expected=2,
            kind="execution_failure",
            cwd=standalone,
            env={**os.environ, "PATH": ""},
        ), f"{label}:f0")
        f0_err = check_case_output(
            {"id": label, "mode": "emit", "expected": {"status": "error", "category": "unsupported_feature", "code": "E0002"}},
            f0_res,
            f0_out.read_bytes(),
        )
        if "cappui" in f0_err or "check" in f0_err:
            raise LexerFailure("outcome_mismatch", f"{label}: rejected F0 emit minted cappui/check")

    # Negative CHECK mutations on resource-v1 borrows and writes (differential against Stage 0)
    d077_obj = res_emitted["res-d077-record-leaves"]
    fb_obj = res_emitted["res-field-borrows-and-weaken"]
    res_v1_check_neg = (
        ("res-chk-missing-resource-feat", d077_obj, lambda s: s.replace('"aggregate-v1","resource-v1","scalar-v1"', '"aggregate-v1","scalar-v1"'), "semantic_mismatch", "E1012"),
        ("res-chk-empty-borrows-for-ref", fb_obj, lambda s: s.replace('[{"kind":"shared","param":0,"source_path":[{"i":0,"k":"field"}]}]', '[]', 1), "semantic_mismatch", "E1012"),
        ("res-chk-static-on-i32-ref", fb_obj, lambda s: s.replace('[{"kind":"shared","param":0,"source_path":[{"i":0,"k":"field"}]}]', '[{"kind":"static"}]', 1), "semantic_mismatch", "E1012"),
        ("res-chk-empty-return-path", fb_obj, lambda s: s.replace('"param":0,"source_path"', '"param":0,"return_path":[],"source_path"', 1), "malformed_format", "E0001"),
        ("res-chk-unsorted-borrows", d077_obj, lambda s: s.replace(
            '[{"kind":"shared","param":0,"return_path":[{"i":0,"k":"field"}],"source_path":[{"i":0,"k":"field"}]},{"kind":"exclusive","param":0,"return_path":[{"i":1,"k":"field"}],"source_path":[{"i":1,"k":"field"}]}]',
            '[{"kind":"exclusive","param":0,"return_path":[{"i":1,"k":"field"}],"source_path":[{"i":1,"k":"field"}]},{"kind":"shared","param":0,"return_path":[{"i":0,"k":"field"}],"source_path":[{"i":0,"k":"field"}]}]',
        ), "malformed_format", "E0001"),
        ("res-chk-default-writes-no-mut", fb_obj, lambda s: s.replace('"name":"get_x","ownership":[],"params":["&{x:i32,y:i32}"],"reads":[],"ret":"&i32","visibility":"pub","writes":[]', '"name":"get_x","ownership":[],"params":["&{x:i32,y:i32}"],"reads":[],"ret":"&i32","visibility":"pub","writes":[{"kind":"default"}]'), "semantic_mismatch", "E1012"),
        ("res-chk-writes-redundant-prefix", fb_obj, lambda s: s.replace('"writes":[{"kind":"default"}]', '"writes":[{"kind":"param","param":0,"path":[]},{"kind":"param","param":0,"path":[{"i":0,"k":"field"}]}]', 1), "malformed_format", "E0001"),
        ("res-chk-writes-mixed-default", fb_obj, lambda s: s.replace('"writes":[{"kind":"default"}]', '"writes":[{"kind":"default"},{"kind":"param","param":0,"path":[]}]', 1), "malformed_format", "E0001"),
    )
    for label, base_obj, mut_fn, category, code in res_v1_check_neg:
        mdir = root / label
        mdir.mkdir()
        mcappui = mut_fn(base_obj["cappui"])
        if mcappui == base_obj["cappui"]:
            raise LexerFailure("verification_error", f"{label}: mutation had no effect")
        msha = digest_bytes(mcappui.encode("utf-8"))
        mcheck = base_obj["check"].replace(base_obj["interface_sha256"], msha)
        mctx = {**v2_base_ctx, "source_sha256": base_obj["source_sha256"]}
        mbundle = build_bundle("check", mctx, cappui=mcappui, check=mcheck)
        exp_exit = 2 if category == "unsupported_feature" else 1
        f0_in = mdir / "f0.bundle"
        f0_in.write_bytes(mbundle)
        f0_out = mdir / "f0.json"
        f0_res = _parse_driver_stdout(recorder.run(
            [copied, "--input", f0_in, "--output", f0_out, "--fuel", "20000000"],
            expected=exp_exit,
            kind="execution_failure",
            cwd=standalone,
            env={**os.environ, "PATH": ""},
        ), f"{label}:f0")
        check_case_output(
            {"id": label, "mode": "check", "expected": {"status": "error", "category": category, "code": code}},
            f0_res,
            f0_out.read_bytes(),
        )
        s0_obj = _parse_strict_json(recorder.run([binary, "interface", f0_in], expected=exp_exit, kind="decision_mismatch", separate_stderr=True).encode("utf-8"), f"{label}:s0")
        if s0_obj.get("status") != "error" or s0_obj.get("category") != category or s0_obj.get("code") != code:
            raise LexerFailure("outcome_mismatch", f"{label}: Stage 0 returned {s0_obj}, expected {category}/{code}")

    # Slice 3c: linear concepts, +C/~C capabilities, destructors, ownership summaries, and local disjoint-borrow regression
    slice3c_probes = (
        ("slice3c-concepts-caps-ok", "none-v1",
         "pub linear concept Live {}\npub class Ticket {}\npub type Pair = { t: Ticket +Live, n: i32 };\n"
         "pub class Holder { priv p: Pair, pub k: u8 }\npub fn f(x: i32) -> i32 { return x; }\n"
         "pub fn n(p: &Pair) -> i32 { return p.n; }\n"),
        ("slice3c-destructors-ok", "none-v1",
         "pub type P = { n: i32 };\npub class Guard {\n    priv n: i32,\n    drop(&mut self) { self.n = 0; }\n}\n"
         "pub class Outer {\n    pub g: Guard,\n    drop(&mut self) { }\n}\n"
         "pub fn make(n: i32) -> Guard { return Guard { n: n }; }\npub fn eat(g: Guard) { }\n"
         "pub fn peek(g: &Guard) -> i32 { return g.n; }\npub fn wrap(n: i32) -> Outer { return Outer { g: make(n) }; }\n"
         "pub fn p(x: i32) -> P { return P { n: x }; }\n"),
        ("slice3c-ownership-ok", "none-v1",
         "pub linear concept Live {}\npub class Ticket {}\npub type Pair = { t: Ticket +Live, n: i32 };\n"
         "type Two = { slot: Ticket +Live, keep: Ticket +Live };\n"
         "pub fn keep(t: Ticket +Live) -> Ticket +Live { return t; }\n"
         "pub fn wrap(t: Ticket +Live, n: i32) -> Pair { return Pair { t: t, n: n }; }\n"
         "pub fn pick(p: Pair) -> Ticket +Live { return p.t; }\n"
         "pub fn swap(p: &mut Pair, t: Ticket +Live) -> Ticket +Live ensures ownership { return <- p.t; p.t <- t; }"
         " { return replace(&mut p.t, t); }\n"
         "pub fn touch(p: &mut Pair) { p.n = 1; }\n"
         "pub fn rotate(s: &mut Two, t: Ticket +Live) -> Ticket +Live ensures ownership { return <- s.slot; s.slot <- t; }"
         " { return replace(&mut s.slot, t); }\n"),
        ("slice3c-variant-routes-ok", "none-v1",
         "pub linear concept Live {}\npub class Ticket {}\ntype Two = union { a: Ticket +Live, b: Ticket +Live };\n"
         "pub class Either {\n    priv tag: i32,\n    priv payload: Two,\n"
         "    invariant((self.tag == 2 && active(self.payload.a)) || (self.tag == -1 && active(self.payload.b)))\n"
         "    pub match { A: a, B: b }\n}\n"
         "pub fn left(t: Ticket +Live) -> Either ensures ownership { return.payload.a <- t; }"
         " { return Either { tag: 2, payload: Two { a: t } }; }\n"
         "pub fn unwrap(e: Either) -> Ticket +Live ensures ownership { return <- e.payload.a; return <- e.payload.b; }"
         " { match e { A(x) => { return x; }, B(y) => { return y; } }; }\n"
         "pub fn pick(t: Ticket +Live, l: bool) -> Either ensures ownership { return.payload.a <- t; return.payload.b <- t; }"
         " { if l { return Either { tag: 2, payload: Two { a: t } }; } return Either { tag: -1, payload: Two { b: t } }; }\n"),
        ("slice3c-trusted-caps-ok", "linear-cap-v1",
         "pub linear concept Live {}\npub linear concept Used {}\npub class Ticket {}\n"
         "pub type Hold = { t: Ticket +Live, n: i32 };\n"
         "unsafe extern fn issue_raw() -> Ticket +Live +Used;\n"
         "unsafe extern fn burn(t: Ticket +Live ~Used) -> Ticket +Live;\n"
         "unsafe extern fn release_raw(ticket: Ticket ~Live);\n"
         "pub fn issue() -> Ticket +Live +Used { unsafe { return issue_raw(); } }\n"
         "pub fn spend(t: Ticket +Live ~Used) -> Ticket +Live { unsafe { return burn(t); } }\n"
         "pub fn release(ticket: Ticket ~Live) { unsafe { release_raw(ticket); } }\n"
         "pub fn eat(h: Hold) ensures ownership { consume h.t ~Live; } { release(h.t); }\n"),
        ("slice3c-local-disjoint-borrow-ok", "none-v1",
         "pub type Pair = { x: i32, y: i32 };\n"
         "pub fn disjoint_local(p: &mut Pair) -> i32 {\n"
         "    let mut loc = Pair { x: p.x, y: p.y };\n"
         "    let a = &mut loc.x;\n"
         "    let b = &mut loc.y;\n"
         "    *b = 5;\n"
         "    *a = 6;\n"
         "    return loc.x + loc.y;\n"
         "}\n"),
        ("slice3c-if-both-consume-ok", "linear-cap-v1",
         "pub linear concept Live {}\npub class Ticket {}\nunsafe extern fn burn(t: Ticket ~Live);\n"
         "pub fn useit(t: Ticket ~Live, b: bool) { if b { unsafe { burn(t); } } else { unsafe { burn(t); } } }\n"),
        ("slice3c-forward-linear-call-ok", "none-v1",
         "pub linear concept Live {}\npub class Ticket {}\n"
         "pub fn relay(t: Ticket +Live) -> Ticket +Live { return keep(t); }\n"
         "pub fn relay_priv(t: Ticket +Live) -> Ticket +Live { return keep_priv(t); }\n"
         "pub fn keep(t: Ticket +Live) -> Ticket +Live { return t; }\n"
         "fn keep_priv(t: Ticket +Live) -> Ticket +Live { return t; }\n"),
        ("slice3c-match-ret-then-consume-ok", "linear-cap-v1",
         "pub linear concept Live {}\npub class Ticket {}\nunsafe extern fn burn(t: Ticket ~Live);\n"
         "type U = union { a: i32, b: i32 };\n"
         "pub class V { priv tag: u8, priv payload: U, invariant((self.tag == 0 && active(self.payload.a)) || (self.tag == 1 && active(self.payload.b))) pub match { A: a, B: b } }\n"
         "pub fn f(t: Ticket ~Live, v: V) { match v { A(x) => {}, B(y) => { unsafe { burn(t); } return; } }; unsafe { burn(t); } }\n"),
        ("slice3c-two-leaf-record-consume-ok", "linear-cap-v1",
         "pub linear concept Live {}\npub class Ticket {}\nunsafe extern fn burn(t: Ticket ~Live);\n"
         "unsafe extern fn issue() -> Ticket +Live;\n"
         "pub type Two = { a: Ticket +Live, b: Ticket +Live };\n"
         "fn kill(t: Ticket ~Live) { unsafe { burn(t); } }\n"
         "fn mk() -> Ticket +Live { unsafe { return issue(); } }\n"
         "fn peekt(t: &Ticket) { }\n"
         "pub fn c(t: Ticket ~Live, u: Ticket ~Live) { let z = Two { a: t, b: u }; kill(z.a); peekt(&z.b); kill(z.b); }\n"
         "pub fn d(z: Two) ensures ownership { consume z.a ~Live; consume z.b ~Live; } { kill(z.a); kill(z.b); }\n"
         "pub fn r(t: Ticket ~Live, u: Ticket ~Live) { let mut z = Two { a: t, b: u }; kill(z.a); z.a = mk(); kill(z.a); kill(z.b); }\n"
         "pub fn br(t: Ticket ~Live, u: Ticket ~Live, b: bool) { let z = Two { a: t, b: u }; if b { let a = z.a; kill(a); kill(z.b); return; } kill(z.a); kill(z.b); }\n"),
        ("slice3c-while-zero-iter-and-match-leaf-ok", "linear-cap-v1",
         "pub linear concept Live {}\npub class Ticket {}\nunsafe extern fn burn(t: Ticket ~Live);\n"
         "pub type Two = { a: Ticket +Live, b: Ticket +Live };\n"
         "type U = union { a: i32, b: i32 };\n"
         "pub class V { priv tag: u8, priv payload: U, invariant((self.tag == 0 && active(self.payload.a)) || (self.tag == 1 && active(self.payload.b))) pub match { A: a, B: b } }\n"
         "fn kill(t: Ticket ~Live) { unsafe { burn(t); } }\n"
         "pub fn wf_ok(t: Ticket ~Live) { while false { unsafe { burn(t); } } unsafe { burn(t); } }\n"
         "pub fn wf_rec_ok(t: Ticket ~Live, u: Ticket ~Live) { let z = Two { a: t, b: u }; while false { kill(z.a); } kill(z.a); kill(z.b); }\n"
         "pub fn wc_ret_ok(t: Ticket ~Live, c: bool) { while c { unsafe { burn(t); } return; } unsafe { burn(t); } }\n"
         "pub fn match_both_leaf_ok(t: Ticket ~Live, u: Ticket ~Live, v: V) { let z = Two { a: t, b: u }; match v { A(x) => { kill(z.a); }, B(y) => { kill(z.a); } }; kill(z.b); }\n"
         "pub fn while_leaf_ret_ok(t: Ticket ~Live, u: Ticket ~Live, c: bool) { let z = Two { a: t, b: u }; while c { let a = z.a; kill(a); kill(z.b); return; } kill(z.a); kill(z.b); }\n"
         "pub fn while_leaf_putback_ok(t: Ticket ~Live, u: Ticket ~Live, c: bool) { let mut z = Two { a: t, b: u }; while c { let a = z.a; z.a = a; } kill(z.a); kill(z.b); }\n"
         "pub fn while_false_leaf_move_ok(t: Ticket ~Live, u: Ticket ~Live) { let z = Two { a: t, b: u }; while false { let a = z.a; } kill(z.a); kill(z.b); }\n"
         "pub fn swap_both_arms_ok(t: Ticket +Live, u: Ticket +Live, c: bool) -> Two ensures ownership { return.a <- u; return.b <- t; } { let mut z = Two { a: t, b: u }; if c { let a = z.a; let b = z.b; z.a = b; z.b = a; } else { let a = z.a; let b = z.b; z.a = b; z.b = a; } return z; }\n"),
    )
    s3c_emitted = {}
    for label, trust_b, src_t in slice3c_probes:
        rdir = root / label
        rdir.mkdir()
        f0_ctx = {**v2_base_ctx, "trust_binding": trust_b}
        s0_ctx = {**v2_s0_ctx, "trust_binding": trust_b}
        f0_in = rdir / "f0-emit.bundle"
        f0_in.write_bytes(build_bundle("emit", f0_ctx, source=src_t))
        f0_out = rdir / "f0-emit.json"
        _parse_driver_stdout(recorder.run(
            [copied, "--input", f0_in, "--output", f0_out, "--fuel", "50000000"],
            expected=0,
            kind="execution_failure",
            cwd=standalone,
            env={**os.environ, "PATH": ""},
        ), f"{label}:f0-emit")
        f0_obj = _parse_strict_json(f0_out.read_bytes(), f"{label}:f0-emit")
        s0_in = rdir / "s0-emit.bundle"
        s0_in.write_bytes(build_bundle("emit", s0_ctx, source=src_t))
        s0_text = recorder.run([binary, "interface", s0_in], expected=0, kind="decision_mismatch", separate_stderr=True)
        s0_obj = _parse_strict_json(s0_text.encode("utf-8"), f"{label}:s0-emit")
        if f0_obj.get("status") != "ok" or f0_obj["cappui"] != s0_obj["cappui"] or f0_obj["interface_sha256"] != s0_obj["interface_sha256"]:
            raise LexerFailure("outcome_mismatch", f"{label}: F0 vs Stage 0 Slice 3c cappui mismatch\nF0={f0_obj.get('cappui')!r}\nS0={s0_obj.get('cappui')!r}")
        s3c_emitted[label] = (f0_obj, f0_ctx)
        # Cross-read CHECK in both directions
        chk_s0_in = rdir / "s0-chk.bundle"
        chk_s0_in.write_bytes(build_bundle("check", {**f0_ctx, "source_sha256": f0_obj["source_sha256"]}, cappui=f0_obj["cappui"], check=f0_obj["check"]))
        chk_s0_obj = _parse_strict_json(recorder.run([binary, "interface", chk_s0_in], expected=0, kind="decision_mismatch", separate_stderr=True).encode("utf-8"), f"{label}:s0-chk")
        if chk_s0_obj.get("status") != "ok" or chk_s0_obj.get("canonical_cappui") != f0_obj["cappui"]:
            raise LexerFailure("outcome_mismatch", f"{label}: Stage 0 CHECK failed on F0 output")
        chk_f0_in = rdir / "f0-chk.bundle"
        chk_f0_in.write_bytes(build_bundle("check", {**s0_ctx, "source_sha256": s0_obj["source_sha256"]}, cappui=s0_obj["cappui"], check=s0_obj["check"]))
        chk_f0_out = rdir / "f0-chk.json"
        _parse_driver_stdout(recorder.run(
            [copied, "--input", chk_f0_in, "--output", chk_f0_out, "--fuel", "50000000"],
            expected=0,
            kind="execution_failure",
            cwd=standalone,
            env={**os.environ, "PATH": ""},
        ), f"{label}:f0-chk")
        chk_f0_obj = _parse_strict_json(chk_f0_out.read_bytes(), f"{label}:f0-chk")
        if chk_f0_obj.get("status") != "ok" or chk_f0_obj.get("canonical_cappui") != s0_obj["cappui"]:
            raise LexerFailure("outcome_mismatch", f"{label}: F0 CHECK failed on Stage 0 output")

    slice3c_emit_neg = (
        ("slice3c-private-concept-leak", "none-v1", "linear concept Live {}\npub class Ticket {}\npub type Pair = { t: Ticket +Live };\n", "unsupported_feature", "E0002"),
        ("slice3c-linear-extern-bare", "none-v1", "pub linear concept Live {}\npub class Ticket {}\nextern fn release(t: Ticket ~Live);\npub fn eat(t: Ticket ~Live) { release(t); }\n", "unsupported_feature", "E0002"),
        ("slice3c-empty-destructor", "none-v1", "pub class G {\n    drop(&mut self) { }\n}\npub fn f(x: i32) -> i32 { return x; }\n", "unsupported_feature", "E0002"),
        ("slice3c-trusted-without-binding", "none-v1", "pub linear concept Live {}\npub class Ticket {}\nunsafe extern fn release_raw(t: Ticket ~Live);\npub fn release(t: Ticket ~Live) { unsafe { release_raw(t); } }\n", "semantic_mismatch", "E1012"),
        ("slice3c-binding-without-primitives", "linear-cap-v1", "pub fn f(x: i32) -> i32 { return x; }\n", "semantic_mismatch", "E1012"),
        ("slice3c-unsafe-call-outside-unsafe", "linear-cap-v1", "pub linear concept Live {}\npub class Ticket {}\nunsafe extern fn release_raw(t: Ticket ~Live);\npub fn release(t: Ticket ~Live) { release_raw(t); }\n", "semantic_mismatch", "E1012"),
        ("slice3c-linear-leak", "none-v1", "pub linear concept Live {}\npub class Ticket {}\npub fn leak(t: Ticket +Live) { }\n", "semantic_mismatch", "E1012"),
        ("slice3c-wrong-ensures-own", "none-v1", "pub linear concept Live {}\npub class Ticket {}\npub type Pair = { t: Ticket +Live, n: i32 };\npub fn bad(p: &mut Pair, t: Ticket +Live) -> Ticket +Live ensures ownership { return <- p.t; p.t <- t; } { return t; }\n", "semantic_mismatch", "E1012"),
        ("slice3c-tilde-on-field", "none-v1", "pub linear concept Live {}\npub class Ticket {}\npub type Bad = { t: Ticket ~Live };\n", "semantic_mismatch", "E1012"),
        ("slice3c-dtor-on-copy-class", "none-v1", "pub class Bad { priv n: i32, pub copy, drop(&mut self) { self.n = 0; } }\n", "semantic_mismatch", "E1012"),
        # PR #354 Lane A review regressions (#355 single-branch consume, ambiguous same-type return leaves, direct linear recursion)
        ("slice3c-if-then-only-consume", "linear-cap-v1", "pub linear concept Live {}\npub class Ticket {}\nunsafe extern fn burn(t: Ticket ~Live);\npub fn useit(t: Ticket ~Live, b: bool) { if b { unsafe { burn(t); } } }\n", "semantic_mismatch", "E1012"),
        ("slice3c-if-else-only-consume", "linear-cap-v1", "pub linear concept Live {}\npub class Ticket {}\nunsafe extern fn burn(t: Ticket ~Live);\npub fn useit(t: Ticket ~Live, b: bool) { if b { } else { unsafe { burn(t); } } }\n", "semantic_mismatch", "E1012"),
        ("slice3c-if-then-explicit-empty-else", "linear-cap-v1", "pub linear concept Live {}\npub class Ticket {}\nunsafe extern fn burn(t: Ticket ~Live);\npub fn useit(t: Ticket ~Live, b: bool) { if b { unsafe { burn(t); } } else { } }\n", "semantic_mismatch", "E1012"),
        ("slice3c-ambiguous-same-type-ret", "none-v1", "pub linear concept Live {}\npub class Ticket {}\npub type Pair = { a: Ticket +Live, b: Ticket +Live };\npub fn same(p: Pair) -> Pair { return p; }\n", "semantic_mismatch", "E1012"),
        ("slice3c-direct-linear-recursion", "none-v1", "pub linear concept Live {}\npub class Ticket {}\npub fn keep(t: Ticket +Live) -> Ticket +Live { return keep(t); }\n", "unsupported_feature", "E0002"),
        ("slice3c-match-b-only-consume", "linear-cap-v1", "pub linear concept Live {}\npub class Ticket {}\nunsafe extern fn burn(t: Ticket ~Live);\ntype U = union { a: i32, b: i32 };\npub class V { priv tag: u8, priv payload: U, invariant((self.tag == 0 && active(self.payload.a)) || (self.tag == 1 && active(self.payload.b))) pub match { A: a, B: b } }\npub fn f(t: Ticket ~Live, v: V) { match v { A(x) => {}, B(y) => { unsafe { burn(t); } } }; }\n", "semantic_mismatch", "E1012"),
        ("slice3c-match-b-ret-a-leak", "linear-cap-v1", "pub linear concept Live {}\npub class Ticket {}\nunsafe extern fn burn(t: Ticket ~Live);\ntype U = union { a: i32, b: i32 };\npub class V { priv tag: u8, priv payload: U, invariant((self.tag == 0 && active(self.payload.a)) || (self.tag == 1 && active(self.payload.b))) pub match { A: a, B: b } }\npub fn f(t: Ticket ~Live, v: V) { match v { A(x) => {}, B(y) => { unsafe { burn(t); } return; } }; }\n", "semantic_mismatch", "E1012"),
        # PR #354 Lane B review regressions (default contract vs body, &mut replace without ensures ownership)
        ("slice3c-default-contract-consume-ret-fresh", "linear-cap-v1", "pub linear concept Live {}\npub class Ticket {}\nunsafe extern fn burn(t: Ticket ~Live);\nunsafe extern fn issue() -> Ticket +Live;\nfn kill(t: Ticket ~Live) { unsafe { burn(t); } }\nfn mk() -> Ticket +Live { unsafe { return issue(); } }\npub fn f(t: Ticket +Live) -> Ticket +Live { kill(t); return mk(); }\n", "semantic_mismatch", "E1012"),
        ("slice3c-default-contract-field-consume-ret-fresh", "linear-cap-v1", "pub linear concept Live {}\npub class Ticket {}\nunsafe extern fn burn(t: Ticket ~Live);\nunsafe extern fn issue() -> Ticket +Live;\npub type Pair = { a: Ticket +Live, n: i32 };\nfn kill(t: Ticket ~Live) { unsafe { burn(t); } }\nfn mk() -> Ticket +Live { unsafe { return issue(); } }\npub fn g(p: Pair) -> Ticket +Live { kill(p.a); return mk(); }\n", "semantic_mismatch", "E1012"),
        ("slice3c-mut-replace-consume-no-ensures", "linear-cap-v1", "pub linear concept Live {}\npub class Ticket {}\nunsafe extern fn burn(t: Ticket ~Live);\nunsafe extern fn issue() -> Ticket +Live;\npub type Pair = { a: Ticket +Live, n: i32 };\nfn kill(t: Ticket ~Live) { unsafe { burn(t); } }\nfn mk() -> Ticket +Live { unsafe { return issue(); } }\npub fn h(p: &mut Pair) { let z = replace(&mut p.a, mk()); kill(z); }\n", "semantic_mismatch", "E1012"),
        ("slice3c-mut-replace-return-no-ensures", "linear-cap-v1", "pub linear concept Live {}\npub class Ticket {}\nunsafe extern fn issue() -> Ticket +Live;\npub type Pair = { a: Ticket +Live, n: i32 };\nfn mk() -> Ticket +Live { unsafe { return issue(); } }\npub fn k(p: &mut Pair) -> Ticket +Live { let z = replace(&mut p.a, mk()); return z; }\n", "semantic_mismatch", "E1012"),
        # PR #354 Lane B partial-move regressions (4cfc433 review: whole/nested record move or borrow after moving a linear leaf)
        ("slice3c-partial-move-whole-read", "linear-cap-v1", "pub linear concept Live {}\npub class Ticket {}\nunsafe extern fn burn(t: Ticket ~Live);\npub type Two = { a: Ticket +Live, b: Ticket +Live };\nfn kill(t: Ticket ~Live) { unsafe { burn(t); } }\npub fn f(t: Ticket ~Live, u: Ticket ~Live) { let z = Two { a: t, b: u }; kill(z.a); let w = z; kill(w.b); }\n", "semantic_mismatch", "E1012"),
        ("slice3c-partial-move-whole-borrow", "linear-cap-v1", "pub linear concept Live {}\npub class Ticket {}\nunsafe extern fn burn(t: Ticket ~Live);\npub type Two = { a: Ticket +Live, b: Ticket +Live };\nfn kill(t: Ticket ~Live) { unsafe { burn(t); } }\nfn peek(z: &Two) { }\npub fn f(t: Ticket ~Live, u: Ticket ~Live) { let z = Two { a: t, b: u }; kill(z.a); peek(&z); kill(z.b); }\n", "semantic_mismatch", "E1012"),
        ("slice3c-partial-move-nested-field", "linear-cap-v1", "pub linear concept Live {}\npub class Ticket {}\nunsafe extern fn burn(t: Ticket ~Live);\nunsafe extern fn issue() -> Ticket +Live;\npub type Two = { a: Ticket +Live, b: Ticket +Live };\npub type N = { p: Two, q: Ticket +Live };\nfn kill(t: Ticket ~Live) { unsafe { burn(t); } }\nfn mk() -> Ticket +Live { unsafe { return issue(); } }\npub fn f(t: Ticket ~Live, u: Ticket ~Live) { let z = Two { a: t, b: u }; let n = N { p: z, q: mk() }; kill(n.p.a); let w = n.p; kill(w.b); kill(n.q); }\n", "semantic_mismatch", "E1012"),
        ("slice3c-partial-move-all-leaves-whole-read", "linear-cap-v1", "pub linear concept Live {}\npub class Ticket {}\nunsafe extern fn burn(t: Ticket ~Live);\nunsafe extern fn issue() -> Ticket +Live;\npub type Two = { a: Ticket +Live, b: Ticket +Live };\npub type N = { p: Two, q: Ticket +Live };\nfn kill(t: Ticket ~Live) { unsafe { burn(t); } }\nfn mk() -> Ticket +Live { unsafe { return issue(); } }\npub fn f(t: Ticket ~Live, u: Ticket ~Live) { let z = Two { a: t, b: u }; let n = N { p: z, q: mk() }; kill(n.p.a); kill(n.p.b); kill(n.q); let w = n; }\n", "semantic_mismatch", "E1012"),
        ("slice3c-partial-move-double-field-move", "linear-cap-v1", "pub linear concept Live {}\npub class Ticket {}\nunsafe extern fn burn(t: Ticket ~Live);\npub type Two = { a: Ticket +Live, b: Ticket +Live };\nfn kill(t: Ticket ~Live) { unsafe { burn(t); } }\npub fn f(t: Ticket ~Live, u: Ticket ~Live) { let z = Two { a: t, b: u }; let a = z.a; kill(z.a); kill(z.b); }\n", "semantic_mismatch", "E1012"),
        # PR #354 Lane A while zero-iteration regressions (5f72201 review)
        ("slice3c-while-false-only-consume", "linear-cap-v1", "pub linear concept Live {}\npub class Ticket {}\nunsafe extern fn burn(t: Ticket ~Live);\npub fn f(t: Ticket ~Live) { while false { unsafe { burn(t); } } }\n", "semantic_mismatch", "E1012"),
        ("slice3c-while-false-rec-leaf-only", "linear-cap-v1", "pub linear concept Live {}\npub class Ticket {}\nunsafe extern fn burn(t: Ticket ~Live);\npub type Two = { a: Ticket +Live, b: Ticket +Live };\nfn kill(t: Ticket ~Live) { unsafe { burn(t); } }\npub fn f(t: Ticket ~Live, u: Ticket ~Live) { let z = Two { a: t, b: u }; while false { kill(z.a); } kill(z.b); }\n", "semantic_mismatch", "E1012"),
        ("slice3c-while-cond-ret-only-consume", "linear-cap-v1", "pub linear concept Live {}\npub class Ticket {}\nunsafe extern fn burn(t: Ticket ~Live);\npub fn f(t: Ticket ~Live, c: bool) { while c { unsafe { burn(t); } return; } }\n", "semantic_mismatch", "E1012"),
        ("slice3c-while-backedge-leaf-move", "linear-cap-v1", "pub linear concept Live {}\npub class Ticket {}\nunsafe extern fn burn(t: Ticket ~Live);\npub type Two = { a: Ticket +Live, b: Ticket +Live };\nfn kill(t: Ticket ~Live) { unsafe { burn(t); } }\npub fn f(t: Ticket ~Live, u: Ticket ~Live, b: bool) { let z = Two { a: t, b: u }; while b { let a = z.a; } kill(z.a); kill(z.b); }\n", "semantic_mismatch", "E1012"),
        # PR #354 Lane A one-branch leaf-identity swap regressions (5599f64 review)
        ("slice3c-if-one-branch-swap", "none-v1", "pub linear concept Live {}\npub class Ticket {}\npub type Two = { a: Ticket +Live, b: Ticket +Live };\npub fn f(t: Ticket +Live, u: Ticket +Live, c: bool) -> Two ensures ownership { return.a <- u; return.b <- t; } { let mut z = Two { a: t, b: u }; if c { let a = z.a; let b = z.b; z.a = b; z.b = a; } return z; }\n", "semantic_mismatch", "E1012"),
        ("slice3c-match-one-branch-swap", "none-v1", "pub linear concept Live {}\npub class Ticket {}\npub type Two = { a: Ticket +Live, b: Ticket +Live };\ntype U = union { a: i32, b: i32 };\npub class V { priv tag: u8, priv payload: U, invariant((self.tag == 0 && active(self.payload.a)) || (self.tag == 1 && active(self.payload.b))) pub match { A: a, B: b } }\npub fn f(t: Ticket +Live, u: Ticket +Live, v: V) -> Two ensures ownership { return.a <- u; return.b <- t; } { let mut z = Two { a: t, b: u }; match v { A(x) => { let a = z.a; let b = z.b; z.a = b; z.b = a; }, B(y) => {} }; return z; }\n", "semantic_mismatch", "E1012"),
        ("slice3c-while-swap-backedge", "none-v1", "pub linear concept Live {}\npub class Ticket {}\npub type Two = { a: Ticket +Live, b: Ticket +Live };\npub fn f(t: Ticket +Live, u: Ticket +Live, c: bool) -> Two ensures ownership { return.a <- u; return.b <- t; } { let mut z = Two { a: t, b: u }; while c { let a = z.a; let b = z.b; z.a = b; z.b = a; } return z; }\n", "semantic_mismatch", "E1012"),
    )
    for label, trust_b, src_t, category, code in slice3c_emit_neg:
        rdir = root / label
        rdir.mkdir()
        exp_exit = 2 if category == "unsupported_feature" else 1
        f0_in = rdir / "f0.bundle"
        f0_in.write_bytes(build_bundle("emit", {**v2_base_ctx, "trust_binding": trust_b}, source=src_t))
        f0_out = rdir / "f0.json"
        f0_res = _parse_driver_stdout(recorder.run(
            [copied, "--input", f0_in, "--output", f0_out, "--fuel", "20000000"],
            expected=exp_exit,
            kind="execution_failure",
            cwd=standalone,
            env={**os.environ, "PATH": ""},
        ), f"{label}:f0")
        f0_err = check_case_output(
            {"id": label, "mode": "emit", "expected": {"status": "error", "category": category, "code": code}},
            f0_res,
            f0_out.read_bytes(),
        )
        if "cappui" in f0_err or "check" in f0_err:
            raise LexerFailure("outcome_mismatch", f"{label}: rejected F0 emit minted cappui/check")
        s0_in = rdir / "s0.bundle"
        s0_in.write_bytes(build_bundle("emit", {**v2_s0_ctx, "trust_binding": trust_b}, source=src_t))
        s0_obj = _parse_strict_json(recorder.run([binary, "interface", s0_in], expected=exp_exit, kind="decision_mismatch", separate_stderr=True).encode("utf-8"), f"{label}:s0")
        if s0_obj.get("status") != "error" or s0_obj.get("category") != category or s0_obj.get("code") != code:
            raise LexerFailure("outcome_mismatch", f"{label}: Stage 0 returned {s0_obj}, expected {category}/{code}")

    cap_obj, cap_ctx = s3c_emitted["slice3c-concepts-caps-ok"]
    own_obj, own_ctx = s3c_emitted["slice3c-ownership-ok"]
    dtor_obj, dtor_ctx = s3c_emitted["slice3c-destructors-ok"]
    slice3c_check_neg = (
        ("slice3c-chk-unknown-concept", cap_obj, cap_ctx, lambda s: s.replace("+root::main::Live", "+root::main::Dead", 1), "semantic_mismatch", "E1012"),
        ("slice3c-chk-bare-concept", cap_obj, cap_ctx, lambda s: s.replace("+root::main::Live", "+Live", 1), "malformed_format", "E0001"),
        ("slice3c-chk-tilde-in-field", cap_obj, cap_ctx, lambda s: s.replace("+root::main::Live", "~root::main::Live", 1), "semantic_mismatch", "E1012"),
        ("slice3c-chk-nonlinear-concept", cap_obj, cap_ctx, lambda s: s.replace('"linear":true,"name":"Live"', '"linear":false,"name":"Live"', 1), "unsupported_feature", "E0002"),
        ("slice3c-chk-dtor-on-record", dtor_obj, dtor_ctx, lambda s: s.replace('"destructor":null,"fields":[{"align":4,"name":"n","offset":0,"size":4,"ty":"i32","visibility":"pub"}]', '"destructor":{"deps":[],"writes":[{"kind":"default"}]},"fields":[{"align":4,"name":"n","offset":0,"size":4,"ty":"i32","visibility":"pub"}]', 1), "semantic_mismatch", "E1012"),
        ("slice3c-chk-own-consumed-with-dest", own_obj, own_ctx, lambda s: s.replace('"consumed":[],"dest":{"kind":"return","path":[]},"input_param":0,"input_path":[]', '"consumed":["root::main::Live"],"dest":{"kind":"return","path":[]},"input_param":0,"input_path":[]', 1), "semantic_mismatch", "E1012"),
        ("slice3c-chk-own-uncovered-storage", own_obj, own_ctx, lambda s: s.replace('"name":"swap","ownership":[{"consumed":[],"dest":{"kind":"return","path":[]},"input_param":0,"input_path":[{"i":0,"k":"field"}]},{"consumed":[],"dest":{"kind":"storage","param":0,"path":[{"i":0,"k":"field"}]},"input_param":1,"input_path":[]}],"params":["&mut {t:root::main::Ticket +root::main::Live,n:i32}","root::main::Ticket +root::main::Live"],"reads":[],"ret":"root::main::Ticket +root::main::Live","visibility":"pub","writes":[{"kind":"default"}]', '"name":"swap","ownership":[{"consumed":[],"dest":{"kind":"return","path":[]},"input_param":0,"input_path":[{"i":0,"k":"field"}]},{"consumed":[],"dest":{"kind":"storage","param":0,"path":[{"i":0,"k":"field"}]},"input_param":1,"input_path":[]}],"params":["&mut {t:root::main::Ticket +root::main::Live,n:i32}","root::main::Ticket +root::main::Live"],"reads":[],"ret":"root::main::Ticket +root::main::Live","visibility":"pub","writes":[{"kind":"param","param":0,"path":[{"i":1,"k":"field"}]}]', 1), "semantic_mismatch", "E1012"),
        ("slice3c-chk-own-unsorted", own_obj, own_ctx, lambda s: s.replace('[{"consumed":[],"dest":{"kind":"return","path":[]},"input_param":0,"input_path":[{"i":0,"k":"field"}]},{"consumed":[],"dest":{"kind":"storage","param":0,"path":[{"i":0,"k":"field"}]},"input_param":1,"input_path":[]}]', '[{"consumed":[],"dest":{"kind":"storage","param":0,"path":[{"i":0,"k":"field"}]},"input_param":1,"input_path":[]},{"consumed":[],"dest":{"kind":"return","path":[]},"input_param":0,"input_path":[{"i":0,"k":"field"}]}]', 1), "malformed_format", "E0001"),
    )
    for label, base_obj, base_ctx, mut_fn, category, code in slice3c_check_neg:
        mdir = root / label
        mdir.mkdir()
        mcappui = mut_fn(base_obj["cappui"])
        if mcappui == base_obj["cappui"]:
            raise LexerFailure("verification_error", f"{label}: mutation had no effect")
        msha = digest_bytes(mcappui.encode("utf-8"))
        mcheck = base_obj["check"].replace(base_obj["interface_sha256"], msha)
        mctx = {**base_ctx, "source_sha256": base_obj["source_sha256"]}
        mbundle = build_bundle("check", mctx, cappui=mcappui, check=mcheck)
        exp_exit = 2 if category == "unsupported_feature" else 1
        f0_in = mdir / "f0.bundle"
        f0_in.write_bytes(mbundle)
        f0_out = mdir / "f0.json"
        f0_res = _parse_driver_stdout(recorder.run(
            [copied, "--input", f0_in, "--output", f0_out, "--fuel", "20000000"],
            expected=exp_exit,
            kind="execution_failure",
            cwd=standalone,
            env={**os.environ, "PATH": ""},
        ), f"{label}:f0")
        check_case_output(
            {"id": label, "mode": "check", "expected": {"status": "error", "category": category, "code": code}},
            f0_res,
            f0_out.read_bytes(),
        )
        s0_obj = _parse_strict_json(recorder.run([binary, "interface", f0_in], expected=exp_exit, kind="decision_mismatch", separate_stderr=True).encode("utf-8"), f"{label}:s0")
        if s0_obj.get("status") != "error" or s0_obj.get("category") != category or s0_obj.get("code") != code:
            raise LexerFailure("outcome_mismatch", f"{label}: Stage 0 returned {s0_obj}, expected {category}/{code}")

    # A5.5 Slice 3d: EMIT cross-module DEP_INTERFACE imports (FOREIGN_EMITS + TWO_HOP + extra edge cases).
    from compiler.verify_interface_stage0 import EMIT_DEP, FOREIGN_EMITS, TWO_HOP, TWO_HOP_DEP, TWO_HOP_OTHER, _with_dep
    slice3d_extra = (
        ("emit-foreign-call-storage-param", ("root", "root", "root::dep"),
         "import root::dep as d;\n"
         "pub fn f(h: &mut d::Hold, t: d::Ticket +d::Live) -> d::Ticket +d::Live"
         " ensures ownership { return <- h.t; h.t <- t; } { return d::swap(h, t); }\n",
         ['"dest":{"kind":"storage","param":0,"path":[{"i":0,"k":"field"}]}']),
        ("emit-foreign-brace-call", ("root", "root", "root::dep"),
         "import root::dep::{C, set, g};\npub fn f(c: &mut C) -> i32 { set(c, g()); return c.v; }\n",
         ['"params":["&mut root::dep::C"]', '"writes":[{"kind":"default"}]']),
        ("emit-foreign-private-assign", ("root", "root", "root::dep"),
         "import root::dep as d;\npub fn f(c: &mut d::C) { c.w.x = 1; }\n",
         "semantic_mismatch"),
        ("emit-foreign-private-borrow", ("root", "root", "root::dep"),
         "import root::dep as d;\npub fn f(c: &d::C) -> i32 { let p = &c.w; return p.x; }\n",
         "semantic_mismatch"),
        ("emit-foreign-private-ctor", ("root", "root", "root::dep"),
         "import root::dep as d;\npub fn f() -> d::C { return d::C { v: 1, w: d::P { x: 1, y: 2 } }; }\n",
         "semantic_mismatch"),
        ("emit-foreign-writes-private", ("root", "root", "root::dep"),
         "import root::dep as d;\npub fn f(c: &mut d::C) writes(c.w) { }\n",
         "semantic_mismatch"),
        ("emit-foreign-own-private-path", ("root", "root", "root::dep"),
         "import root::dep as d;\n"
         "pub fn f(e: d::Either) -> d::Ticket +d::Live"
         " ensures ownership { return <- e.payload.a; return <- e.payload.b; } { return d::unwrap(e); }\n",
         "semantic_mismatch"),
        ("emit-foreign-dup-alias", ("root", "root", "root::dep"),
         "import root::dep as d;\nimport root::dep as d;\npub fn f() -> i32 { return d::g(); }\n",
         "semantic_mismatch"),
        ("emit-foreign-dup-item", ("root", "root", "root::dep"),
         "import root::dep::{g, g};\npub fn f() -> i32 { return g(); }\n",
         "semantic_mismatch"),
        ("emit-foreign-collide-local-fn", ("root", "root", "root::dep"),
         "import root::dep::{g};\nfn g() -> i32 { return 3; }\npub fn f() -> i32 { return g(); }\n",
         "semantic_mismatch"),
        ("emit-foreign-collide-local-type", ("root", "root", "root::dep"),
         "import root::dep::{P};\ntype P = { z: bool };\npub fn f(a: P) -> bool { return a.z; }\n",
         "semantic_mismatch"),
        ("emit-foreign-double-swap-ok", ("root", "root", "root::dep"),
         "import root::dep as d;\n"
         "pub fn f(h: &mut d::Hold, t: d::Ticket +d::Live) -> d::Ticket +d::Live"
         " ensures ownership { return <- t; h.t <- h.t; }"
         " { let x = d::swap(h, t); return d::swap(h, x); }\n",
         ['"dest":{"kind":"return","path":[]},"input_param":1,"input_path":[]']),
        ("emit-foreign-swap-leak", ("root", "root", "root::dep"),
         "import root::dep as d;\n"
         "pub fn f(h: &mut d::Hold, t: d::Ticket +d::Live)"
         " { let x = d::swap(h, t); }\n",
         "semantic_mismatch"),
        # Codex b8ca299 brace-rename regressions
        ("emit-foreign-rename-c-as-p", ("root", "root", "root::dep"),
         "import root::dep::{C as P};\npub fn f(p: P) -> i32 { return p.x; }\n",
         "semantic_mismatch"),
        ("emit-foreign-rename-p-as-c", ("root", "root", "root::dep"),
         "import root::dep::{P as C};\npub fn f(p: C) -> i32 { return p.v; }\n",
         "semantic_mismatch"),
        ("emit-foreign-rename-fn-as-type", ("root", "root", "root::dep"),
         "import root::dep::{g as P};\npub fn f(p: P) -> i32 { return p.x; }\n",
         "semantic_mismatch"),
        ("emit-foreign-rename-oops-as-g", ("root", "root", "root::dep"),
         "import root::dep::{oops as g};\npub fn f() -> i32 { return g(); }\n",
         "semantic_mismatch"),
        ("emit-foreign-rename-fn-ok", ("root", "root", "root::dep"),
         "import root::dep::{g as k};\npub fn f() -> i32 { return k(); }\n",
         ['"name":"f"', '"ret":"i32"']),
        ("emit-foreign-rename-type-ok", ("root", "root", "root::dep"),
         "import root::dep::{P as Q};\npub fn f(p: Q) -> i32 { return p.x; }\n",
         ['"params":["{x:i32,y:u8}"]']),
        # Claude 5a18953 borrow ancestor lock, exclusive weakening, record leaf extraction, dtor field move, concept imports
        ("emit-foreign-borrow-weakened-read", ("root", "root", "root::dep"),
         "import root::dep as d;\n"
         "pub fn f(a: &d::C, b0: d::C) -> i32 { let mut b = b0; let r = d::pick(a, &mut b); return b.v + *r; }\n",
         "semantic_mismatch"),
        ("emit-foreign-borrow-ancestor-lock", ("root", "root", "root::dep"),
         "import root::dep as d;\n"
         "pub fn f(p0: d::P) -> u8 { let mut p = p0; let v = d::split(&mut p); p.y = 2; return *v.x; }\n",
         "semantic_mismatch"),
        ("emit-foreign-borrow-leaf-extract-write", ("root", "root", "root::dep"),
         "import root::dep as d;\n"
         "pub fn f(p0: d::P) -> i32 { let mut p = p0; let v = d::split(&mut p); let q = v.n; p.x = 3; *q = 1; return p.x; }\n",
         "semantic_mismatch"),
        ("emit-foreign-borrow-leaf-double-move", ("root", "root", "root::dep"),
         "import root::dep as d;\n"
         "pub fn f(p0: d::P) -> i32 { let mut p = p0; let v = d::split(&mut p); let q1 = v.n; let q2 = v.n; return *q1 + *q2; }\n",
         "semantic_mismatch"),
        ("emit-local-dtor-field-move", ("root", "root", "root::dep"),
         "pub class Inner { pub v: i32 }\n"
         "pub class Box { pub inner: Inner, drop(&mut self) { self.inner.v = 0; } }\n"
         "pub fn f(b: Box) -> Inner { return b.inner; }\n",
         "semantic_mismatch"),
        ("emit-foreign-brace-concept-ok", ("root", "root", "root::dep"),
         "import root::dep::{Ticket, Live};\n"
         "pub fn f(t: Ticket +Live) -> Ticket +Live { return t; }\n",
         ['"params":["root::dep::Ticket +root::dep::Live"]']),
        ("emit-foreign-consume-qual-concept-ok", ("root", "root", "root::dep"),
         "import root::dep as d;\n"
         "pub fn f(h: d::Hold) ensures ownership { consume h.t ~d::Live; } { d::eat(h); }\n",
         ['"consumed":["root::dep::Live"]']),
        # Claude b8ca299 Blocking 6 (E2011: whole-storage transfer without explicit ownership summary) & untouched &mut byte parity
        ("emit-foreign-double-swap-no-summary", ("root", "root", "root::dep"),
         "import root::dep as d;\n"
         "pub fn f(h: &mut d::Hold) { let o = d::swap(h, d::issue()); let z = d::swap(h, o); d::release(z); }\n",
         "semantic_mismatch"),
        ("emit-foreign-double-replace-no-summary", ("root", "root", "root::dep"),
         "import root::dep as d;\n"
         "pub fn g(h: &mut d::Hold, t: d::Ticket +d::Live) -> d::Ticket +d::Live"
         " { let o = replace(&mut h.t, t); return replace(&mut h.t, o); }\n",
         "semantic_mismatch"),
        ("emit-foreign-untouched-mut-parity-ok", ("root", "root", "root::dep"),
         "import root::dep as d;\n"
         "pub fn f(h: &mut d::Hold, t: d::Ticket +d::Live) -> d::Ticket +d::Live"
         " ensures ownership { return <- t; } { return t; }\n",
         ['"ownership":[{"consumed":[],"dest":{"kind":"return","path":[]},"input_param":1,"input_path":[]}]']),
        # Claude 6a39b76 same-call argument ancestor lock, exclusive weakening (both orders), and moving &mut while derived borrow is live
        ("emit-foreign-samecall-weak-first", ("root", "root", "root::dep"),
         "import root::dep as d;\n"
         "fn use2(a: &i32, b: &i32) -> i32 { return *a + *b; }\n"
         "pub fn f(a: &d::C, b0: d::C) -> i32 { let mut b = b0; return use2(d::pick(a, &mut b), &b.v); }\n",
         "semantic_mismatch"),
        ("emit-foreign-samecall-weak-second", ("root", "root", "root::dep"),
         "import root::dep as d;\n"
         "fn use2(a: &i32, b: &i32) -> i32 { return *a + *b; }\n"
         "pub fn f(a: &d::C, b0: d::C) -> i32 { let mut b = b0; return use2(d::at(&b), d::pick(a, &mut b)); }\n",
         "semantic_mismatch"),
        ("emit-foreign-samecall-ancestor-split", ("root", "root", "root::dep"),
         "import root::dep as d;\n"
         "fn use2(a: &mut i32, b: &u8) -> i32 { *a = 1; return 0; }\n"
         "pub fn f(p0: d::P) -> i32 { let mut p = p0; let r = d::split(&mut p); return use2(r.n, &p.y); }\n",
         "semantic_mismatch"),
        ("emit-foreign-move-mut-while-derived-live", ("root", "root", "root::dep"),
         "import root::dep as d;\n"
         "pub fn f(a: &d::C, b0: d::C) -> i32 { let mut b = b0; let r = &mut b; let q = d::pick(a, r); let z = r; return *q; }\n",
         "semantic_mismatch"),
        # Issue #368: weakened exclusive borrow inside a record literal conflicting with sibling borrow
        ("emit-lit-weakened-mut-sibling-a", ("root", "root", "root::dep"),
         "type R2 = { a: &i32, b: &i32 };\nfn rd(p: &i32) -> i32 { return *p; }\n"
         "pub fn f(q: &i32) -> i32 { let mut m = 0; let mut x = 1; let r = &mut x; let v = R2 { a: r, b: &x }; m = rd(v.a); return m; }\n",
         "semantic_mismatch"),
        ("emit-lit-weakened-mut-sibling-b", ("root", "root", "root::dep"),
         "type R2 = { a: &i32, b: &i32 };\nfn rd(p: &i32) -> i32 { return *p; }\n"
         "pub fn f(q: &i32) -> i32 { let mut m = 0; let mut x = 1; let r = &mut x; let v = R2 { a: &x, b: r }; m = rd(v.a); return m; }\n",
         "semantic_mismatch"),
        ("emit-lit-foreign-weakened-sibling", ("root", "root", "root::dep"),
         "import root::dep as d;\ntype R2 = { a: &i32, b: &i32 };\n"
         "pub fn f(a: &d::C, b0: d::C) -> i32 { let mut b = b0; let v = R2 { a: d::pick(a, &mut b), b: &b.v }; return *v.a + *v.b; }\n",
         "semantic_mismatch"),
        # Positive regressions: copying the same already-weakened shared ref into two record fields is allowed
        ("emit-lit-weakened-shared-copy-same", ("root", "root", "root::dep"),
         "type R2 = { a: &i32, b: &i32 };\n"
         "pub fn f(q: &i32) -> i32 { let mut x = 1; let r: &i32 = &mut x; let v = R2 { a: r, b: r }; return *v.a + *v.b + *q; }\n",
         ['"name":"f"']),
        ("emit-lit-weakened-shared-copy-alias", ("root", "root", "root::dep"),
         "type R2 = { a: &i32, b: &i32 };\n"
         "pub fn f(q: &i32) -> i32 { let mut x = 1; let r: &i32 = &mut x; let s = r; let v = R2 { a: r, b: s }; return *v.a + *v.b + *q; }\n",
         ['"name":"f"']),
        ("emit-lit-foreign-weakened-copy-alias", ("root", "root", "root::dep"),
         "import root::dep as d;\ntype R2 = { a: &i32, b: &i32 };\n"
         "pub fn f(a: &d::C, b0: d::C) -> i32 { let mut b = b0; let r = d::pick(a, &mut b); let s = r; let v = R2 { a: r, b: s }; return *v.a + *v.b; }\n",
         ['"name":"f"']),
        # Positive & negative regressions for shared-to-shared dep forwarding of a weakened borrow
        ("emit-lit-foreign-fwd-same-a", ("root", "root", "root::dep"),
         "import root::dep as d;\ntype R2 = { a: &i32, b: &i32 };\n"
         "pub fn f(c0: d::C, q: &i32) -> i32 { let mut c = c0; let r: &d::C = &mut c; let v = R2 { a: d::at(r), b: &r.v }; return *v.a + *v.b + *q; }\n",
         ['"name":"f"']),
        ("emit-lit-foreign-fwd-same-b", ("root", "root", "root::dep"),
         "import root::dep as d;\ntype R2 = { a: &i32, b: &i32 };\n"
         "pub fn f(c0: d::C, q: &i32) -> i32 { let mut c = c0; let r: &d::C = &mut c; let v = R2 { a: &r.v, b: d::at(r) }; return *v.a + *v.b + *q; }\n",
         ['"name":"f"']),
        ("emit-lit-foreign-fwd-both", ("root", "root", "root::dep"),
         "import root::dep as d;\ntype R2 = { a: &i32, b: &i32 };\n"
         "pub fn f(c0: d::C, q: &i32) -> i32 { let mut c = c0; let r: &d::C = &mut c; let v = R2 { a: d::at(r), b: d::at(r) }; return *v.a + *v.b + *q; }\n",
         ['"name":"f"']),
        ("emit-lit-foreign-fwd-conflict-a", ("root", "root", "root::dep"),
         "import root::dep as d;\ntype R2 = { a: &i32, b: &i32 };\n"
         "pub fn f(c0: d::C, q: &i32) -> i32 { let mut c = c0; let r: &d::C = &mut c; let v = R2 { a: d::at(r), b: &c.v }; return *v.a + *v.b + *q; }\n",
         "semantic_mismatch"),
        ("emit-lit-foreign-fwd-conflict-b", ("root", "root", "root::dep"),
         "import root::dep as d;\ntype R2 = { a: &i32, b: &i32 };\n"
         "pub fn f(c0: d::C, q: &i32) -> i32 { let mut c = c0; let r: &d::C = &mut c; let v = R2 { a: &c.v, b: d::at(r) }; return *v.a + *v.b + *q; }\n",
         "semantic_mismatch"),
        # Sequential record literals must not leak previous literal leaves via stale owner_lit
        ("emit-lit-reuse-seq-weakened-ok", ("root", "root", "root::dep"),
         "type R1 = { r: &i32 };\nfn rd(p: &i32) -> i32 { return *p; }\n"
         "pub fn f(q: &i32) -> i32 { let mut m = 0; let mut x = 1; let r: &i32 = &mut x; let z = R1 { r: r }; m = rd(z.r); let w = R1 { r: &x }; m = rd(w.r); return m + *q; }\n",
         ['"name":"f"']),
        ("emit-lit-reuse-seq-mut-alias-err", ("root", "root", "root::dep"),
         "type M1 = { r: &mut i32 };\nfn two_m(a: &mut i32, b: &mut i32) { *a = *b; }\n"
         "pub fn f(q: &i32) -> i32 { let mut x = 1; let mut y = 2; let r3 = M1 { r: &mut y }; let r7 = M1 { r: &mut x }; two_m(r7.r, &mut x); return x + *q; }\n",
         "semantic_mismatch"),
        ("emit-lit-reuse-seq-summary-mismatch", ("root", "root", "root::dep"),
         "type R1 = { r: &i32 };\n"
         "pub fn g(a: &i32, b: &i32) -> &i32 ensures borrows { return <- a; } { let z = R1 { r: a }; let w = R1 { r: b }; return w.r; }\n",
         "semantic_mismatch"),
        ("emit-lit-reuse-seq-summary-ok", ("root", "root", "root::dep"),
         "type R1 = { r: &i32 };\n"
         "pub fn g(a: &i32, b: &i32) -> &i32 ensures borrows { return <- b; } { let z = R1 { r: a }; let w = R1 { r: b }; return w.r; }\n",
         ['"name":"g"']),
    )
    dep_cache = {}
    slice3d_count = 0
    for entry in FOREIGN_EMITS + slice3d_extra:
        label, dep_spec, source, expected = entry[:4]
        mutation = entry[4] if len(entry) > 4 else None
        alias_name, dep_pkg, dep_mod = dep_spec
        if dep_spec not in dep_cache:
            ddir = root / f"s3d-dep-{alias_name}"
            ddir.mkdir()
            dep_ctx = {**v2_s0_ctx, "package": dep_pkg, "module": dep_mod, "trust_binding": "linear-cap-v1", "deps": []}
            dep_in = ddir / "s0-dep.bundle"
            dep_in.write_bytes(build_bundle("emit", dep_ctx, source=EMIT_DEP))
            dep_res = _parse_strict_json(
                recorder.run([binary, "interface", dep_in], expected=0, kind="decision_mismatch", separate_stderr=True).encode("utf-8"),
                f"s3d-dep-{alias_name}",
            )
            dep_cache[dep_spec] = dep_res["cappui"]
        dep_cappui = dep_cache[dep_spec]
        if mutation is not None:
            if dep_cappui.count(mutation[0]) != 1:
                raise LexerFailure("outcome_mismatch", f"{label}: dep mutation anchor is not unique")
            dep_cappui = dep_cappui.replace(mutation[0], mutation[1], 1)
        dep_block = dep_cappui.encode("utf-8")
        dep_sha = digest_bytes(dep_block)
        alias_pair = None if alias_name == "root" else (alias_name, dep_pkg)
        f0_ctx = {**v2_base_ctx, "deps": [{"module": dep_mod, "sha256": dep_sha}]}
        s0_ctx = {**v2_s0_ctx, "deps": [{"module": dep_mod, "sha256": dep_sha}]}
        pdir = root / f"s3d-{label}"
        pdir.mkdir()
        f0_in = pdir / "f0-emit.bundle"
        f0_in.write_bytes(_with_dep(build_bundle("emit", f0_ctx, source=source), dep_mod, dep_sha, dep_block, alias_pair))
        s0_in = pdir / "s0-emit.bundle"
        s0_in.write_bytes(_with_dep(build_bundle("emit", s0_ctx, source=source), dep_mod, dep_sha, dep_block, alias_pair))
        f0_out = pdir / "f0-emit.json"
        if isinstance(expected, str):
            exp_exit = 2 if expected == "unsupported_feature" else 1
            exp_code = "E0002" if expected == "unsupported_feature" else "E1012"
            f0_res = _parse_driver_stdout(recorder.run(
                [copied, "--input", f0_in, "--output", f0_out, "--fuel", "50000000"],
                expected=exp_exit, kind="execution_failure", cwd=standalone, env={**os.environ, "PATH": ""},
            ), f"s3d-{label}:f0")
            f0_err = check_case_output(
                {"id": f"s3d-{label}", "mode": "emit", "expected": {"status": "error", "category": expected, "code": exp_code}},
                f0_res, f0_out.read_bytes(),
            )
            if "cappui" in f0_err or "check" in f0_err:
                raise LexerFailure("outcome_mismatch", f"s3d-{label}: rejected F0 emit must not mint cappui/check")
            s0_err = _parse_strict_json(
                recorder.run([binary, "interface", s0_in], expected=exp_exit, kind="decision_mismatch", separate_stderr=True).encode("utf-8"),
                f"s3d-{label}:s0",
            )
            if s0_err.get("status") != "error" or s0_err.get("category") != expected or s0_err.get("code") != exp_code:
                raise LexerFailure("outcome_mismatch", f"s3d-{label}: Stage 0 returned {s0_err}, expected {expected}/{exp_code}")
        else:
            f0_res = _parse_driver_stdout(recorder.run(
                [copied, "--input", f0_in, "--output", f0_out, "--fuel", "50000000"],
                expected=0, kind="execution_failure", cwd=standalone, env={**os.environ, "PATH": ""},
            ), f"s3d-{label}:f0")
            if f0_res.get("status") != "returned" or not f0_res["value"]["ok"]:
                raise LexerFailure("outcome_mismatch", f"s3d-{label}: unexpected F0 stdout {f0_res}")
            f0_payload = _parse_strict_json(f0_out.read_bytes(), f"s3d-{label}:f0")
            if f0_payload.get("status") != "ok" or f0_payload.get("mode") != "emit":
                raise LexerFailure("outcome_mismatch", f"s3d-{label}: unexpected F0 emit payload {f0_payload}")
            s0_payload = _parse_strict_json(
                recorder.run([binary, "interface", s0_in], expected=0, kind="decision_mismatch", separate_stderr=True).encode("utf-8"),
                f"s3d-{label}:s0",
            )
            if f0_payload["cappui"] != s0_payload["cappui"]:
                raise LexerFailure("outcome_mismatch", f"s3d-{label}: F0 cappui differs from Stage 0")
            for needle in expected:
                if needle not in f0_payload["cappui"]:
                    raise LexerFailure("outcome_mismatch", f"s3d-{label}: missing {needle!r} in cappui")
            # Cross-tool round-trip CHECK with DEP_INTERFACE attached
            f0_chk_in = pdir / "f0-check-s0.bundle"
            f0_chk_in.write_bytes(_with_dep(
                build_bundle("check", {**s0_ctx, "source_sha256": s0_payload["source_sha256"]}, cappui=s0_payload["cappui"], check=s0_payload["check"]),
                dep_mod, dep_sha, dep_block, alias_pair,
            ))
            f0_chk_out = pdir / "f0-check-s0.json"
            f0_chk_res = _parse_driver_stdout(recorder.run(
                [copied, "--input", f0_chk_in, "--output", f0_chk_out, "--fuel", "50000000"],
                expected=0, kind="execution_failure", cwd=standalone, env={**os.environ, "PATH": ""},
            ), f"s3d-{label}:f0-check")
            f0_chk_obj = _parse_strict_json(f0_chk_out.read_bytes(), f"s3d-{label}:f0-check")
            if f0_chk_res.get("status") != "returned" or not f0_chk_res["value"]["ok"] or f0_chk_obj.get("status") != "ok":
                raise LexerFailure("outcome_mismatch", f"s3d-{label}: F0 rejected Stage 0 interface: {f0_chk_obj}")
            s0_chk_in = pdir / "s0-check-f0.bundle"
            s0_chk_in.write_bytes(_with_dep(
                build_bundle("check", {**f0_ctx, "source_sha256": f0_payload["source_sha256"]}, cappui=f0_payload["cappui"], check=f0_payload["check"]),
                dep_mod, dep_sha, dep_block, alias_pair,
            ))
            s0_chk = _parse_strict_json(
                recorder.run([binary, "interface", s0_chk_in], expected=0, kind="decision_mismatch", separate_stderr=True).encode("utf-8"),
                f"s3d-{label}:s0-check",
            )
            if s0_chk.get("status") != "ok":
                raise LexerFailure("outcome_mismatch", f"s3d-{label}: Stage 0 rejected F0 interface: {s0_chk}")
        slice3d_count += 1

    # TWO_HOP probes: direct dep whose DEP_INTERFACE names a 3rd module's class -> E0002 whether used or unused.
    th_dir = root / "s3d-two-hop"
    th_dir.mkdir()
    th_other_ctx = {**v2_s0_ctx, "module": "root::other", "deps": []}
    th_other_in = th_dir / "other.bundle"
    th_other_in.write_bytes(build_bundle("emit", th_other_ctx, source=TWO_HOP_OTHER))
    th_other_res = _parse_strict_json(
        recorder.run([binary, "interface", th_other_in], expected=0, kind="decision_mismatch", separate_stderr=True).encode("utf-8"),
        "s3d-two-hop-other",
    )
    th_other_block = th_other_res["cappui"].encode("utf-8")
    th_other_sha = digest_bytes(th_other_block)
    th_dep_ctx = {**v2_s0_ctx, "module": "root::dep", "deps": [{"module": "root::other", "sha256": th_other_sha}]}
    th_dep_in = th_dir / "dep.bundle"
    th_dep_in.write_bytes(_with_dep(build_bundle("emit", th_dep_ctx, source=TWO_HOP_DEP), "root::other", th_other_sha, th_other_block))
    th_dep_res = _parse_strict_json(
        recorder.run([binary, "interface", th_dep_in], expected=0, kind="decision_mismatch", separate_stderr=True).encode("utf-8"),
        "s3d-two-hop-dep",
    )
    th_dep_block = th_dep_res["cappui"].encode("utf-8")
    th_dep_sha = digest_bytes(th_dep_block)
    for label, source in TWO_HOP:
        f0_ctx = {**v2_base_ctx, "deps": [{"module": "root::dep", "sha256": th_dep_sha}]}
        s0_ctx = {**v2_s0_ctx, "deps": [{"module": "root::dep", "sha256": th_dep_sha}]}
        f0_in = th_dir / f"{label}-f0.bundle"
        f0_in.write_bytes(_with_dep(build_bundle("emit", f0_ctx, source=source), "root::dep", th_dep_sha, th_dep_block))
        f0_out = th_dir / f"{label}-f0.json"
        f0_res = _parse_driver_stdout(recorder.run(
            [copied, "--input", f0_in, "--output", f0_out, "--fuel", "50000000"],
            expected=2, kind="execution_failure", cwd=standalone, env={**os.environ, "PATH": ""},
        ), f"s3d-{label}:f0")
        check_case_output(
            {"id": f"s3d-{label}", "mode": "emit", "expected": {"status": "error", "category": "unsupported_feature", "code": "E0002"}},
            f0_res, f0_out.read_bytes(),
        )
        s0_in = th_dir / f"{label}-s0.bundle"
        s0_in.write_bytes(_with_dep(build_bundle("emit", s0_ctx, source=source), "root::dep", th_dep_sha, th_dep_block))
        s0_err = _parse_strict_json(
            recorder.run([binary, "interface", s0_in], expected=2, kind="decision_mismatch", separate_stderr=True).encode("utf-8"),
            f"s3d-{label}:s0",
        )
        if s0_err.get("status") != "error" or s0_err.get("category") != "unsupported_feature" or s0_err.get("code") != "E0002":
            raise LexerFailure("outcome_mismatch", f"s3d-{label}: Stage 0 returned {s0_err}")
        slice3d_count += 1

    return {
        "status": "passed",
        "binary": copied.relative_to(recorder.directory).as_posix(),
        "binary_sha256": digest(copied),
        "c_sha256": digest(artifact.with_suffix(".c")),
        "cases": records,
        "v2_probes": len(v2_probes),
        "v2_source_probes": len(v2_source_probes),
        "v2_mutations": len(v2_mutations) + len(slice2_mutations) + len(noncanon_v2_cases),
        "dep_controls": len(dep_controls),
        "alias_probes": len(alias_probes),
        "foreign_checks": len(foreign_checks) + 1,
        "res_v1_probes": len(res_v1_probes),
        "res_v1_emit_neg": len(res_v1_emit_neg),
        "res_v1_check_neg": len(res_v1_check_neg),
        "slice3c_probes": len(slice3c_probes),
        "slice3c_emit_neg": len(slice3c_emit_neg),
        "slice3c_check_neg": len(slice3c_check_neg),
        "slice3d_probes": slice3d_count,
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
        ctx.report["f0_interface_manifest_sha256"] = digest(FIXTURES)
        ctx.report["f0_interface"] = accept(ctx.recorder, binary, ctx.cc)

    gate = verify.Gate("f0-interface", run, tools=("cc",))
    directory = (args.output or ROOT / "build/interface" / uuid.uuid4().hex).resolve()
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
    print(f"Interface verification {report['status']} (scoped): {directory / 'report.json'}")
    return {"passed": 0, "failed": 1, "incomplete": 2}[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
