"""Verify F0 A5.1 manifest parsing and module dependency graph against Stage 0."""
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

from compiler.verify_lexer import COMPILER_MANIFEST, LexerFailure, all_manifests

DRIVER_MANIFEST = ROOT / "compiler" / "module-graph-driver" / "cappu.toml"
FIXTURES = COMPILER_MANIFEST.parent / "fixtures" / "module-graph" / "cases.json"
REQUIRED = {f"C{i}" for i in range(1000, 1027)}
MAX_DEP_DEPTH = 128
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
    "packages",
    "modules",
    "imports",
})
OK_PAYLOAD_KEYS = ("status", "packages", "modules", "order", "imports")
ERR_PAYLOAD_KEYS = ("status", "code", "reason", "subject", "line", "column")
STAGE0_OK_RE = re.compile(r"^checked \d+ functions? in (\d+) modules$", re.MULTILINE)
STAGE0_DIAG_RE = re.compile(r"^(.+):(\d+):(\d+): error\[(E[0-9]{4})\]: ", re.MULTILINE)


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def digest_bytes(data):
    return hashlib.sha256(data).hexdigest()


def _strict_int(value):
    return type(value) is int


def _parse_strict_json(raw_bytes, context):
    if raw_bytes.startswith(b"\xef\xbb\xbf"):
        raise LexerFailure("outcome_mismatch", f"{context}: JSON output contains UTF-8 BOM")
    if not raw_bytes.endswith(b"\n") or raw_bytes.endswith(b"\r\n") or raw_bytes.endswith(b"\n\n"):
        raise LexerFailure("outcome_mismatch", f"{context}: JSON output must end with a single LF")
    try:
        text = raw_bytes[:-1].decode("utf-8")
    except UnicodeDecodeError as error:
        raise LexerFailure("outcome_mismatch", f"{context}: JSON output is not valid UTF-8: {error}") from error

    def no_duplicate_keys(pairs):
        obj = {}
        for k, v in pairs:
            if k in obj:
                raise LexerFailure("outcome_mismatch", f"{context}: duplicate JSON key {k!r}")
            obj[k] = v
        return obj

    try:
        parsed = json.loads(text, object_pairs_hook=no_duplicate_keys)
    except ValueError as error:
        raise LexerFailure("outcome_mismatch", f"{context}: malformed JSON output: {error}") from error
    if not isinstance(parsed, dict):
        raise LexerFailure("outcome_mismatch", f"{context}: JSON output root must be an object")
    canonical = json.dumps(parsed, separators=(",", ":"), ensure_ascii=False).encode("utf-8") + b"\n"
    if raw_bytes != canonical:
        raise LexerFailure("outcome_mismatch", f"{context}: JSON output is not canonical compact JSON")
    return parsed


def _parse_driver_stdout(raw_text, context):
    def no_duplicate_keys(pairs):
        obj = {}
        for k, v in pairs:
            if k in obj:
                raise LexerFailure("outcome_mismatch", f"{context}: duplicate key {k!r} in driver stdout")
            obj[k] = v
        return obj

    try:
        parsed = json.loads(raw_text, object_pairs_hook=no_duplicate_keys)
    except ValueError as error:
        raise LexerFailure("outcome_mismatch", f"{context}: malformed driver stdout JSON: {error}") from error
    if not isinstance(parsed, dict):
        raise LexerFailure("outcome_mismatch", f"{context}: driver stdout root must be an object")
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
    for field in ("stage", "code", "reason", "line", "column", "packages", "modules", "imports"):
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
        or data.get("component") != "module-graph"
        or data.get("status") != "active"
        or not isinstance(data.get("cases"), list)
    ):
        raise LexerFailure("manifest_error", "module-graph gate requires an active schema-1 manifest")
    cases = data["cases"]
    ids = [c["id"] for c in cases]
    if len(set(ids)) != len(ids) or not REQUIRED <= set(ids):
        raise LexerFailure("manifest_error", "missing or repeated module-graph fixture cases")
    for c in cases:
        if not re.fullmatch(r"C10[0-4][0-9]", c["id"]):
            raise LexerFailure("manifest_error", f"module-graph case ID outside C1000-C1049: {c['id']}")
    other_ids = set()
    for _, other_path in all_manifests().items():
        if other_path.resolve() == FIXTURES.resolve():
            continue
        other_data = json.loads(other_path.read_text(encoding="utf-8"))
        for other_case in other_data.get("cases", []):
            if isinstance(other_case, dict) and isinstance(other_case.get("id"), str):
                other_ids.add(other_case["id"])
    overlap = set(ids) & other_ids
    if overlap:
        raise LexerFailure("manifest_error", f"module-graph case IDs collide with other fixtures: {sorted(overlap)}")
    return cases


