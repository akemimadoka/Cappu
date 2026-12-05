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


if __name__ == "__main__":
    unittest.main()
