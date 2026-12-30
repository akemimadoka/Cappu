"""Thin J2 host orchestrator for F0 A5.3 real multi-file builds.

Host responsibilities (per docs/compiler/interfaces.md):
- Collect closed project bytes and physical file identities (delegating all manifest,
  module-graph, semantic, interface, and C11 generation decisions to the Cappu binary).
- Reject output path aliasing against any project input or other output (canonical path,
  symlinks, and hardlinks) before writing any byte.
- Run Cappu build-driver and external C compiler strictly inside an isolated staging
  directory, publishing .cappui/.cappui.check/.c/executable only after all checks and
  C compilation succeed so failures preserve existing target artifacts byte-for-byte.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import uuid

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler.verify_module_graph import (
    collect_bundle,
    _host_parse_manifest_hint,
    _is_valid_source_root_syntax,
    _discover_source_root_modules,
)

SPEC_VERSION = "0.4.29"
TARGET_ABI = "c11-v1"
TARGET_ENDIAN = "little"
TARGET_LAYOUT = "c11-v1"
TARGET_PTR_BITS = 64
TRUST_BINDING = "none-v1"
DEFAULT_FUEL = 200000000


def _loads_strict_json(text):
    """Parse JSON while rejecting duplicate object keys."""
    def hook(pairs):
        obj = {}
        for k, v in pairs:
            if k in obj:
                raise ValueError(f"duplicate JSON key: {k!r}")
            obj[k] = v
        return obj

    return json.loads(text, object_pairs_hook=hook)


def _file_identity(path):
    st = os.stat(path)
    return (st.st_dev, st.st_ino)


def _discover_project_files(root_manifest):
    """Collect canonical paths and physical (st_dev, st_ino) IDs of all project inputs."""
    seen_pkgs = set()
    files = set()
    fids = set()

    def walk(manifest_path, depth):
        if depth > 128:
            return
        try:
            canon = Path(manifest_path).resolve(strict=True)
        except OSError:
            return
        if canon in seen_pkgs or not canon.is_file():
            return
        seen_pkgs.add(canon)
        files.add(canon)
        fids.add(_file_identity(canon))
        raw = canon.read_bytes()
        pkg_root = canon.parent
        seen_modules, source_root, mod_entries, dep_entries = _host_parse_manifest_hint(raw)
        if seen_modules:
            mod_paths = [pkg_root / rel for _, rel in mod_entries]
        else:
            effective_source = source_root if source_root is not None else "src"
            if _is_valid_source_root_syntax(effective_source):
                disc_failed, disc_mods = _discover_source_root_modules(pkg_root, effective_source)
                mod_paths = [] if disc_failed else [p for _, p in disc_mods]
            else:
                mod_paths = []
        for mp in mod_paths:
            try:
                mc = mp.resolve(strict=True)
            except OSError:
                continue
            if mc.is_file():
                files.add(mc)
                fids.add(_file_identity(mc))
        for _, rel in dep_entries:
            walk(pkg_root / rel, depth + 1)

    walk(root_manifest, 0)
    return files, fids


def check_output_aliases(root_manifest, output_paths):
    """Reject any output that aliases an input file or another output via path/symlink/hardlink."""
    input_paths, input_fids = _discover_project_files(root_manifest)
    out_resolved = []
    out_fids = set()
    for raw_p in output_paths:
        if raw_p is None:
            continue
        p = Path(raw_p)
        resolved = p.resolve(strict=False)
        if resolved in input_paths:
            return f"output path {p} aliases project input {resolved}"
        if resolved in out_resolved:
            return f"duplicate output path {p} -> {resolved}"
        if p.exists():
            fid = _file_identity(p)
            if fid in input_fids:
                return f"output path {p} aliases a project input via symlink/hardlink"
            if fid in out_fids:
                return f"output path {p} aliases another output via symlink/hardlink"
            out_fids.add(fid)
        out_resolved.append(resolved)
    return None


def assemble_build_bundle(root_manifest, tool_fingerprint):
    proj_bundle = collect_bundle(root_manifest, reverse_order=False)
    buf = bytearray()
    buf.extend(b"CAPPU-BUILD-BUNDLE 1\n")

    def put_field(tag, text):
        b = text.encode("utf-8")
        buf.extend(f"{tag} {len(b)}\n".encode("ascii"))
        buf.extend(b + b"\n")

    put_field("SPEC", SPEC_VERSION)
    abi_b = TARGET_ABI.encode("utf-8")
    end_b = TARGET_ENDIAN.encode("utf-8")
    lay_b = TARGET_LAYOUT.encode("utf-8")
    buf.extend(f"TARGET {len(abi_b)} {len(end_b)} {len(lay_b)} {TARGET_PTR_BITS}\n".encode("ascii"))
    buf.extend(abi_b + b"\n" + end_b + b"\n" + lay_b + b"\n")
    put_field("TOOL", tool_fingerprint)
    put_field("TRUST", TRUST_BINDING)
    buf.extend(f"PROJECT_BUNDLE {len(proj_bundle)}\n".encode("ascii"))
    buf.extend(proj_bundle + b"\n")
    buf.extend(b"END\n")
    return bytes(buf)


def _resolve_cc(cc):
    if cc:
        candidate = Path(cc)
        if candidate.is_file():
            return str(candidate)
        found = shutil.which(cc)
        return found
    for name in (os.environ.get("CC"), "cc", "gcc", "clang"):
        if not name:
            continue
        found = shutil.which(name)
        if found:
            return found
    return None


def _verify_interface_hashes(modules):
    """Cross-verify that every consumer's recorded dependency hash equals producer's actual .cappui SHA-256."""
    actual = {}
    for m in modules:
        raw_cappui = m["cappui"].encode("utf-8")
        h = hashlib.sha256(raw_cappui).hexdigest()
        if h != m["interface_sha256"]:
            return f"module {m['id']}: interface_sha256 mismatch ({m['interface_sha256']} != {h})"
        actual[m["id"]] = h
    for m in modules:
        header = json.loads(m["cappui"].splitlines()[0])
        for dep in header.get("deps", []):
            if actual.get(dep["module"]) != dep["sha256"]:
                return f"module {m['id']}: consumer dep hash for {dep['module']} disagrees with producer"
    return None


_MAX_STEM_LEN = 120


def _safe_artifact_stem(canon_id):
    """Injective, case-insensitive-safe ASCII filename stem for a canonical module identity.

    Encoding over UTF-8 bytes of `canon_id`:
    - `"::"` -> `"-"` (greedy left-to-right; literal `"-"` is escaped as `"_2d"`,
      single `":"` as `"_3a"`).
    - Lowercase ASCII `[a-z0-9]` -> literal byte.
    - All other bytes (including uppercase `[A-Z]`, `"_"`, `"-"`, `":"`, `"/"`, and
      non-ASCII UTF-8) -> `"_<2 lowercase hex>"`.

    Because the alphabet is strictly `[a-z0-9_-]` and every token is prefix-free,
    distinct module identities never collide even on case-insensitive filesystems
    (e.g. `root::lib::util` vs `root::lib__util`, `root::Foo` vs `root::foo`,
    `dep:a/b::c` vs `dep:a_b::c`). Stems longer than `_MAX_STEM_LEN` fall back to
    `<prefix>_h<sha256(utf8)>`, which is disjoint from untruncated stems (`'h'` is
    not a hex digit).
    """
    raw = canon_id.encode("utf-8")
    out = []
    i = 0
    n = len(raw)
    while i < n:
        if i + 1 < n and raw[i] == 0x3A and raw[i + 1] == 0x3A:
            out.append("-")
            i += 2
            continue
        b = raw[i]
        if (0x61 <= b <= 0x7A) or (0x30 <= b <= 0x39):
            out.append(chr(b))
        else:
            out.append(f"_{b:02x}")
        i += 1
    encoded = "".join(out)
    if len(encoded) > _MAX_STEM_LEN:
        return f"{encoded[:48]}_h{hashlib.sha256(raw).hexdigest()}"
    return encoded


def _decode_artifact_stem(stem):
    """Inverse of `_safe_artifact_stem` for non-truncated stems."""
    buf = bytearray()
    i = 0
    n = len(stem)
    while i < n:
        ch = stem[i]
        if ch == "-":
            buf.extend(b"::")
            i += 1
        elif ch == "_":
            if i + 2 >= n or stem[i + 1] == "h":
                raise ValueError(f"cannot invert truncated or malformed stem: {stem!r}")
            buf.append(int(stem[i + 1 : i + 3], 16))
            i += 3
        else:
            buf.append(ord(ch))
            i += 1
    return buf.decode("utf-8")


def build_project(
    manifest_path,
    output_exe,
    *,
    build_driver_exe,
    cc=None,
    cc_args=(),
    emit_c_path=None,
    artifacts_dir=None,
    fuel=DEFAULT_FUEL,
    timeout=120,
):
    """Execute a full J2-compliant multi-file F0 build and return a structured result dict."""
    manifest_path = Path(manifest_path)
    output_exe = Path(output_exe)
    emit_c = Path(emit_c_path) if emit_c_path is not None else output_exe.with_suffix(".c")

    # 1. Output alias guard BEFORE touching any file (canonical path, symlink, hardlink).
    alias_err = check_output_aliases(manifest_path, [output_exe, emit_c])
    if alias_err is not None:
        return {"status": "error", "category": "output_alias", "exit_code": 4, "message": alias_err}

    # 2. Isolated staging directory next to output_exe (same filesystem for atomic os.replace).
    output_exe.parent.mkdir(parents=True, exist_ok=True)
    if emit_c.parent != output_exe.parent:
        emit_c.parent.mkdir(parents=True, exist_ok=True)
    staging = output_exe.parent / f".cappu-stage-{uuid.uuid4().hex}"
    staging.mkdir(parents=True, exist_ok=False)
    preserve_staging = False

    try:
        driver_sha = hashlib.sha256(Path(build_driver_exe).read_bytes()).hexdigest()[:12]
        tool_fp = f"f0-a5.3@{driver_sha}"
        bundle_bytes = assemble_build_bundle(manifest_path, tool_fp)
        bundle_in = staging / "build-bundle.txt"
        driver_out = staging / "driver-output.json"
        bundle_in.write_bytes(bundle_bytes)

        # 3. Invoke standalone Cappu build-driver in isolated PATH="" environment.
        proc = subprocess.run(
            [str(build_driver_exe), "--input", str(bundle_in), "--output", str(driver_out), "--fuel", str(fuel)],
            capture_output=True,
            text=True,
            cwd=str(staging),
            env={**os.environ, "PATH": ""},
            timeout=timeout,
            check=False,
        )
        if not driver_out.is_file():
            return {
                "status": "error",
                "category": "frontend_error",
                "exit_code": proc.returncode or 1,
                "message": f"build-driver failed without output: {proc.stderr}",
            }
        payload = _loads_strict_json(driver_out.read_text(encoding="utf-8"))
        driver_envelope = _loads_strict_json(proc.stdout)

        if proc.returncode != 0 or payload.get("status") != "ok":
            cat = "unsupported_feature" if proc.returncode == 2 else "frontend_error"
            return {
                "status": "error",
                "category": cat,
                "exit_code": proc.returncode,
                "code": payload.get("code", "E0001"),
                "driver_outcome": driver_envelope,
                "payload": payload,
            }

        # 4. Final producer-vs-consumer interface hash verification before C compile.
        hash_err = _verify_interface_hashes(payload["modules"])
        if hash_err is not None:
            return {"status": "error", "category": "frontend_error", "exit_code": 1, "message": hash_err}

        # 5. Stage C source and compile ONLY inside staging directory.
        staged_c = staging / "program.c"
        staged_exe = staging / output_exe.name
        staged_c.write_text(payload["c_source"], encoding="utf-8", newline="\n")

        resolved_cc = _resolve_cc(cc)
        if resolved_cc is None:
            return {
                "status": "error",
                "category": "tool_missing",
                "exit_code": 4,
                "message": f"C compiler not found: {cc or 'CC'}",
            }

        c_cmd = [resolved_cc, "-std=c11", "-Wall", "-Wextra", *cc_args, str(staged_c), "-o", str(staged_exe)]
        try:
            c_proc = subprocess.run(
                c_cmd,
                capture_output=True,
                text=True,
                cwd=str(staging),
                timeout=timeout,
                check=False,
            )
        except OSError as error:
            return {
                "status": "error",
                "category": "tool_missing",
                "exit_code": 4,
                "message": str(error),
            }
        if c_proc.returncode != 0 or not staged_exe.is_file():
            return {
                "status": "error",
                "category": "c_compile_failed",
                "exit_code": 4,
                "message": c_proc.stderr or c_proc.stdout or f"C compiler exited {c_proc.returncode}",
            }

        # 6. All checks + C compilation succeeded -> stage interface artifacts, then publish
        #    with output_exe committed LAST as the J2 commit point and full rollback on any OSError.
        published_interfaces = []
        publish_plan = []
        art_dir_existed = True
        if artifacts_dir is not None:
            art_dir = Path(artifacts_dir)
            art_dir_existed = art_dir.exists()
            for mod in payload["modules"]:
                stem = _safe_artifact_stem(mod["id"])
                staged_ui = staging / f"{stem}.cappui"
                staged_chk = staging / f"{stem}.cappui.check"
                staged_ui.write_text(mod["cappui"], encoding="utf-8", newline="\n")
                staged_chk.write_text(mod["check"], encoding="utf-8", newline="\n")
                dst_ui = art_dir / f"{stem}.cappui"
                dst_chk = art_dir / f"{stem}.cappui.check"
                publish_plan.append((staged_ui, dst_ui))
                publish_plan.append((staged_chk, dst_chk))
                published_interfaces.append({
                    "id": mod["id"],
                    "interface_sha256": mod["interface_sha256"],
                    "source_sha256": mod["source_sha256"],
                    "cappui": str(dst_ui),
                    "check": str(dst_chk),
                })

        publish_plan.append((staged_c, emit_c))
        publish_plan.append((staged_exe, output_exe))  # Final atomic commit point

        full_alias_err = check_output_aliases(manifest_path, [dst for _, dst in publish_plan])
        if full_alias_err is not None:
            return {"status": "error", "category": "output_alias", "exit_code": 4, "message": full_alias_err}

        backup_dir = staging / "publish-backup"
        backup_dir.mkdir(exist_ok=False)
        committed = []
        try:
            for idx, (src_path, dst_path) in enumerate(publish_plan):
                existed_before = dst_path.is_file()
                backup_path = None
                if existed_before:
                    backup_path = backup_dir / f"bak-{idx}"
                    shutil.copy2(dst_path, backup_path)
                dst_path.parent.mkdir(parents=True, exist_ok=True)
                if src_path.parent == dst_path.parent or dst_path.parent == staging.parent:
                    os.replace(src_path, dst_path)
                else:
                    tmp_dst = dst_path.parent / f".cappu-pub-{uuid.uuid4().hex}"
                    try:
                        shutil.copy2(src_path, tmp_dst)
                        os.replace(tmp_dst, dst_path)
                    except OSError:
                        if tmp_dst.exists():
                            try:
                                tmp_dst.unlink()
                            except OSError:
                                pass
                        raise
                committed.append((dst_path, existed_before, backup_path))
        except OSError as error:
            unrestored_paths = []
            for dst_path, existed_before, backup_path in reversed(committed):
                try:
                    if existed_before and backup_path is not None and backup_path.is_file():
                        tmp_restore = dst_path.parent / f".cappu-restore-{uuid.uuid4().hex}"
                        try:
                            shutil.copy2(backup_path, tmp_restore)
                            os.replace(tmp_restore, dst_path)
                        except OSError:
                            if tmp_restore.exists():
                                try:
                                    tmp_restore.unlink()
                                except OSError:
                                    pass
                            raise
                    else:
                        if dst_path.exists():
                            dst_path.unlink()
                except OSError:
                    unrestored_paths.append(str(dst_path))
            if artifacts_dir is not None and not art_dir_existed and not unrestored_paths:
                try:
                    Path(artifacts_dir).rmdir()
                except OSError:
                    pass
            if unrestored_paths:
                preserve_staging = True
                return {
                    "status": "error",
                    "category": "publish_rollback_failed",
                    "exit_code": 5,
                    "message": str(error),
                    "unrestored_paths": unrestored_paths,
                    "backup_dir": str(backup_dir),
                    "staging_dir": str(staging),
                }
            return {
                "status": "error",
                "category": "publish_failed",
                "exit_code": 4,
                "message": str(error),
            }

        return {
            "status": "ok",
            "exit_code": 0,
            "graph_digest": payload["graph_digest"],
            "driver_outcome": driver_envelope,
            "c_path": str(emit_c),
            "c_sha256": hashlib.sha256(emit_c.read_bytes()).hexdigest(),
            "exe_path": str(output_exe),
            "exe_sha256": hashlib.sha256(output_exe.read_bytes()).hexdigest(),
            "modules": [
                {
                    "id": m["id"],
                    "interface_sha256": m["interface_sha256"],
                    "source_sha256": m["source_sha256"],
                }
                for m in payload["modules"]
            ],
            "published_interfaces": published_interfaces,
        }
    finally:
        if not preserve_staging:
            shutil.rmtree(staging, ignore_errors=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("-o", "--output", type=Path, required=True)
    parser.add_argument("--build-driver", type=Path, required=True)
    parser.add_argument("--cc")
    parser.add_argument("--cc-arg", action="append", default=[])
    parser.add_argument("--emit-c", type=Path)
    parser.add_argument("--artifacts-dir", type=Path)
    parser.add_argument("--fuel", type=int, default=DEFAULT_FUEL)
    args = parser.parse_args(argv)
    res = build_project(
        args.manifest,
        args.output,
        build_driver_exe=args.build_driver,
        cc=args.cc,
        cc_args=tuple(args.cc_arg),
        emit_c_path=args.emit_c,
        artifacts_dir=args.artifacts_dir,
        fuel=args.fuel,
    )
    print(json.dumps(res, sort_keys=True, ensure_ascii=False))
    return res["exit_code"]


if __name__ == "__main__":
    raise SystemExit(main())
