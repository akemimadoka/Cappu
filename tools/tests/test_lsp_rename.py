from __future__ import annotations

import pathlib
import sys
import tempfile
import unittest

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tools" / "lsp"))

import cappu_lsp  # noqa: E402


def _apply_edits(text: str, edits: list[dict]) -> str:
    """Apply LSP TextEdits (UTF-16 positions) to `text`."""
    raw = text.encode("utf-8")
    spans: list[tuple[int, int, str]] = []
    for e in edits:
        s = cappu_lsp.lsp_position_to_utf8_byte_offset(raw, e["range"]["start"], "utf-16")
        t = cappu_lsp.lsp_position_to_utf8_byte_offset(raw, e["range"]["end"], "utf-16")
        spans.append((s, t, e["newText"]))
    spans.sort(key=lambda item: (item[0], item[1]), reverse=True)
    out = raw
    for s, t, repl in spans:
        out = out[:s] + repl.encode("utf-8") + out[t:]
    return out.decode("utf-8")


class LspRenameTests(unittest.TestCase):
    def _make_server(self, root: pathlib.Path) -> tuple[cappu_lsp.CappuLspServer, list[dict]]:
        sent: list[dict] = []
        srv = cappu_lsp.CappuLspServer(
            ["fake-cappu"],
            sent.append,
            check_runner=lambda _c, _t: cappu_lsp.CheckResult(
                ok=True,
                report={"schema_version": 1, "status": "ok", "category": "ok", "exit_code": 0, "diagnostics": []},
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
        self.assertEqual(caps.get("renameProvider"), {"prepareProvider": True})
        return srv, sent

    def test_cross_module_rename_preserves_local_alias_and_excludes_fields(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            dep_dir = root / "dep"
            dep_dir.mkdir()
            (dep_dir / "cappu.toml").write_text('[package]\nname = "dep"\nsource = "."\n', encoding="utf-8")
            util_text = (
                "pub fn calc(a: i32) -> i32 { return a + 1; }\n"
                "type Holder = { calc: i32 };\n"
                "fn helper() -> i32 {\n"
                "    let h = Holder { calc: 1 };\n"
                "    return h.calc + calc(2);\n"
                "}\n"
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
                "fn main() -> i32 {\n"
                "    return util::calc(1) + compute(2);\n"
                "}\n"
            )
            main_path = src_dir / "main.cappu"
            main_path.write_text(main_text, encoding="utf-8")
            main_uri = cappu_lsp.path_to_uri(main_path)

            other_text = (
                "import dep::util::{calc};\n"
                "fn run() -> i32 { return calc(3); }\n"
            )
            other_path = src_dir / "other.cappu"
            other_path.write_text(other_text, encoding="utf-8")
            other_uri = cappu_lsp.path_to_uri(other_path)

            srv, sent = self._make_server(root)
            srv.handle_message({
                "jsonrpc": "2.0",
                "method": "textDocument/didOpen",
                "params": {"textDocument": {"uri": util_uri, "version": 1, "text": util_text}},
            })

            # prepareRename on field `h.calc` returns None.
            field_col = util_text.splitlines()[4].index("h.calc") + 3
            sent.clear()
            srv.handle_message({
                "jsonrpc": "2.0",
                "id": 2,
                "method": "textDocument/prepareRename",
                "params": {"textDocument": {"uri": util_uri}, "position": {"line": 4, "character": field_col}},
            })
            self.assertIsNone(sent[-1]["result"])

            # prepareRename on `pub fn calc` returns placeholder "calc".
            decl_col = util_text.splitlines()[0].index("calc") + 1
            sent.clear()
            srv.handle_message({
                "jsonrpc": "2.0",
                "id": 3,
                "method": "textDocument/prepareRename",
                "params": {"textDocument": {"uri": util_uri}, "position": {"line": 0, "character": decl_col}},
            })
            prep = sent[-1]["result"]
            self.assertIsNotNone(prep)
            self.assertEqual(prep["placeholder"], "calc")

            # Rename `calc` -> `add_one` across dep::util, app::main, and app::other.
            sent.clear()
            srv.handle_message({
                "jsonrpc": "2.0",
                "id": 4,
                "method": "textDocument/rename",
                "params": {
                    "textDocument": {"uri": util_uri},
                    "position": {"line": 0, "character": decl_col},
                    "newName": "add_one",
                },
            })
            changes = sent[-1]["result"]["changes"]
            self.assertEqual(set(changes.keys()), {util_uri, main_uri, other_uri})

            new_util = _apply_edits(util_text, changes[util_uri])
            self.assertIn("pub fn add_one(a: i32)", new_util)
            self.assertIn("type Holder = { calc: i32 };", new_util)
            self.assertIn("Holder { calc: 1 }", new_util)
            self.assertIn("h.calc + add_one(2)", new_util)

            new_main = _apply_edits(main_text, changes[main_uri])
            self.assertIn("import dep::util::{add_one as compute};", new_main)
            self.assertIn("util::add_one(1) + compute(2)", new_main)

            new_other = _apply_edits(other_text, changes[other_uri])
            self.assertIn("import dep::util::{add_one};", new_other)
            self.assertIn("return add_one(3);", new_other)

    def test_rename_local_import_alias_stays_in_current_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            src = root / "src"
            src.mkdir()
            (root / "cappu.toml").write_text('[package]\nname = "app"\n', encoding="utf-8")
            (src / "util.cappu").write_text("pub fn calc(a: i32) -> i32 { return a; }\n", encoding="utf-8")
            main_text = (
                "import root::util::{calc as compute};\n"
                "fn main() -> i32 { return compute(1); }\n"
            )
            main_path = src / "main.cappu"
            main_path.write_text(main_text, encoding="utf-8")
            main_uri = cappu_lsp.path_to_uri(main_path)

            srv, sent = self._make_server(root)
            srv.handle_message({
                "jsonrpc": "2.0",
                "method": "textDocument/didOpen",
                "params": {"textDocument": {"uri": main_uri, "version": 1, "text": main_text}},
            })

            alias_col = main_text.splitlines()[1].index("compute") + 2
            sent.clear()
            srv.handle_message({
                "jsonrpc": "2.0",
                "id": 2,
                "method": "textDocument/rename",
                "params": {
                    "textDocument": {"uri": main_uri},
                    "position": {"line": 1, "character": alias_col},
                    "newName": "run_calc",
                },
            })
            changes = sent[-1]["result"]["changes"]
            self.assertEqual(list(changes.keys()), [main_uri])
            new_main = _apply_edits(main_text, changes[main_uri])
            self.assertIn("import root::util::{calc as run_calc};", new_main)
            self.assertIn("return run_calc(1);", new_main)

    def test_rename_private_is_file_scoped_and_rejects_invalid_or_colliding_names(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            src = root / "src"
            src.mkdir()
            (root / "cappu.toml").write_text('[package]\nname = "app"\n', encoding="utf-8")
            a_text = (
                "fn helper() -> i32 { return 1; }\n"
                "fn other() -> i32 { return helper(); }\n"
            )
            a_path = src / "a.cappu"
            a_path.write_text(a_text, encoding="utf-8")
            a_uri = cappu_lsp.path_to_uri(a_path)
            b_path = src / "b.cappu"
            b_path.write_text("fn helper() -> i32 { return 2; }\n", encoding="utf-8")

            srv, sent = self._make_server(root)
            srv.handle_message({
                "jsonrpc": "2.0",
                "method": "textDocument/didOpen",
                "params": {"textDocument": {"uri": a_uri, "version": 1, "text": a_text}},
            })
            col = a_text.splitlines()[0].index("helper") + 1

            # Reject keyword.
            sent.clear()
            srv.handle_message({
                "jsonrpc": "2.0",
                "id": 2,
                "method": "textDocument/rename",
                "params": {"textDocument": {"uri": a_uri}, "position": {"line": 0, "character": col}, "newName": "return"},
            })
            self.assertIn("error", sent[-1])

            # Reject collision with existing declaration `other`.
            sent.clear()
            srv.handle_message({
                "jsonrpc": "2.0",
                "id": 3,
                "method": "textDocument/rename",
                "params": {"textDocument": {"uri": a_uri}, "position": {"line": 0, "character": col}, "newName": "other"},
            })
            self.assertIn("error", sent[-1])

            # Valid rename stays strictly in a.cappu.
            sent.clear()
            srv.handle_message({
                "jsonrpc": "2.0",
                "id": 4,
                "method": "textDocument/rename",
                "params": {"textDocument": {"uri": a_uri}, "position": {"line": 0, "character": col}, "newName": "helper2"},
            })
            changes = sent[-1]["result"]["changes"]
            self.assertEqual(list(changes.keys()), [a_uri])
            self.assertEqual(len(changes[a_uri]), 2)

            # Reject non-ASCII identifiers (must match Cappu ASCII lexer rules).
            for bad_id, req_id in (("计算", 5), ("é", 6)):
                sent.clear()
                srv.handle_message({
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "method": "textDocument/rename",
                    "params": {"textDocument": {"uri": a_uri}, "position": {"line": 0, "character": col}, "newName": bad_id},
                })
                self.assertIn("error", sent[-1], f"expected error for non-ASCII newName {bad_id!r}")
                self.assertEqual(sent[-1]["error"]["code"], -32602)

    def test_rename_rejects_shadowing_and_cross_file_conflicts(self) -> None:
        # 1. Parameter, typed-let, new-name local, and match-pattern shadowing in defining file.
        cases = [
            (
                "param_shadow",
                "pub fn len() -> usize { return 0; }\n"
                "fn f(len: usize) -> usize { return len; }\n",
            ),
            (
                "typed_let_shadow",
                "pub fn len() -> usize { return 0; }\n"
                "fn g() -> usize { let len: usize = len(); return len; }\n",
            ),
            (
                "new_name_local_shadow",
                "pub fn len() -> usize { return 0; }\n"
                "fn h() -> usize { let size = 5; return size + len(); }\n",
            ),
            (
                "pattern_binding_shadow",
                "pub fn len() -> usize { return 0; }\n"
                "fn m(o: Option<usize>) -> usize { return match o { Some(len) => len, None => len() }; }\n",
            ),
            (
                "class_method_param_shadow",
                "pub fn len() -> usize { return 0; }\n"
                "class C { pub fn m(&self, len: usize) -> usize { return len; } }\n",
            ),
            (
                "class_method_new_name_param_conflict",
                "pub fn len() -> usize { return 0; }\n"
                "class C { pub fn m(&self, size: usize) -> usize { return size + len(); } }\n",
            ),
        ]
        for label, src_text in cases:
            with self.subTest(case=label):
                with tempfile.TemporaryDirectory() as tmp:
                    root = pathlib.Path(tmp)
                    fpath = root / "main.cappu"
                    fpath.write_text(src_text, encoding="utf-8")
                    furi = cappu_lsp.path_to_uri(fpath)
                    srv, sent = self._make_server(root)
                    srv.handle_message({
                        "jsonrpc": "2.0",
                        "method": "textDocument/didOpen",
                        "params": {"textDocument": {"uri": furi, "version": 1, "text": src_text}},
                    })
                    col = src_text.splitlines()[0].index("len") + 1
                    sent.clear()
                    srv.handle_message({
                        "jsonrpc": "2.0",
                        "id": 2,
                        "method": "textDocument/rename",
                        "params": {
                            "textDocument": {"uri": furi},
                            "position": {"line": 0, "character": col},
                            "newName": "size",
                        },
                    })
                    self.assertIn("error", sent[-1], f"{label} should refuse unsafe rename")
                    self.assertEqual(sent[-1]["error"]["code"], -32602)

        # 2. Cross-file new-name local conflict in unaliased importing module.
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            src = root / "src"
            src.mkdir()
            (root / "cappu.toml").write_text('[package]\nname = "app"\n', encoding="utf-8")
            lib_text = "pub fn len() -> usize { return 0; }\n"
            lib_path = src / "lib.cappu"
            lib_path.write_text(lib_text, encoding="utf-8")
            lib_uri = cappu_lsp.path_to_uri(lib_path)

            user_text = (
                "import root::lib::{len};\n"
                "fn run() -> usize { let size = 5; return size + len(); }\n"
            )
            (src / "user.cappu").write_text(user_text, encoding="utf-8")

            srv, sent = self._make_server(root)
            srv.handle_message({
                "jsonrpc": "2.0",
                "method": "textDocument/didOpen",
                "params": {"textDocument": {"uri": lib_uri, "version": 1, "text": lib_text}},
            })
            col = lib_text.splitlines()[0].index("len") + 1
            sent.clear()
            srv.handle_message({
                "jsonrpc": "2.0",
                "id": 2,
                "method": "textDocument/rename",
                "params": {
                    "textDocument": {"uri": lib_uri},
                    "position": {"line": 0, "character": col},
                    "newName": "size",
                },
            })
            self.assertIn("error", sent[-1])
            self.assertEqual(sent[-1]["error"]["code"], -32602)


if __name__ == "__main__":
    unittest.main()
