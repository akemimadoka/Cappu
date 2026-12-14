"""Automated tests for the minimal Cappu stdio LSP server (Issue #64 T3)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.lsp import cappu_lsp


def _send_framed(proc: subprocess.Popen[bytes], payload: dict) -> None:
    assert proc.stdin is not None
    cappu_lsp.write_lsp_message(proc.stdin, payload)


def _recv_framed(proc: subprocess.Popen[bytes]) -> dict:
    assert proc.stdout is not None
    msg = cappu_lsp.read_lsp_message(proc.stdout)
    assert msg is not None, "unexpected EOF from LSP server"
    return msg


class LspCoordinateAndSymbolTests(unittest.TestCase):
    def test_utf8_byte_offset_to_utf16_utf8_utf32_with_cjk_emoji_and_crlf(self):
        # Line 0: "// 中文 🚀\r\n"
        # Line 1: "fn main() -> u32 {\r\n"
        # Line 2: "    /* 汉字🚀 */ return true;\r\n"
        text = "// 中文 🚀\r\nfn main() -> u32 {\r\n    /* 汉字🚀 */ return true;\r\n}\r\n"
        raw = text.encode("utf-8")
        true_offset = raw.index(b"true")

        # Line 2 prefix before "true": "    /* 汉字🚀 */ return "
        # UTF-16: 4 + 3 + 2 (汉字) + 2 (🚀) + 4 (" */ ") + 7 = 22 code units
        # UTF-8:  4 + 3 + 6 (汉字) + 4 (🚀) + 4 (" */ ") + 7 = 28 bytes
        # UTF-32: 4 + 3 + 2 (汉字) + 1 (🚀) + 4 (" */ ") + 7 = 21 scalar values
        self.assertEqual(
            cappu_lsp.utf8_byte_offset_to_position(text, true_offset, "utf-16"),
            {"line": 2, "character": 22},
        )
        self.assertEqual(
            cappu_lsp.utf8_byte_offset_to_position(text, true_offset, "utf-8"),
            {"line": 2, "character": 28},
        )
        self.assertEqual(
            cappu_lsp.utf8_byte_offset_to_position(text, true_offset, "utf-32"),
            {"line": 2, "character": 21},
        )

    def test_uri_path_roundtrip_with_spaces_and_verbatim(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "dir with spaces" / "utf8 test.cappu"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("fn main() {}\n", encoding="utf-8")
            uri = cappu_lsp.path_to_uri(p)
            self.assertIn("dir%20with%20spaces", uri)
            back = cappu_lsp.uri_to_path(uri)
            self.assertIsNotNone(back)
            self.assertEqual(back.resolve(), p.resolve())
        self.assertEqual(
            cappu_lsp.strip_windows_verbatim(r"\\?\G:\Projects\Cappu\a.cappu"),
            r"G:\Projects\Cappu\a.cappu",
        )

    def test_document_symbols_skip_comments_and_respect_encoding(self):
        text = (
            "// fn ignored_line() {}\n"
            "/* fn ignored_block() {} /* nested class Ignored {} */ */\n"
            "linear concept Live {}\n"
            "class Ticket { /* 汉字🚀 */ id: u32 }\n"
            "struct Pair { a: u32, b: u32 }\n"
            "union Raw { a: u32, b: bool }\n"
            "/* 🚀 */ fn main() -> u32 { return 0u32; }\n"
        )
        syms_16 = cappu_lsp.extract_document_symbols(text, "utf-16")
        self.assertEqual(
            [(s["name"], s["kind"]) for s in syms_16],
            [
                ("Live", cappu_lsp.SYMBOL_KIND_INTERFACE),
                ("Ticket", cappu_lsp.SYMBOL_KIND_CLASS),
                ("Pair", cappu_lsp.SYMBOL_KIND_STRUCT),
                ("Raw", cappu_lsp.SYMBOL_KIND_STRUCT),
                ("main", cappu_lsp.SYMBOL_KIND_FUNCTION),
            ],
        )
        # On line 6: "/* 🚀 */ fn main() -> u32 ..."
        # UTF-16 before "main": "/* " (3) + "🚀" (2) + " */ fn " (7) = 12
        # UTF-8  before "main": "/* " (3) + "🚀" (4) + " */ fn " (7) = 14
        main_16 = syms_16[-1]
        self.assertEqual(main_16["selectionRange"]["start"], {"line": 6, "character": 12})
        syms_8 = cappu_lsp.extract_document_symbols(text, "utf-8")
        self.assertEqual(syms_8[-1]["selectionRange"]["start"], {"line": 6, "character": 14})

    def test_document_symbols_skip_byte_string_literals(self):
        text = (
            'fn before() -> &[u8] {\n'
            '    let a = b"{ fn fake_inside() {}";\n'
            '    let b = b"\\"}} class Fake {}";\n'
            '    let c = b"unclosed {\n'
            '    return b"ok\\xFF";\n'
            '}\n'
            'fn after() -> u32 { return 1u32; }\n'
        )
        syms = cappu_lsp.extract_document_symbols(text, "utf-16")
        self.assertEqual(
            [(s["name"], s["kind"]) for s in syms],
            [
                ("before", cappu_lsp.SYMBOL_KIND_FUNCTION),
                ("after", cappu_lsp.SYMBOL_KIND_FUNCTION),
            ],
        )
        self.assertEqual(syms[1]["selectionRange"]["start"], {"line": 6, "character": 3})

    def test_document_symbols_support_d065_type_shapes(self):
        text = (
            "import type::helper;\n"
            "pub type Point = { x: i32, y: i32 };\n"
            "type Boxed<T> = { value: T };\n"
            "pub type Raw = union {\n"
            "    a: u32,\n"
            "    b: bool,\n"
            "};\n"
            "struct Legacy { x: u8 }\n"
            "fn main() -> u32 { return 0u32; }\n"
        )
        syms = cappu_lsp.extract_document_symbols(text, "utf-16")
        self.assertEqual(
            [(s["name"], s["kind"]) for s in syms],
            [
                ("Point", cappu_lsp.SYMBOL_KIND_STRUCT),
                ("Boxed", cappu_lsp.SYMBOL_KIND_STRUCT),
                ("Raw", cappu_lsp.SYMBOL_KIND_STRUCT),
                ("Legacy", cappu_lsp.SYMBOL_KIND_STRUCT),
                ("main", cappu_lsp.SYMBOL_KIND_FUNCTION),
            ],
        )
        # Point spans from `type` through trailing `;` on line 1.
        self.assertEqual(syms[0]["range"]["start"], {"line": 1, "character": 4})
        self.assertEqual(syms[0]["range"]["end"], {"line": 1, "character": 36})
        # Raw spans across `union { ... };` from line 3 through line 6.
        self.assertEqual(syms[2]["range"]["start"], {"line": 3, "character": 4})
        self.assertEqual(syms[2]["range"]["end"], {"line": 6, "character": 2})

    def test_document_symbols_non_decl_type_in_signatures(self):
        text = (
            "fn f(type:usize)->usize{return type;}\n"
            "fn g() -> m::type::T { }\n"
            "fn main() -> u32 { return 0u32; }\n"
        )
        syms = cappu_lsp.extract_document_symbols(text, "utf-16")
        self.assertEqual(
            [(s["name"], s["kind"]) for s in syms],
            [
                ("f", cappu_lsp.SYMBOL_KIND_FUNCTION),
                ("g", cappu_lsp.SYMBOL_KIND_FUNCTION),
                ("main", cappu_lsp.SYMBOL_KIND_FUNCTION),
            ],
        )
        self.assertEqual(syms[0]["range"]["start"], {"line": 0, "character": 0})
        self.assertEqual(syms[0]["range"]["end"], {"line": 0, "character": 37})
        self.assertEqual(syms[1]["range"]["start"], {"line": 1, "character": 0})
        self.assertEqual(syms[1]["range"]["end"], {"line": 1, "character": 24})
        self.assertEqual(syms[2]["range"]["start"], {"line": 2, "character": 0})
        self.assertEqual(syms[2]["range"]["end"], {"line": 2, "character": 33})


class LspProtocolAndLifecycleTests(unittest.TestCase):
    def test_stale_async_check_never_overwrites_newer_version(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc_path = Path(tmp) / "main.cappu"
            doc_path.write_bytes(b"fn main() -> u32 { return true; }\n")
            uri = cappu_lsp.path_to_uri(doc_path)

            sent: list[dict] = []
            send_lock = threading.Lock()
            v1_started = threading.Event()
            release_v1 = threading.Event()
            call_count = 0

            def fake_runner(_cmd: list[str], _target: Path) -> cappu_lsp.CheckResult:
                nonlocal call_count
                call_count += 1
                if call_count == 1:
                    v1_started.set()
                    release_v1.wait(timeout=5.0)
                    return cappu_lsp.CheckResult(
                        ok=True,
                        report={
                            "schema_version": 1,
                            "status": "error",
                            "category": "invalid_program",
                            "exit_code": 1,
                            "diagnostics": [{
                                "severity": "error",
                                "category": "invalid_program",
                                "code": "E2001",
                                "message": "stale v1 error",
                                "file": str(doc_path),
                                "span": {"byte_start": 26, "byte_end": None, "line": 1, "column": 27},
                            }],
                        },
                    )
                return cappu_lsp.CheckResult(
                    ok=True,
                    report={
                        "schema_version": 1,
                        "status": "ok",
                        "category": "ok",
                        "exit_code": 0,
                        "diagnostics": [],
                    },
                )

            def collect(msg: dict) -> None:
                with send_lock:
                    sent.append(msg)

            server = cappu_lsp.CappuLspServer(
                ["fake-cappu"], collect, check_runner=fake_runner, async_checks=True
            )
            server.handle_message({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
            # Open v1 (slow check starts and blocks).
            server.handle_message({
                "jsonrpc": "2.0",
                "method": "textDocument/didOpen",
                "params": {"textDocument": {"uri": uri, "version": 1, "text": "fn main() -> u32 { return true; }\n"}},
            })
            self.assertTrue(v1_started.wait(timeout=5.0))
            # Edit + save v2 (fast check completes clean).
            server.handle_message({
                "jsonrpc": "2.0",
                "method": "textDocument/didChange",
                "params": {
                    "textDocument": {"uri": uri, "version": 2},
                    "contentChanges": [{"text": "fn main() -> u32 { return 1u32; }\n"}],
                },
            })
            doc_path.write_bytes(b"fn main() -> u32 { return 1u32; }\n")
            server.handle_message({
                "jsonrpc": "2.0",
                "method": "textDocument/didSave",
                "params": {
                    "textDocument": {"uri": uri},
                    "text": "fn main() -> u32 { return 1u32; }\n",
                },
            })
            # Now let slow v1 finish; it MUST be dropped.
            release_v1.set()
            server.wait_idle(timeout=5.0)

            pub = [m for m in sent if m.get("method") == "textDocument/publishDiagnostics"]
            self.assertEqual(len(pub), 1)
            self.assertEqual(pub[0]["params"]["version"], 2)
            self.assertEqual(pub[0]["params"]["diagnostics"], [])

    def test_compiler_failure_reports_error_and_does_not_fake_clean(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc_path = Path(tmp) / "main.cappu"
            doc_path.write_bytes(b"fn main() {}\n")
            uri = cappu_lsp.path_to_uri(doc_path)

            sent: list[dict] = []
            server = cappu_lsp.CappuLspServer(
                ["definitely-nonexistent-cappu-binary-xyz"],
                sent.append,
                async_checks=False,
            )
            server.handle_message({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
            server.handle_message({
                "jsonrpc": "2.0",
                "method": "textDocument/didOpen",
                "params": {"textDocument": {"uri": uri, "version": 1, "text": "fn main() {}\n"}},
            })
            pub = [m for m in sent if m.get("method") == "textDocument/publishDiagnostics"]
            self.assertEqual(pub, [], "failed compiler invocation must not publish clean diagnostics")
            shown = [m for m in sent if m.get("method") == "window/showMessage"]
            self.assertTrue(shown)
            self.assertEqual(shown[0]["params"]["type"], cappu_lsp.MSG_ERROR)

    def test_nonzero_exit_with_ok_json_is_rejected_and_subprocess_uses_devnull_stdin(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_compiler = Path(tmp) / "fake_cappu.py"
            fake_compiler.write_text(
                "import json, sys\n"
                "print(json.dumps({'schema_version':1,'command':'check','mode':'file','input':'a','status':'ok','category':'ok','exit_code':0,'summary':{'functions':1,'modules':1},'diagnostics':[]}))\n"
                "sys.exit(23)\n",
                encoding="utf-8",
            )
            target = Path(tmp) / "a.cappu"
            target.write_text("fn main() {}\n", encoding="utf-8")
            result = cappu_lsp.run_compiler_check([sys.executable, str(fake_compiler)], target)
            self.assertFalse(result.ok)
            self.assertIn("23", result.error or "")

            # Verify subprocess.run receives stdin=subprocess.DEVNULL.
            from unittest.mock import patch
            seen_kwargs = {}

            def fake_run(*_args, **kwargs):
                seen_kwargs.update(kwargs)
                return subprocess.CompletedProcess([], 0, stdout=b"", stderr=b"")

            with patch("tools.lsp.cappu_lsp.subprocess.run", side_effect=fake_run):
                cappu_lsp.run_compiler_check(["cappu"], target)
            self.assertEqual(seen_kwargs.get("stdin"), subprocess.DEVNULL)

    def test_dirty_other_file_and_pre_initialize_requests_are_protected(self):
        with tempfile.TemporaryDirectory() as tmp:
            a_path = Path(tmp) / "a.cappu"
            b_path = Path(tmp) / "b.cappu"
            a_path.write_bytes(b"fn main() {}\n")
            b_disk = "pub fn value() -> u32 { return false; }\n"
            b_path.write_bytes(b_disk.encode("utf-8"))
            a_uri = cappu_lsp.path_to_uri(a_path)
            b_uri = cappu_lsp.path_to_uri(b_path)

            sent: list[dict] = []

            def fake_runner(_cmd: list[str], _target: Path) -> cappu_lsp.CheckResult:
                return cappu_lsp.CheckResult(
                    ok=True,
                    report={
                        "schema_version": 1,
                        "status": "error",
                        "category": "invalid_program",
                        "exit_code": 1,
                        "diagnostics": [{
                            "severity": "error",
                            "category": "invalid_program",
                            "code": "E2001",
                            "message": "expected u32, found bool",
                            "file": str(b_path),
                            "span": {"byte_start": b_disk.index("false"), "byte_end": None, "line": 1, "column": 32},
                        }],
                    },
                )

            server = cappu_lsp.CappuLspServer(
                ["fake-cappu"], sent.append, check_runner=fake_runner, async_checks=False
            )
            # Request before initialize must return -32002 ServerNotInitialized.
            server.handle_message({
                "jsonrpc": "2.0",
                "id": 99,
                "method": "textDocument/documentSymbol",
                "params": {"textDocument": {"uri": a_uri}},
            })
            self.assertEqual(sent[-1]["error"]["code"], -32002)

            server.handle_message({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
            # Open B and make an unsaved edit (dirty=True).
            server.handle_message({
                "jsonrpc": "2.0",
                "method": "textDocument/didOpen",
                "params": {"textDocument": {"uri": b_uri, "version": 1, "text": b_disk}},
            })
            server.handle_message({
                "jsonrpc": "2.0",
                "method": "textDocument/didChange",
                "params": {
                    "textDocument": {"uri": b_uri, "version": 2},
                    "contentChanges": [{"text": "// unsaved header\n" + b_disk}],
                },
            })
            sent.clear()
            # Opening A triggers a check that reports an error in B; because B has unsaved edits,
            # B's diagnostics must NOT be overwritten with disk offsets onto the dirty buffer.
            server.handle_message({
                "jsonrpc": "2.0",
                "method": "textDocument/didOpen",
                "params": {"textDocument": {"uri": a_uri, "version": 1, "text": "fn main() {}\n"}},
            })
            pub_b = [
                m for m in sent
                if m.get("method") == "textDocument/publishDiagnostics" and m["params"]["uri"] == b_uri
            ]
            self.assertEqual(pub_b, [], "dirty open document must not receive mismatched disk diagnostics")

    def test_didopen_disk_mismatch_and_malformed_diagnostic_entries(self):
        with tempfile.TemporaryDirectory() as tmp:
            # 1. didOpen mismatch in BOTH directions: disk error vs clean buffer, disk clean vs error buffer.
            f1 = Path(tmp) / "m1.cappu"
            f1.write_bytes(b"fn main() -> u32 { return true; }\n")
            u1 = cappu_lsp.path_to_uri(f1)

            f2 = Path(tmp) / "m2.cappu"
            f2.write_bytes(b"fn main() -> u32 { return 7u32; }\n")
            u2 = cappu_lsp.path_to_uri(f2)

            called = []
            sent: list[dict] = []

            def spy_runner(_cmd: list[str], target: Path) -> cappu_lsp.CheckResult:
                called.append(target)
                return cappu_lsp.CheckResult(
                    ok=True,
                    report={"schema_version": 1, "status": "ok", "category": "ok", "exit_code": 0, "diagnostics": []},
                )

            server = cappu_lsp.CappuLspServer(["fake"], sent.append, check_runner=spy_runner, async_checks=False)
            server.handle_message({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
            # Disk has error, didOpen buffer is valid -> must NOT publish disk error to version 1.
            server.handle_message({
                "jsonrpc": "2.0",
                "method": "textDocument/didOpen",
                "params": {"textDocument": {"uri": u1, "version": 1, "text": "fn main() -> u32 { return 7u32; }\n"}},
            })
            # Disk is valid, didOpen buffer has error -> must NOT publish empty [] to version 1.
            server.handle_message({
                "jsonrpc": "2.0",
                "method": "textDocument/didOpen",
                "params": {"textDocument": {"uri": u2, "version": 1, "text": "fn main() -> u32 { return true; }\n"}},
            })
            pub = [m for m in sent if m.get("method") == "textDocument/publishDiagnostics"]
            self.assertEqual(pub, [])
            self.assertEqual(called, [])

            # 2. Real subprocess returning null diagnostic entry or malformed span must be rejected without crashing.
            for tag, payload in [
                (
                    "null_entry",
                    {"schema_version": 1, "status": "error", "category": "invalid_program", "exit_code": 1, "diagnostics": [None]},
                ),
                (
                    "bad_span",
                    {
                        "schema_version": 1,
                        "status": "error",
                        "category": "invalid_program",
                        "exit_code": 1,
                        "diagnostics": [{
                            "code": "E2001",
                            "message": "bad",
                            "file": str(f1),
                            "span": {"byte_start": True, "byte_end": None},
                        }],
                    },
                ),
            ]:
                with self.subTest(tag=tag):
                    script = Path(tmp) / f"bad_{tag}.py"
                    script.write_text(f"import json, sys\nprint(json.dumps({payload!r}))\nsys.exit(1)\n", encoding="utf-8")
                    res = cappu_lsp.run_compiler_check([sys.executable, str(script)], f1)
                    self.assertFalse(res.ok)
                    sent_err: list[dict] = []
                    srv = cappu_lsp.CappuLspServer([sys.executable, str(script)], sent_err.append, async_checks=False)
                    srv.handle_message({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
                    srv.handle_message({
                        "jsonrpc": "2.0",
                        "method": "textDocument/didOpen",
                        "params": {"textDocument": {"uri": u1, "version": 1, "text": f1.read_bytes().decode("utf-8")}},
                    })
                    self.assertEqual(
                        [m for m in sent_err if m.get("method") == "textDocument/publishDiagnostics"],
                        [],
                    )
                    self.assertTrue(any(m.get("method") == "window/showMessage" for m in sent_err))

    def test_stdio_subprocess_with_real_stage0_binary_if_available(self):
        exe = "cappu.exe" if os.name == "nt" else "cappu"
        binary = None
        for candidate in (
            ROOT / "build" / "stage0" / "release" / exe,
            ROOT / "build" / "stage0" / "debug" / exe,
        ):
            if candidate.is_file():
                binary = candidate
                break
        if binary is None:
            self.skipTest("Stage 0 binary not built in build/stage0; skipping live binary probe")

        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp) / "proj with spaces"
            (proj / "src").mkdir(parents=True)
            (proj / "cappu.toml").write_text(
                '[modules]\nmain = "src/main.cappu"\nhelper = "src/helper.cappu"\n',
                encoding="utf-8",
            )
            main_path = proj / "src" / "main.cappu"
            helper_path = proj / "src" / "helper.cappu"
            main_src = "import root::helper;\nfn main() -> u32 { return helper::value(); }\n"
            bad_helper = "// 中文 🚀\r\npub fn value() -> u32 {\r\n    return false;\r\n}\r\n"
            good_helper = "// 中文 🚀\r\npub fn value() -> u32 {\r\n    return 7u32;\r\n}\r\n"
            main_path.write_bytes(main_src.encode("utf-8"))
            helper_path.write_bytes(bad_helper.encode("utf-8"))
            main_uri = cappu_lsp.path_to_uri(main_path)
            helper_uri = cappu_lsp.path_to_uri(helper_path)

            proc = subprocess.Popen(
                [sys.executable, str(ROOT / "tools" / "lsp" / "cappu_lsp.py"), "--cappu", str(binary), "--sync"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            try:
                _send_framed(proc, {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {"capabilities": {"general": {"positionEncodings": ["utf-16"]}}},
                })
                init_resp = _recv_framed(proc)
                self.assertEqual(init_resp["id"], 1)
                self.assertEqual(init_resp["result"]["capabilities"]["positionEncoding"], "utf-16")
                self.assertTrue(init_resp["result"]["capabilities"]["documentSymbolProvider"])

                # Opening main.cappu checks cappu.toml and publishes the real error on helper.cappu!
                _send_framed(proc, {
                    "jsonrpc": "2.0",
                    "method": "textDocument/didOpen",
                    "params": {"textDocument": {"uri": main_uri, "version": 1, "text": main_src}},
                })
                m1 = _recv_framed(proc)
                m2 = _recv_framed(proc)
                by_uri = {m["params"]["uri"]: m["params"]["diagnostics"] for m in (m1, m2)}
                self.assertEqual(by_uri[main_uri], [])
                self.assertEqual(len(by_uri[helper_uri]), 1)
                self.assertEqual(by_uri[helper_uri][0]["code"], "E2001")
                self.assertEqual(by_uri[helper_uri][0]["range"]["start"], {"line": 2, "character": 11})

                # Fix helper.cappu and save main.cappu -> old helper.cappu diagnostic is cleared!
                helper_path.write_bytes(good_helper.encode("utf-8"))
                _send_framed(proc, {
                    "jsonrpc": "2.0",
                    "method": "textDocument/didSave",
                    "params": {"textDocument": {"uri": main_uri}, "text": main_src},
                })
                c1 = _recv_framed(proc)
                c2 = _recv_framed(proc)
                cleared = {m["params"]["uri"]: m["params"]["diagnostics"] for m in (c1, c2)}
                self.assertEqual(cleared[helper_uri], [])
                self.assertEqual(cleared[main_uri], [])

                # Document symbols work over stdio.
                _send_framed(proc, {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "textDocument/documentSymbol",
                    "params": {"textDocument": {"uri": main_uri}},
                })
                sym_resp = _recv_framed(proc)
                self.assertEqual(sym_resp["id"], 2)
                self.assertEqual([s["name"] for s in sym_resp["result"]], ["main"])

                # Graceful shutdown + exit -> exit code 0.
                _send_framed(proc, {"jsonrpc": "2.0", "id": 3, "method": "shutdown", "params": None})
                shut_resp = _recv_framed(proc)
                self.assertEqual(shut_resp["id"], 3)
                self.assertIsNone(shut_resp["result"])
                _send_framed(proc, {"jsonrpc": "2.0", "method": "exit", "params": None})
                proc.wait(timeout=5.0)
                self.assertEqual(proc.returncode, 0)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=5.0)
                for stream in (proc.stdin, proc.stdout, proc.stderr):
                    if stream is not None:
                        stream.close()

    def test_stale_didsave_text_never_clobbers_newer_buffer_both_directions(self):
        """A stale didSave.text after a newer didChange must keep doc.text/dirty and skip publishing."""
        for label, disk_v1, edit_v2, status_str, exit_code, diag_list in [
            (
                "disk-invalid-buffer-valid",
                "fn main() -> u32 {\n    return true;\n}\n",
                "fn main() -> u32 {\n    return 7u32;\n}\n",
                "error",
                1,
                [{
                    "severity": "error",
                    "category": "invalid_program",
                    "code": "E2001",
                    "message": "type mismatch",
                    "span": {"byte_start": 23, "byte_end": 35, "line": 2, "column": 5},
                }],
            ),
            (
                "disk-valid-buffer-invalid",
                "fn main() -> u32 {\n    return 7u32;\n}\n",
                "fn main() -> u32 {\n    return true;\n}\n",
                "ok",
                0,
                [],
            ),
        ]:
            with self.subTest(direction=label), tempfile.TemporaryDirectory() as tmp:
                main_path = Path(tmp) / "main.cappu"
                main_path.write_bytes(disk_v1.encode("utf-8"))
                uri = cappu_lsp.path_to_uri(main_path)
                sent: list[dict] = []
                diags = [{**d, "file": str(main_path)} for d in diag_list]
                result_obj = cappu_lsp.CheckResult(
                    ok=True,
                    report={
                        "schema_version": 1,
                        "status": status_str,
                        "category": "invalid_program" if exit_code == 1 else "ok",
                        "exit_code": exit_code,
                        "diagnostics": diags,
                    },
                )
                srv = cappu_lsp.CappuLspServer(
                    ["fake-cappu"],
                    sent.append,
                    check_runner=lambda _cmd, _target: result_obj,
                    async_checks=False,
                )
                srv.handle_message({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
                srv.handle_message({
                    "jsonrpc": "2.0",
                    "method": "textDocument/didOpen",
                    "params": {"textDocument": {"uri": uri, "version": 1, "text": disk_v1}},
                })
                sent.clear()

                # Receive newer didChange (version 2) -> buffer is now edit_v2, dirty=True.
                srv.handle_message({
                    "jsonrpc": "2.0",
                    "method": "textDocument/didChange",
                    "params": {
                        "textDocument": {"uri": uri, "version": 2},
                        "contentChanges": [{"text": edit_v2}],
                    },
                })
                # Now receive stale didSave carrying old version 1 text (which matches disk!).
                srv.handle_message({
                    "jsonrpc": "2.0",
                    "method": "textDocument/didSave",
                    "params": {"textDocument": {"uri": uri}, "text": disk_v1},
                })
                doc = srv.documents[uri]
                self.assertEqual(doc.text, edit_v2)
                self.assertEqual(doc.version, 2)
                self.assertTrue(doc.dirty)
                self.assertEqual(
                    [m for m in sent if m.get("method") == "textDocument/publishDiagnostics"],
                    [],
                )

                # Also verify didSave without text while disk still holds v1 keeps buffer & dirty.
                srv.handle_message({
                    "jsonrpc": "2.0",
                    "method": "textDocument/didSave",
                    "params": {"textDocument": {"uri": uri}},
                })
                self.assertEqual(srv.documents[uri].text, edit_v2)
                self.assertTrue(srv.documents[uri].dirty)
                self.assertEqual(
                    [m for m in sent if m.get("method") == "textDocument/publishDiagnostics"],
                    [],
                )


class NavigationAndCompletionTests(unittest.TestCase):
    def test_position_roundtrip_utf16_utf8_utf32(self) -> None:
        text = "// 注释😀\nfn foo() -> i32 { return 1; }\n"
        raw = text.encode("utf-8")
        target = raw.index(b"foo")
        for enc in ("utf-16", "utf-8", "utf-32"):
            pos = cappu_lsp.utf8_bytes_offset_to_position(raw, target, enc)
            back = cappu_lsp.lsp_position_to_utf8_byte_offset(raw, pos, enc)
            self.assertEqual(back, target, f"roundtrip failed for {enc}")
        # Also test non-ASCII line with surrogate pair (😀 is 4 UTF-8 bytes, 2 UTF-16 units, 1 UTF-32 unit)
        emoji_end = raw.index(b"\n")
        for enc in ("utf-16", "utf-8", "utf-32"):
            pos = cappu_lsp.utf8_bytes_offset_to_position(raw, emoji_end, enc)
            back = cappu_lsp.lsp_position_to_utf8_byte_offset(raw, pos, enc)
            self.assertEqual(back, emoji_end, f"emoji roundtrip failed for {enc}")

    def test_resolve_project_modules_d070_and_real_compiler_manifest(self) -> None:
        # Real repo compiler/cappu.toml (default src discovery + stdlib dependency with source = ".")
        compiler_manifest = Path(__file__).resolve().parents[2] / "compiler" / "cappu.toml"
        mods = cappu_lsp.resolve_project_modules(compiler_manifest)
        self.assertIn(("root", "main"), mods)
        self.assertIn(("root", "lexer"), mods)
        self.assertIn(("std", "bytes"), mods)
        self.assertEqual(mods[("std", "bytes")].name, "bytes.cappu")

    def test_definition_hover_and_completion_cross_module_d070_d053(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dep_dir = root / "dep"
            dep_dir.mkdir()
            (dep_dir / "cappu.toml").write_text(
                '[package]\nname = "dep"\nsource = "."\n',
                encoding="utf-8",
            )
            (dep_dir / "util.cappu").write_text(
                "// Helper type for D065.\n"
                "pub type Pair = { a: i32, b: i32 };\n"
                "// Adds two integers.\n"
                "pub fn add_pair(p: Pair) -> i32 { return p.a + p.b; }\n"
                "fn internal_helper() -> i32 { return 0; }\n",
                encoding="utf-8",
            )
            # Nested package inside dep_dir must be ignored by D070 discovery.
            nested = dep_dir / "nested"
            nested.mkdir()
            (nested / "cappu.toml").write_text('[package]\nname = "n"\n', encoding="utf-8")
            (nested / "ignored.cappu").write_text("pub fn nope() -> i32 { return 0; }\n", encoding="utf-8")

            app_dir = root / "app"
            src_dir = app_dir / "src"
            src_dir.mkdir(parents=True)
            (app_dir / "cappu.toml").write_text(
                '[package]\nname = "app"\n\n[dependencies]\ndep = "../dep/cappu.toml"\n',
                encoding="utf-8",
            )
            main_text = (
                "import dep::util;\n"
                "import dep::util::{Pair as P};\n"
                "\n"
                "// Local entry.\n"
                "fn run(x: P) -> i32 {\n"
                "    return util::add_pair(x);\n"
                "}\n"
            )
            main_path = src_dir / "main.cappu"
            main_path.write_text(main_text, encoding="utf-8")
            main_uri = cappu_lsp.path_to_uri(main_path)
            util_uri = cappu_lsp.path_to_uri(dep_dir / "util.cappu")

            sent: list[dict] = []
            srv = cappu_lsp.CappuLspServer(["fake-cappu"], sent.append, async_checks=False)
            srv.handle_message({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
            caps = sent[-1]["result"]["capabilities"]
            self.assertTrue(caps.get("definitionProvider"))
            self.assertTrue(caps.get("hoverProvider"))
            self.assertEqual(caps.get("completionProvider", {}).get("triggerCharacters"), [":"])

            # Open main.cappu (dirty=True won't invoke fake-cappu, or open with matching text after stubbing check_runner)
            srv._check_runner = lambda _c, _t: cappu_lsp.CheckResult(
                ok=True, report={"schema_version": 1, "status": "ok", "category": "ok", "exit_code": 0, "diagnostics": []}
            )
            srv.handle_message({
                "jsonrpc": "2.0",
                "method": "textDocument/didOpen",
                "params": {"textDocument": {"uri": main_uri, "version": 1, "text": main_text}},
            })

            def _req(req_id: int, method: str, line: int, char: int):
                sent.clear()
                srv.handle_message({
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "method": method,
                    "params": {"textDocument": {"uri": main_uri}, "position": {"line": line, "character": char}},
                })
                return sent[-1]["result"]

            # 1. Cross-module `util::add_pair` definition & hover (line 5, char on `add_pair`)
            add_col = main_text.splitlines()[5].index("add_pair") + 2
            loc = _req(2, "textDocument/definition", 5, add_col)
            self.assertIsNotNone(loc)
            self.assertEqual(loc["uri"], util_uri)
            self.assertEqual(loc["range"]["start"]["line"], 3)

            hov = _req(3, "textDocument/hover", 5, add_col)
            self.assertIsNotNone(hov)
            self.assertIn("pub fn add_pair(p: Pair) -> i32", hov["contents"]["value"])
            self.assertIn("Adds two integers.", hov["contents"]["value"])
            self.assertIn("dep::util", hov["contents"]["value"])

            # 2. D053 flat item import alias `P` -> `Pair` in `dep::util` (line 4, char on `P`)
            p_col = main_text.splitlines()[4].index("P)")
            loc_p = _req(4, "textDocument/definition", 4, p_col)
            self.assertIsNotNone(loc_p)
            self.assertEqual(loc_p["uri"], util_uri)
            self.assertEqual(loc_p["range"]["start"]["line"], 1)

            hov_p = _req(5, "textDocument/hover", 4, p_col)
            self.assertIsNotNone(hov_p)
            self.assertIn("pub type Pair = { a: i32, b: i32 };", hov_p["contents"]["value"])
            self.assertIn("Helper type for D065.", hov_p["contents"]["value"])

            # 3. Module import path jump (line 0, char on `util`)
            imp_col = main_text.splitlines()[0].index("util") + 1
            loc_mod = _req(6, "textDocument/definition", 0, imp_col)
            self.assertIsNotNone(loc_mod)
            self.assertEqual(loc_mod["uri"], util_uri)
            self.assertEqual(loc_mod["range"]["start"], {"line": 0, "character": 0})

            # 4. Member completion after `util::` (only `pub` declarations shown)
            colon_end = main_text.splitlines()[5].index("util::") + len("util::")
            comp_mem = _req(7, "textDocument/completion", 5, colon_end)
            labels = [c["label"] for c in comp_mem]
            self.assertIn("add_pair", labels)
            self.assertIn("Pair", labels)
            self.assertNotIn("internal_helper", labels)

            # 5. General completion includes local `run`, imported `P`, module `util`, keywords & builtin types
            comp_gen = _req(8, "textDocument/completion", 4, 0)
            gen_labels = {c["label"] for c in comp_gen}
            self.assertTrue({"run", "P", "util", "Vec", "fn", "type"}.issubset(gen_labels))

    def test_private_only_module_member_completion_is_empty(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "src"
            src.mkdir()
            (root / "cappu.toml").write_text('[package]\nname = "app"\n', encoding="utf-8")
            (src / "util.cappu").write_text(
                "fn hidden() -> i32 { return 1; }\n"
                "type Secret = { x: i32 };\n",
                encoding="utf-8",
            )
            main_text = (
                "import root::util;\n"
                "fn main() -> i32 {\n"
                "    return util::\n"
                "}\n"
            )
            main_path = src / "main.cappu"
            main_path.write_text(main_text, encoding="utf-8")
            main_uri = cappu_lsp.path_to_uri(main_path)

            sent: list[dict] = []
            srv = cappu_lsp.CappuLspServer(
                ["fake-cappu"],
                sent.append,
                check_runner=lambda _c, _t: cappu_lsp.CheckResult(
                    ok=True, report={"schema_version": 1, "status": "ok", "category": "ok", "exit_code": 0, "diagnostics": []}
                ),
                async_checks=False,
            )
            srv.handle_message({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
            srv.handle_message({
                "jsonrpc": "2.0",
                "method": "textDocument/didOpen",
                "params": {"textDocument": {"uri": main_uri, "version": 1, "text": main_text}},
            })
            sent.clear()
            colon_end = main_text.splitlines()[2].index("util::") + len("util::")
            srv.handle_message({
                "jsonrpc": "2.0",
                "id": 2,
                "method": "textDocument/completion",
                "params": {"textDocument": {"uri": main_uri}, "position": {"line": 2, "character": colon_end}},
            })
            self.assertEqual(sent[-1]["result"], [])

    def test_d070_discovery_ignores_symlinks_and_junctions(self) -> None:
        def _make_dir_link(link_path: Path, target_path: Path) -> bool:
            try:
                os.symlink(target_path, link_path, target_is_directory=True)
                return True
            except OSError:
                if os.name == "nt":
                    res = subprocess.run(
                        ["cmd", "/c", "mklink", "/J", str(link_path), str(target_path)],
                        capture_output=True,
                        text=True,
                    )
                    return res.returncode == 0
                return False

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            outside = root / "outside"
            outside.mkdir()
            (outside / "secret.cappu").write_text("pub fn secret() -> i32 { return 7; }\n", encoding="utf-8")

            # Case 1: Linked subdirectory inside `src/` (and linked file if OS permits).
            pkg1 = root / "pkg1"
            src1 = pkg1 / "src"
            src1.mkdir(parents=True)
            manifest1 = pkg1 / "cappu.toml"
            manifest1.write_text('[package]\nname = "pkg1"\n', encoding="utf-8")
            (src1 / "real.cappu").write_text("pub fn ok() -> i32 { return 1; }\n", encoding="utf-8")
            created_dir_link = _make_dir_link(src1 / "linked", outside)
            self.assertTrue(created_dir_link, "failed to create directory symlink or Windows junction for test")

            created_file_link = False
            try:
                os.symlink(outside / "secret.cappu", src1 / "linked_file.cappu")
                created_file_link = True
            except OSError:
                pass

            mods1 = cappu_lsp.resolve_project_modules(manifest1)
            self.assertIn(("root", "real"), mods1)
            self.assertNotIn(("root", "linked::secret"), mods1)
            if created_file_link:
                self.assertNotIn(("root", "linked_file"), mods1)

            # Case 2: Source root itself is a symlink/junction -> returns empty dict without crashing.
            pkg2 = root / "pkg2"
            pkg2.mkdir()
            manifest2 = pkg2 / "cappu.toml"
            manifest2.write_text('[package]\nname = "pkg2"\nsource = "linked_src"\n', encoding="utf-8")
            self.assertTrue(_make_dir_link(pkg2 / "linked_src", outside))
            self.assertEqual(cappu_lsp.resolve_project_modules(manifest2), {})

            # Case 3: Escaping `source = "../outside"` is rejected safely.
            pkg3 = root / "pkg3"
            pkg3.mkdir()
            manifest3 = pkg3 / "cappu.toml"
            manifest3.write_text('[package]\nname = "pkg3"\nsource = "../outside"\n', encoding="utf-8")
            self.assertEqual(cappu_lsp.resolve_project_modules(manifest3), {})

    def test_references_workspace_symbol_and_signature_help(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dep_dir = root / "dep"
            dep_dir.mkdir()
            (dep_dir / "cappu.toml").write_text('[package]\nname = "dep"\nsource = "."\n', encoding="utf-8")
            util_text = (
                "// Sum two numbers with scale.\n"
                "pub fn calc(a: i32, b: i32, scale: i32) -> i32 { return (a + b) * scale; }\n"
                "fn secret_fn(x: i32) -> i32 { return x; }\n"
                "fn use_secret() -> i32 { return secret_fn(1); }\n"
            )
            util_path = dep_dir / "util.cappu"
            util_path.write_text(util_text, encoding="utf-8")
            util_uri = cappu_lsp.path_to_uri(util_path)

            app_dir = root / "app"
            src_dir = app_dir / "src"
            src_dir.mkdir(parents=True)
            (app_dir / "cappu.toml").write_text(
                '[package]\nname = "app"\n\n[dependencies]\ndep = "../dep/cappu.toml"\n',
                encoding="utf-8",
            )
            main_text = (
                "import dep::util;\n"
                "import dep::util::{calc as compute};\n"
                "fn secret_fn(x: i32) -> i32 { return x + 1; }\n"
                "fn main() -> i32 {\n"
                "    let x = util::calc(1, compute(2, 3, 4), 5);\n"
                "    return secret_fn(x);\n"
                "}\n"
            )
            main_path = src_dir / "main.cappu"
            main_path.write_text(main_text, encoding="utf-8")
            main_uri = cappu_lsp.path_to_uri(main_path)

            sent: list[dict] = []
            srv = cappu_lsp.CappuLspServer(
                ["fake-cappu"],
                sent.append,
                check_runner=lambda _c, _t: cappu_lsp.CheckResult(
                    ok=True, report={"schema_version": 1, "status": "ok", "category": "ok", "exit_code": 0, "diagnostics": []}
                ),
                async_checks=False,
            )
            srv.handle_message({
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"rootUri": cappu_lsp.path_to_uri(root)},
            })
            caps = sent[-1]["result"]["capabilities"]
            self.assertTrue(caps.get("referencesProvider"))
            self.assertTrue(caps.get("workspaceSymbolProvider"))
            self.assertEqual(caps.get("signatureHelpProvider", {}).get("triggerCharacters"), ["(", ","])

            srv.handle_message({
                "jsonrpc": "2.0",
                "method": "textDocument/didOpen",
                "params": {"textDocument": {"uri": main_uri, "version": 1, "text": main_text}},
            })

            def _req(req_id: int, method: str, req_params: dict):
                sent.clear()
                srv.handle_message({"jsonrpc": "2.0", "id": req_id, "method": method, "params": req_params})
                return sent[-1]["result"]

            # 1. Cross-module references for `pub fn calc` (includeDeclaration=True vs False)
            calc_col = main_text.splitlines()[4].index("calc") + 1
            refs_inc = _req(2, "textDocument/references", {
                "textDocument": {"uri": main_uri},
                "position": {"line": 4, "character": calc_col},
                "context": {"includeDeclaration": True},
            })
            ref_uris = {r["uri"] for r in refs_inc}
            self.assertEqual(ref_uris, {util_uri, main_uri})
            # util.cappu decl + main.cappu import `calc`, alias `compute`, call `util::calc`, call `compute`
            self.assertGreaterEqual(len(refs_inc), 4)

            refs_exc = _req(3, "textDocument/references", {
                "textDocument": {"uri": main_uri},
                "position": {"line": 4, "character": calc_col},
                "context": {"includeDeclaration": False},
            })
            self.assertEqual(len(refs_exc), len(refs_inc) - 1)
            self.assertFalse(any(r["uri"] == util_uri and r["range"]["start"]["line"] == 1 for r in refs_exc))

            # 2. Private `secret_fn` references stay strictly within defining file
            sec_col = util_text.splitlines()[2].index("secret_fn") + 1
            sec_refs = _req(4, "textDocument/references", {
                "textDocument": {"uri": util_uri},
                "position": {"line": 2, "character": sec_col},
                "context": {"includeDeclaration": True},
            })
            self.assertTrue(all(r["uri"] == util_uri for r in sec_refs))
            self.assertEqual(len(sec_refs), 2)

            # 3. workspace/symbol finds symbols across workspace packages
            ws_syms = _req(5, "workspace/symbol", {"query": "calc"})
            self.assertTrue(any(s["name"] == "calc" and s["location"]["uri"] == util_uri for s in ws_syms))

            # 4. textDocument/signatureHelp: outer `util::calc` 3rd arg (index 2) and nested `compute` 2nd arg (index 1)
            line4 = main_text.splitlines()[4]
            inner_arg2_col = line4.index("3, 4") + 1
            sig_inner = _req(6, "textDocument/signatureHelp", {
                "textDocument": {"uri": main_uri},
                "position": {"line": 4, "character": inner_arg2_col},
            })
            self.assertIsNotNone(sig_inner)
            self.assertEqual(sig_inner["activeParameter"], 1)
            self.assertIn("pub fn calc(a: i32, b: i32, scale: i32) -> i32", sig_inner["signatures"][0]["label"])
            self.assertEqual(len(sig_inner["signatures"][0]["parameters"]), 3)

            outer_arg3_col = line4.index(", 5)") + 2
            sig_outer = _req(7, "textDocument/signatureHelp", {
                "textDocument": {"uri": main_uri},
                "position": {"line": 4, "character": outer_arg3_col},
            })
            self.assertIsNotNone(sig_outer)
            self.assertEqual(sig_outer["activeParameter"], 2)

    def test_references_excludes_field_decl_literal_and_projection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "src"
            src.mkdir()
            (root / "cappu.toml").write_text('[package]\nname = "app"\n', encoding="utf-8")
            lib_text = (
                "pub fn len() -> usize { return 0; }\n"
                "type P = { len: usize };\n"
                "fn main() -> usize {\n"
                "    let p = P { len: 1 };\n"
                "    let q = p.len;\n"
                "    let r = len();\n"
                "    return q + r;\n"
                "}\n"
            )
            lib_path = src / "lib.cappu"
            lib_path.write_text(lib_text, encoding="utf-8")
            lib_uri = cappu_lsp.path_to_uri(lib_path)

            user_text = (
                "import root::lib::{len};\n"
                "type Q = { len: usize };\n"
                "fn use_it() -> usize {\n"
                "    let q = Q { len: 2 };\n"
                "    return q.len + len();\n"
                "}\n"
            )
            user_path = src / "user.cappu"
            user_path.write_text(user_text, encoding="utf-8")
            user_uri = cappu_lsp.path_to_uri(user_path)

            sent: list[dict] = []
            srv = cappu_lsp.CappuLspServer(
                ["fake-cappu"],
                sent.append,
                check_runner=lambda _c, _t: cappu_lsp.CheckResult(
                    ok=True, report={"schema_version": 1, "status": "ok", "category": "ok", "exit_code": 0, "diagnostics": []}
                ),
                async_checks=False,
            )
            srv.handle_message({
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"rootUri": cappu_lsp.path_to_uri(root)},
            })
            srv.handle_message({
                "jsonrpc": "2.0",
                "method": "textDocument/didOpen",
                "params": {"textDocument": {"uri": lib_uri, "version": 1, "text": lib_text}},
            })
            sent.clear()
            len_col = lib_text.splitlines()[0].index("len") + 1
            srv.handle_message({
                "jsonrpc": "2.0",
                "id": 2,
                "method": "textDocument/references",
                "params": {
                    "textDocument": {"uri": lib_uri},
                    "position": {"line": 0, "character": len_col},
                    "context": {"includeDeclaration": True},
                },
            })
            refs = sent[-1]["result"]
            # Expect only: lib.cappu decl (line 0) + call `len()` (line 5),
            # and user.cappu import `{len}` (line 0) + call `len()` (line 4).
            lib_lines = [r["range"]["start"]["line"] for r in refs if r["uri"] == lib_uri]
            user_lines = [r["range"]["start"]["line"] for r in refs if r["uri"] == user_uri]
            self.assertEqual(lib_lines, [0, 5])
            self.assertEqual(user_lines, [0, 4])

    def test_signature_help_handles_struct_literal_and_less_than_comparison(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            text = (
                "type P = { x: i32, y: i32 };\n"
                "fn take(p: P, flag: bool, n: i32) -> i32 { return n; }\n"
                "fn main() -> i32 {\n"
                "    let r1 = take(P { x: 1, y: 2 }, a < b, 3);\n"
                "    return r1;\n"
                "}\n"
            )
            fpath = root / "main.cappu"
            fpath.write_text(text, encoding="utf-8")
            furi = cappu_lsp.path_to_uri(fpath)

            sent: list[dict] = []
            srv = cappu_lsp.CappuLspServer(
                ["fake-cappu"],
                sent.append,
                check_runner=lambda _c, _t: cappu_lsp.CheckResult(
                    ok=True, report={"schema_version": 1, "status": "ok", "category": "ok", "exit_code": 0, "diagnostics": []}
                ),
                async_checks=False,
            )
            srv.handle_message({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
            srv.handle_message({
                "jsonrpc": "2.0",
                "method": "textDocument/didOpen",
                "params": {"textDocument": {"uri": furi, "version": 1, "text": text}},
            })

            line3 = text.splitlines()[3]
            # Cursor after `P { x: 1, y: 2 }, ` -> activeParameter == 1
            col_arg1 = line3.index("a < b")
            sent.clear()
            srv.handle_message({
                "jsonrpc": "2.0",
                "id": 2,
                "method": "textDocument/signatureHelp",
                "params": {"textDocument": {"uri": furi}, "position": {"line": 3, "character": col_arg1}},
            })
            sig1 = sent[-1]["result"]
            self.assertIsNotNone(sig1)
            self.assertEqual(sig1["activeParameter"], 1)

            # Cursor after `a < b, ` -> activeParameter == 2 (not swallowed as generic `<`)
            col_arg2 = line3.index(", 3)") + 2
            sent.clear()
            srv.handle_message({
                "jsonrpc": "2.0",
                "id": 3,
                "method": "textDocument/signatureHelp",
                "params": {"textDocument": {"uri": furi}, "position": {"line": 3, "character": col_arg2}},
            })
            sig2 = sent[-1]["result"]
            self.assertIsNotNone(sig2)
            self.assertEqual(sig2["activeParameter"], 2)


if __name__ == "__main__":
    unittest.main()