def _scan_quoted(text, start):
    if start >= len(text) or text[start] not in ('"', "'"):
        return None
    quote = text[start]
    out = []
    i = start + 1
    while i < len(text):
        ch = text[i]
        if ch == quote:
            return "".join(out), i + 1
        if ch == "\\" and quote == '"':
            if i + 1 >= len(text) or text[i + 1] not in ("\\", '"'):
                return None
            out.append(text[i + 1])
            i += 2
        else:
            out.append(ch)
            i += 1
    return None


def _host_discover_entries(manifest_bytes):
    """Best-effort filesystem path discovery only; all semantic/syntax validation runs in Cappu."""
    try:
        text = manifest_bytes.decode("utf-8")
    except UnicodeDecodeError:
        return [], []
    table = ""
    modules = []
    deps = []
    seen_mod = set()
    seen_dep = set()
    for raw_line in text.split("\n"):
        if raw_line.endswith("\r"):
            raw_line = raw_line[:-1]
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("["):
            header = line.split("#", 1)[0].strip()
            table = {"[modules]": "modules", "[dependencies]": "dependencies", "[package]": "package"}.get(header, "")
            continue
        if table not in ("modules", "dependencies"):
            continue
        if line[0] in ('"', "'"):
            parsed = _scan_quoted(line, 0)
            if parsed is None:
                continue
            key, pos = parsed
            rest = line[pos:].lstrip()
            if not rest.startswith("="):
                continue
            val_parsed = _scan_quoted(rest[1:].lstrip(), 0)
        else:
            if "=" not in line:
                continue
            key, after = line.split("=", 1)
            key = key.strip()
            val_parsed = _scan_quoted(after.lstrip(), 0)
        if val_parsed is None:
            continue
        val, _ = val_parsed
        if not key or not val:
            continue
        if table == "modules" and key not in seen_mod:
            seen_mod.add(key)
            modules.append((key, val))
        elif table == "dependencies" and key not in seen_dep:
            seen_dep.add(key)
            deps.append((key, val))
    return modules, deps


def _file_id(path):
    st = os.stat(path)
    return f"{st.st_dev}:{st.st_ino}"


