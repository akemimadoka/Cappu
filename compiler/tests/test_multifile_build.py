"""Tool-independent controls for the A5.3 J2 multi-file build driver and verifier."""
import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from compiler import f0_build, verify_multifile_build


class MultifileBuildTests(unittest.TestCase):
    def test_standalone_missing_tool_retains_incomplete_scoped_report(self):
        previous = os.environ.get("CC")
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary) / "run"
            with contextlib.redirect_stdout(io.StringIO()):
                result = verify_multifile_build.main([
                    "--cappu", "missing-cappu",
                    "--cc", "cappu-no-such-cc",
                    "--output", str(directory),
                ])
            self.assertEqual(result, 2)
            report = json.loads((directory / "report.json").read_text(encoding="utf-8"))
            self.assertEqual(report["status"], "incomplete")
            self.assertEqual(report["kind"], "tool_missing")
            self.assertEqual(report["profile"], "scoped")
            self.assertFalse(report["complete_acceptance"])
        self.assertEqual(os.environ.get("CC"), previous)

    def test_required_cases_and_manifest_metadata_enforced(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "cases.json"
            path.write_text(json.dumps({"schema": 1, "cases": []}), encoding="utf-8")
            with patch.object(verify_multifile_build, "FIXTURES", path):
                with self.assertRaisesRegex(verify_multifile_build.LexerFailure, "active schema-1 manifest"):
                    verify_multifile_build.fixtures()

            path.write_text(
                json.dumps({"schema": 1, "component": "multifile-build", "status": "active", "cases": []}),
                encoding="utf-8",
            )
            with patch.object(verify_multifile_build, "FIXTURES", path):
                with self.assertRaisesRegex(verify_multifile_build.LexerFailure, "missing or repeated"):
                    verify_multifile_build.fixtures()

    def test_output_alias_guard_catches_canonical_path_hardlink_and_duplicate_outputs(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            manifest = root / "cappu.toml"
            src = root / "main.cappu"
            manifest.write_text('[modules]\nmain = "main.cappu"\n', encoding="utf-8")
            src.write_text("fn main() -> i32 { return 0; }\n", encoding="utf-8")

            # Direct canonical path alias to source
            self.assertIsNotNone(f0_build.check_output_aliases(manifest, [src]))
            # Direct canonical path alias to manifest
            self.assertIsNotNone(f0_build.check_output_aliases(manifest, [manifest]))
            # Hardlink alias to source
            hl = root / "aliased_out"
            os.link(src, hl)
            self.assertIsNotNone(f0_build.check_output_aliases(manifest, [hl]))
            # Duplicate outputs
            out_a = root / "app"
            self.assertIsNotNone(f0_build.check_output_aliases(manifest, [out_a, out_a]))
            # Distinct clean outputs pass
            self.assertIsNone(f0_build.check_output_aliases(manifest, [out_a, root / "app.c"]))

    def test_interface_hash_cross_check_rejects_consumer_producer_mismatch(self):
        dep_cappui = '{"deps":[],"features":["scalar-v1"],"format":1,"kind":"header","module":"root::lib","package":"root","spec":"0.4.29","target":{"abi":"c11-v1","endian":"little","layout":"c11-v1","ptr_bits":64}}\n'
        good_sha = verify_multifile_build.digest_bytes(dep_cappui.encode("utf-8"))
        wrong_sha = "0" * 64
        main_cappui = (
            '{"deps":[{"module":"root::lib","sha256":"' + wrong_sha
            + '"}],"features":["scalar-v1"],"format":1,"kind":"header","module":"root::main","package":"root","spec":"0.4.29","target":{"abi":"c11-v1","endian":"little","layout":"c11-v1","ptr_bits":64}}\n'
        )
        main_sha = verify_multifile_build.digest_bytes(main_cappui.encode("utf-8"))
        err = f0_build._verify_interface_hashes([
            {"id": "root::lib", "cappui": dep_cappui, "interface_sha256": good_sha},
            {"id": "root::main", "cappui": main_cappui, "interface_sha256": main_sha},
        ])
        self.assertIsNotNone(err)

    def test_driver_envelope_rejects_bad_types_and_extra_keys(self):
        good = {
            "status": "returned",
            "issued": [],
            "consumed": [],
            "capabilities_consumed": [],
            "choices_used": 0,
            "value": {
                "stage": 0,
                "ok": True,
                "code": 0,
                "reason": 0,
                "line": 0,
                "column": 0,
                "modules": 2,
                "functions": 3,
                "interfaces": 2,
            },
        }
        verify_multifile_build._check_driver_envelope(good, "good")

        bad_bool = json.loads(json.dumps(good))
        bad_bool["value"]["ok"] = 1
        with self.assertRaises(verify_multifile_build.LexerFailure):
            verify_multifile_build._check_driver_envelope(bad_bool, "bad-ok")

        bad_int = json.loads(json.dumps(good))
        bad_int["value"]["stage"] = False
        with self.assertRaises(verify_multifile_build.LexerFailure):
            verify_multifile_build._check_driver_envelope(bad_int, "bad-stage")

        bad_extra = json.loads(json.dumps(good))
        bad_extra["extra"] = 1
        with self.assertRaises(verify_multifile_build.LexerFailure):
            verify_multifile_build._check_driver_envelope(bad_extra, "bad-extra")

    def _run_mocked_publish_failure(self, fail_target_kind, *, fail_restore_c=False):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            proj = root / "proj"
            out_dir = root / "out"
            art_dir = root / "artifacts"
            proj.mkdir()
            out_dir.mkdir()
            manifest = proj / "cappu.toml"
            src = proj / "main.cappu"
            manifest.write_text('[modules]\nmain = "main.cappu"\n', encoding="utf-8")
            src.write_text("fn main() -> i32 { return 7; }\n", encoding="utf-8")

            fake_driver = root / "fake-driver"
            fake_driver.write_bytes(b"driver-bytes")
            fake_cc = root / "fake-cc"
            fake_cc.write_bytes(b"cc-bytes")

            target_exe = out_dir / "app.exe"
            target_c = out_dir / "app.c"
            old_exe = b"OLD-EXECUTABLE-BYTES"
            old_c = b"/* OLD-C-BYTES */"
            target_exe.write_bytes(old_exe)
            target_c.write_bytes(old_c)

            cappui = (
                '{"deps":[],"features":["scalar-v1"],"format":1,"kind":"header",'
                '"module":"root::main","package":"root","spec":"0.4.29",'
                '"target":{"abi":"c11-v1","endian":"little","layout":"c11-v1","ptr_bits":64}}\n'
            )
            cappui_sha = verify_multifile_build.digest_bytes(cappui.encode("utf-8"))
            driver_payload = {
                "status": "ok",
                "graph_digest": "0" * 64,
                "c_source": "int main(void) { return 0; }\n",
                "modules": [
                    {
                        "id": "root::main",
                        "cappui": cappui,
                        "check": '{"format":1,"kind":"check"}\n',
                        "interface_sha256": cappui_sha,
                        "source_sha256": "1" * 64,
                    }
                ],
            }
            driver_stdout = json.dumps({
                "status": "returned",
                "issued": [],
                "consumed": [],
                "capabilities_consumed": [],
                "choices_used": 0,
                "value": {
                    "stage": 0, "ok": True, "code": 0, "reason": 0,
                    "line": 0, "column": 0, "modules": 1, "functions": 1, "interfaces": 1,
                },
            })

            class FakeProc:
                def __init__(self, returncode, stdout="", stderr=""):
                    self.returncode = returncode
                    self.stdout = stdout
                    self.stderr = stderr

            def fake_run(cmd, **kwargs):
                if str(cmd[0]) == str(fake_driver):
                    out_idx = cmd.index("--output") + 1
                    Path(cmd[out_idx]).write_text(json.dumps(driver_payload), encoding="utf-8")
                    return FakeProc(0, stdout=driver_stdout)
                if str(cmd[0]) == str(fake_cc):
                    out_idx = cmd.index("-o") + 1
                    Path(cmd[out_idx]).write_bytes(b"NEW-EXECUTABLE-BYTES")
                    return FakeProc(0)
                raise AssertionError(f"unexpected subprocess command: {cmd}")

            real_replace = os.replace
            replaced_order = []

            def failing_replace(src_p, dst_p):
                src_name = Path(src_p).name
                dst = Path(dst_p)
                if fail_restore_c and src_name.startswith(".cappu-restore-") and dst == target_c:
                    raise PermissionError("Access is denied: restore of target .c failed")
                if fail_target_kind == "exe" and dst == target_exe:
                    raise PermissionError("Access is denied: target executable is locked")
                if fail_target_kind == "c" and dst == target_c:
                    raise PermissionError("Access is denied: target .c is locked")
                if not src_name.startswith(".cappu-restore-"):
                    replaced_order.append(dst)
                return real_replace(src_p, dst_p)

            with patch.object(f0_build.subprocess, "run", side_effect=fake_run), patch.object(
                f0_build.os, "replace", side_effect=failing_replace
            ):
                res = f0_build.build_project(
                    manifest,
                    target_exe,
                    build_driver_exe=fake_driver,
                    cc=str(fake_cc),
                    emit_c_path=target_c,
                    artifacts_dir=art_dir,
                )

            if fail_restore_c:
                self.assertEqual(res["status"], "error")
                self.assertEqual(res["category"], "publish_rollback_failed")
                self.assertEqual(res["exit_code"], 5)
                self.assertIn(str(target_c), res["unrestored_paths"])
                self.assertEqual(target_exe.read_bytes(), old_exe)
                backup_dir = Path(res["backup_dir"])
                staging_dir = Path(res["staging_dir"])
                self.assertTrue(backup_dir.is_dir())
                self.assertTrue(staging_dir.is_dir())
                backups = [p.read_bytes() for p in backup_dir.iterdir()]
                self.assertIn(old_c, backups)
            else:
                self.assertEqual(res["status"], "error")
                self.assertEqual(res["category"], "publish_failed")
                self.assertEqual(res["exit_code"], 4)
                self.assertEqual(target_exe.read_bytes(), old_exe)
                self.assertEqual(target_c.read_bytes(), old_c)
                self.assertFalse(art_dir.exists())
                stray = [p.name for p in out_dir.iterdir() if p.name.startswith(".cappu-")]
                self.assertEqual(stray, [])
                if fail_target_kind == "exe":
                    # Verify output_exe was attempted AFTER .c and interface artifacts (final commit point)
                    self.assertIn(target_c, replaced_order)

    def test_publish_failure_on_exe_rolls_back_c_and_interfaces_and_cleans_staging(self):
        self._run_mocked_publish_failure("exe")

    def test_publish_failure_on_c_rolls_back_interfaces_without_touching_exe(self):
        self._run_mocked_publish_failure("c")

    def test_publish_rollback_failure_reports_distinct_category_and_preserves_backup(self):
        self._run_mocked_publish_failure("exe", fail_restore_c=True)

    def test_artifact_stem_encoding_is_injective_reversible_and_case_insensitive_safe(self):
        samples = [
            "root::main",
            "root::lib::util",
            "root::lib__util",
            "root::lib-util",
            "root::lib_util",
            "root::Foo",
            "root::foo",
            "dep:a/b::util",
            "dep:a_b::util",
            "dep:a::b::util",
            "dep:a-b::util",
            "dep:my_pkg::sub::mod",
            "dep:my_pkg::sub__mod",
            "root::a:::b",
        ]
        stems = {}
        for mod_id in samples:
            stem = f0_build._safe_artifact_stem(mod_id)
            self.assertRegex(stem, r"^[a-z0-9_-]+$")
            self.assertEqual(stem, stem.lower())
            self.assertEqual(f0_build._decode_artifact_stem(stem), mod_id)
            self.assertNotIn(stem, stems, f"collision for {mod_id} and {stems.get(stem)}")
            stems[stem] = mod_id

        # Overlong module identities stay bounded, distinct, and disjoint from reversible stems.
        long_a = "dep:" + "/".join(["pkg"] * 35) + "::alpha"
        long_b = "dep:" + "/".join(["pkg"] * 35) + "::beta"
        stem_a = f0_build._safe_artifact_stem(long_a)
        stem_b = f0_build._safe_artifact_stem(long_b)
        self.assertNotEqual(stem_a, stem_b)
        self.assertLessEqual(len(stem_a), 120)
        self.assertLessEqual(len(stem_b), 120)
        self.assertIn("_h", stem_a)
        self.assertIn("_h", stem_b)
        for short_stem in stems:
            self.assertNotIn("_h", short_stem)

    def test_cli_and_api_share_default_fuel_and_honor_explicit_override(self):
        seen_fuels = []

        def fake_build_project(*args, **kwargs):
            seen_fuels.append(kwargs["fuel"])
            return {"status": "ok", "exit_code": 0}

        with patch.object(f0_build, "build_project", side_effect=fake_build_project):
            with patch("builtins.print"):
                rc_default = f0_build.main(["cappu.toml", "-o", "app.exe", "--build-driver", "driver.exe"])
                rc_low = f0_build.main(["cappu.toml", "-o", "app.exe", "--build-driver", "driver.exe", "--fuel", "1000"])
        self.assertEqual(rc_default, 0)
        self.assertEqual(rc_low, 0)
        self.assertEqual(seen_fuels, [f0_build.DEFAULT_FUEL, 1000])
        self.assertEqual(f0_build.DEFAULT_FUEL, 200000000)


if __name__ == "__main__":
    unittest.main()