def collect_bundle(root_manifest, reverse_order=False):
    """Collect a closed project into CAPPU-PROJECT-BUNDLE 1 wire bytes."""
    root_manifest = Path(root_manifest)
    packages = []      # list of dicts: slot, status, fid, raw
    deps = []          # list of dicts: pkg_slot, target_slot, status, alias
    modules = []       # list of dicts: pkg_slot, status, fid, path_key, raw
    path_to_slot = {}

    def load_pkg(path, depth):
        try:
            canonical = path.resolve(strict=True)
        except OSError:
            slot = len(packages)
            packages.append({"slot": slot, "status": 1, "fid": "-", "raw": b""})
            return slot, 1
        if canonical in path_to_slot:
            return path_to_slot[canonical], 0
        if depth > MAX_DEP_DEPTH:
            slot = len(packages)
            packages.append({"slot": slot, "status": 2, "fid": "-", "raw": b""})
            return slot, 2
        if not canonical.is_file():
            slot = len(packages)
            packages.append({"slot": slot, "status": 1, "fid": "-", "raw": b""})
            return slot, 1
        raw = canonical.read_bytes()
        fid = _file_id(canonical)
        slot = len(packages)
        path_to_slot[canonical] = slot
        packages.append({"slot": slot, "status": 0, "fid": fid, "raw": raw})
        pkg_root = canonical.parent

        mod_entries, dep_entries = _host_discover_entries(raw)
        for mod_key, rel_path in mod_entries:
            candidate = pkg_root / rel_path
            try:
                src_canonical = candidate.resolve(strict=True)
            except OSError:
                modules.append({"pkg_slot": slot, "status": 1, "fid": "-", "key": mod_key, "raw": b""})
                continue
            try:
                src_canonical.relative_to(pkg_root)
            except ValueError:
                modules.append({"pkg_slot": slot, "status": 2, "fid": "-", "key": mod_key, "raw": b""})
                continue
            if not src_canonical.is_file():
                modules.append({"pkg_slot": slot, "status": 1, "fid": "-", "key": mod_key, "raw": b""})
                continue
            modules.append({
                "pkg_slot": slot,
                "status": 0,
                "fid": _file_id(src_canonical),
                "key": mod_key,
                "raw": src_canonical.read_bytes(),
            })

        for dep_alias, rel_path in dep_entries:
            dep_candidate = pkg_root / rel_path
            if depth + 1 > MAX_DEP_DEPTH:
                deps.append({"pkg_slot": slot, "target_slot": 0, "status": 2, "alias": dep_alias})
                continue
            try:
                dep_canonical = dep_candidate.resolve(strict=True)
            except OSError:
                deps.append({"pkg_slot": slot, "target_slot": 0, "status": 1, "alias": dep_alias})
                continue
            target_slot, target_status = load_pkg(dep_canonical, depth + 1)
            deps.append({"pkg_slot": slot, "target_slot": target_slot, "status": target_status, "alias": dep_alias})
        return slot, 0

    root_slot, _ = load_pkg(root_manifest, 0)

    # Optional slot remapping & record reversal to test load-order independence in Cappu.
    slot_map = {p["slot"]: p["slot"] for p in packages}
    pkg_list = list(packages)
    dep_list = list(deps)
    mod_list = list(modules)
    if reverse_order:
        n = len(packages)
        slot_map = {i: (n - 1 - i) + 10 for i in range(n)}
        pkg_list = list(reversed(packages))
        dep_list = list(reversed(deps))
        mod_list = list(reversed(modules))

    buf = bytearray()
    buf.extend(b"CAPPU-PROJECT-BUNDLE 1\n")
    buf.extend(f"ROOT {slot_map[root_slot]}\n".encode("ascii"))
    for p in pkg_list:
        buf.extend(f"PKG {slot_map[p['slot']]} {p['status']} {p['fid']} {len(p['raw'])}\n".encode("ascii"))
        buf.extend(p["raw"])
        buf.extend(b"\n")
    for d in dep_list:
        alias_bytes = d["alias"].encode("utf-8")
        target = slot_map[d["target_slot"]] if d["status"] == 0 else 0
        buf.extend(f"DEP {slot_map[d['pkg_slot']]} {target} {d['status']} {len(alias_bytes)}\n".encode("ascii"))
        buf.extend(alias_bytes)
        buf.extend(b"\n")
    for m in mod_list:
        key_bytes = m["key"].encode("utf-8")
        buf.extend(f"MOD {slot_map[m['pkg_slot']]} {m['status']} {m['fid']} {len(key_bytes)} {len(m['raw'])}\n".encode("ascii"))
        buf.extend(key_bytes)
        buf.extend(b"\n")
        buf.extend(m["raw"])
        buf.extend(b"\n")
    buf.extend(b"END\n")
    return bytes(buf)


def materialize_case(base_dir, case):
    for rel, content in case["files"].items():
        path = base_dir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8", newline="\n")
    for src_rel, dst_rel in case.get("hardlinks", []):
        src = base_dir / src_rel
        dst = base_dir / dst_rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        os.link(src, dst)
    return base_dir / case["manifest"]


def check_case_output(case, stage0_out, f0_outcome, f0_json_bytes):
    cid = case["id"]
    expected = case["expected"]
    payload = _parse_strict_json(f0_json_bytes, cid)
    val = _check_driver_outcome(f0_outcome, cid)
    if expected["status"] == "ok":
        if tuple(payload.keys()) != OK_PAYLOAD_KEYS:
            raise LexerFailure("outcome_mismatch", f"{cid}: unexpected ok payload keys {list(payload.keys())}")
        if (
            not val["ok"]
            or val["code"] != 0
            or val["reason"] != 0
            or val["line"] != 0
            or val["column"] != 0
            or val["packages"] != len(expected["packages"])
            or val["modules"] != len(expected["modules"])
            or val["imports"] != len(expected["imports"])
            or payload != expected
        ):
            raise LexerFailure("outcome_mismatch", f"{cid}: expected {expected}, observed outcome={val} payload={payload}")
        if b"$p" in f0_json_bytes:
            raise LexerFailure("outcome_mismatch", f"{cid}: unstable $p prefix leaked into canonical output")
        m = STAGE0_OK_RE.search(stage0_out)
        if m is None or int(m.group(1)) != len(expected["modules"]):
            raise LexerFailure("decision_mismatch", f"{cid}: Stage 0 module count mismatch: {stage0_out!r}")
    else:
        exp_code = expected["code"]
        if tuple(payload.keys()) != ERR_PAYLOAD_KEYS:
            raise LexerFailure("outcome_mismatch", f"{cid}: unexpected error payload keys {list(payload.keys())}")
        if (
            val["ok"]
            or val["packages"] != 0
            or val["modules"] != 0
            or val["imports"] != 0
            or f"E{val['code']:04d}" != exp_code
            or payload["status"] != "error"
            or payload["code"] != exp_code
            or not _strict_int(payload["reason"])
            or payload["reason"] <= 0
            or payload["reason"] != val["reason"]
            or not isinstance(payload["subject"], str)
            or not _strict_int(payload["line"])
            or payload["line"] != val["line"]
            or not _strict_int(payload["column"])
            or payload["column"] != val["column"]
        ):
            raise LexerFailure("outcome_mismatch", f"{cid}: expected error {exp_code}, observed outcome={val} payload={payload}")
        diags = STAGE0_DIAG_RE.findall(stage0_out)
        matched = [d for d in diags if d[3] == exp_code]
        if not matched:
            raise LexerFailure("decision_mismatch", f"{cid}: Stage 0 diagnostic lacks error[{exp_code}]: {stage0_out!r}")
        if "line" in expected and payload["line"] != expected["line"]:
            raise LexerFailure("outcome_mismatch", f"{cid}: expected line {expected['line']}, observed {payload['line']}")
        if "subject" in expected and payload["subject"] != expected["subject"]:
            raise LexerFailure("outcome_mismatch", f"{cid}: expected subject {expected['subject']!r}, observed {payload['subject']!r}")
        if "stage0_file" in expected:
            exp_file = expected["stage0_file"]
            exp_line = expected["line"]
            if not any(Path(d[0]).name == exp_file and int(d[1]) == exp_line for d in matched):
                raise LexerFailure(
                    "decision_mismatch",
                    f"{cid}: Stage 0 diagnostic location mismatch for {exp_file}:{exp_line}: {matched!r}",
                )


def _check_error_control(label, outcome, raw_bytes, exp_code):
    val = _check_driver_outcome(outcome, label)
    payload = _parse_strict_json(raw_bytes, label)
    if (
        tuple(payload.keys()) != ERR_PAYLOAD_KEYS
        or val["ok"]
        or val["packages"] != 0
        or val["modules"] != 0
        or val["imports"] != 0
        or f"E{val['code']:04d}" != exp_code
        or payload["status"] != "error"
        or payload["code"] != exp_code
        or not _strict_int(payload["reason"])
        or payload["reason"] <= 0
        or payload["reason"] != val["reason"]
        or payload["line"] != val["line"]
        or payload["column"] != val["column"]
    ):
        raise LexerFailure("outcome_mismatch", f"{label}: expected {exp_code}, observed outcome={val} payload={payload}")


def accept(recorder, binary, cc):
    recorder.run([binary, "check", DRIVER_MANIFEST], kind="decision_mismatch")
    root = recorder.directory / "f0-module-graph"
    root.mkdir()
    suffix = ".exe" if os.name == "nt" else ""
    artifact = root / ("module-graph-driver" + suffix)
    recorder.run([binary, "build", DRIVER_MANIFEST, "-o", artifact, "--cc", cc], kind="native_build_failure")
    standalone = root / "standalone"
    standalone.mkdir()
    copied = standalone / artifact.name
    shutil.copy2(artifact, copied)

    canonical_by_id = {}
    records = []
    for case in fixtures():
        case_dir = root / case["id"]
        proj_dir = case_dir / "project"
        proj_dir.mkdir(parents=True)
        manifest_path = materialize_case(proj_dir, case)

        # 1. Stage 0 differential oracle (`cappu check <manifest>`)
        expected = case["expected"]
        exp_exit = 0 if expected["status"] == "ok" else expected["stage0_exit"]
        s0_out = recorder.run(
            [binary, "check", manifest_path],
            expected=exp_exit,
            kind="decision_mismatch",
        )

        # 2. Collect closed bundle and run F0 Cappu in BOTH interpreter and isolated native C11 binary
        bundle_bytes = collect_bundle(manifest_path, reverse_order=False)
        bundle_path = case_dir / "bundle.txt"
        bundle_path.write_bytes(bundle_bytes)
        vm_out_path = case_dir / "vm.json"
        native_out_path = case_dir / "native.json"
        f0_exp_exit = 0 if expected["status"] == "ok" else (2 if expected["code"] == "E0002" else 1)

        vm = _parse_driver_stdout(recorder.run(
            [binary, "run", DRIVER_MANIFEST, "--input", bundle_path, "--output", vm_out_path, "--fuel", "5000000"],
            expected=f0_exp_exit,
            kind="execution_failure",
        ), f"{case['id']}:vm")
        native = _parse_driver_stdout(recorder.run(
            [copied, "--input", bundle_path, "--output", native_out_path, "--fuel", "5000000"],
            expected=f0_exp_exit,
            kind="execution_failure",
            cwd=standalone,
            env={**os.environ, "PATH": ""},
        ), f"{case['id']}:native")
        vm_json = vm_out_path.read_bytes()
        native_json = native_out_path.read_bytes()
        if vm != native or vm_json != native_json:
            raise LexerFailure("outcome_mismatch", f"{case['id']}: F0 interpreter and native backends differ")
        check_case_output(case, s0_out, native, native_json)
        canonical_by_id[case["id"]] = native_json

        # 3. For every valid case, also verify bundle/slot order permutation invariance in native binary.
        reordered_match = None
        if expected["status"] == "ok":
            rev_bundle = collect_bundle(manifest_path, reverse_order=True)
            rev_bundle_path = case_dir / "bundle-reversed.txt"
            rev_bundle_path.write_bytes(rev_bundle)
            rev_out_path = case_dir / "native-reversed.json"
            rev_native = _parse_driver_stdout(recorder.run(
                [copied, "--input", rev_bundle_path, "--output", rev_out_path, "--fuel", "5000000"],
                expected=0,
                kind="execution_failure",
                cwd=standalone,
                env={**os.environ, "PATH": ""},
            ), f"{case['id']}:reversed")
            if rev_native != native or rev_out_path.read_bytes() != native_json:
                raise LexerFailure("outcome_mismatch", f"{case['id']}: canonical output depends on bundle/slot order")
            reordered_match = True

        # 4. Cross-case canonical JSON equality (e.g. C1004 vs C1003 permuted [dependencies]).
        peer = case.get("same_canonical_json_as")
        if peer is not None:
            if canonical_by_id.get(peer) != native_json:
                raise LexerFailure("outcome_mismatch", f"{case['id']}: canonical output differs from {peer}")

        records.append({
            "id": case["id"],
            "name": case["name"],
            "status": "passed",
            "stage0_exit": exp_exit,
            "f0_outcome": native["value"],
            "canonical_json_sha256": digest_bytes(native_json),
            "bundle_order_invariant": reordered_match,
        })

    # 5. Controls: corrupt header & missing physical file identity metadata must be rejected with E0001 (exit 1).
    controls = [
        ("corrupt-bundle-control", b"CAPPU-PROJECT-BUNDLE 99\nEND\n"),
        (
            "bad-fid-metadata-control",
            b"CAPPU-PROJECT-BUNDLE 1\nROOT 0\nPKG 0 0 - 29\n[modules]\nmain = \"main.cappu\"\n\nEND\n",
        ),
    ]
    for label, payload_bytes in controls:
        ctrl_dir = root / label
        ctrl_dir.mkdir()
        ctrl_in = ctrl_dir / "input.txt"
        ctrl_in.write_bytes(payload_bytes)
        ctrl_out = ctrl_dir / "out.json"
        ctrl_res = _parse_driver_stdout(recorder.run(
            [copied, "--input", ctrl_in, "--output", ctrl_out, "--fuel", "1000000"],
            expected=1,
            kind="execution_failure",
            cwd=standalone,
            env={**os.environ, "PATH": ""},
        ), label)
        _check_error_control(label, ctrl_res, ctrl_out.read_bytes(), "E0001")

    return {
        "status": "passed",
        "binary": copied.relative_to(recorder.directory).as_posix(),
        "binary_sha256": digest(copied),
        "c_sha256": digest(artifact.with_suffix(".c")),
        "cases": records,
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
        ctx.report["f0_module_graph_manifest_sha256"] = digest(FIXTURES)
        ctx.report["f0_module_graph"] = accept(ctx.recorder, binary, ctx.cc)

    gate = verify.Gate("f0-module-graph", run, tools=("cc",))
    directory = (args.output or ROOT / "build/module-graph" / uuid.uuid4().hex).resolve()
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
    print(f"Module graph verification {report['status']} (scoped): {directory / 'report.json'}")
    return {"passed": 0, "failed": 1, "incomplete": 2}[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
