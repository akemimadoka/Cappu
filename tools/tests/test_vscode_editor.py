"""Automated validation for the minimal Cappu VS Code extension (Issue #64 T2)."""

import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
EXT_DIR = ROOT / "tools" / "editor" / "vscode"


def _collect_regexes(node, out):
    if isinstance(node, dict):
        for key in (
            "match",
            "begin",
            "end",
            "wordPattern",
            "increaseIndentPattern",
            "decreaseIndentPattern",
            "beforeText",
            "afterText",
        ):
            value = node.get(key)
            if isinstance(value, str):
                out.append((key, value))
        for value in node.values():
            _collect_regexes(value, out)
    elif isinstance(node, list):
        for item in node:
            _collect_regexes(item, out)


def _collect_includes(node, out):
    if isinstance(node, dict):
        inc = node.get("include")
        if isinstance(inc, str):
            out.append(inc)
        for value in node.values():
            _collect_includes(value, out)
    elif isinstance(node, list):
        for item in node:
            _collect_includes(item, out)


class VsCodeEditorTests(unittest.TestCase):
    def test_manifest_and_referenced_files_exist(self):
        pkg_path = EXT_DIR / "package.json"
        self.assertTrue(pkg_path.is_file(), f"missing {pkg_path}")
        pkg = json.loads(pkg_path.read_text(encoding="utf-8"))

        languages = pkg["contributes"]["languages"]
        self.assertEqual(len(languages), 1)
        lang = languages[0]
        self.assertEqual(lang["id"], "cappu")
        self.assertIn(".cappu", lang["extensions"])
        cfg_path = (EXT_DIR / lang["configuration"]).resolve()
        self.assertTrue(cfg_path.is_file(), f"missing {cfg_path}")

        grammars = pkg["contributes"]["grammars"]
        self.assertEqual(len(grammars), 1)
        grammar = grammars[0]
        self.assertEqual(grammar["language"], "cappu")
        self.assertEqual(grammar["scopeName"], "source.cappu")
        tm_path = (EXT_DIR / grammar["path"]).resolve()
        self.assertTrue(tm_path.is_file(), f"missing {tm_path}")

    def test_language_configuration_regexes_and_match_semicolon_indent(self):
        cfg = json.loads((EXT_DIR / "language-configuration.json").read_text(encoding="utf-8"))
        self.assertEqual(cfg["comments"]["lineComment"], "//")
        self.assertEqual(cfg["comments"]["blockComment"], ["/*", "*/"])

        regexes = []
        _collect_regexes(cfg, regexes)
        self.assertTrue(regexes)
        for key, pattern in regexes:
            with self.subTest(key=key, pattern=pattern):
                re.compile(pattern)

        inc = re.compile(cfg["indentationRules"]["increaseIndentPattern"])
        dec = re.compile(cfg["indentationRules"]["decreaseIndentPattern"])
        self.assertIsNotNone(inc.search("fn main() {"))
        self.assertIsNotNone(inc.search("    match x {"))
        self.assertIsNotNone(dec.search("    }"))
        self.assertIsNotNone(dec.search("    };"))
        self.assertIsNotNone(dec.search("    }; // end match"))

    def test_byte_string_literal_grammar_rules(self):
        tm = json.loads(
            (EXT_DIR / "syntaxes" / "cappu.tmLanguage.json").read_text(encoding="utf-8")
        )
        literals = tm["repository"]["literals"]["patterns"]
        byte_str = next(
            (p for p in literals if p.get("name") == "string.quoted.double.byte.cappu"),
            None,
        )
        self.assertIsNotNone(byte_str)
        self.assertIsNotNone(re.search(byte_str["begin"], 'let s = b"hello";'))
        self.assertIsNotNone(re.search(byte_str["end"], '"'))
        valid_esc = re.compile(byte_str["patterns"][0]["match"])
        invalid_esc = re.compile(byte_str["patterns"][1]["match"])
        for seq in (r"\0", r"\n", r"\r", r"\t", r"\\", r"\'", r'\"', r"\x00", r"\xFF"):
            self.assertIsNotNone(valid_esc.fullmatch(seq), seq)
        for bad in (r"\a", r"\u"):
            self.assertIsNone(valid_esc.fullmatch(bad), bad)
            self.assertIsNotNone(invalid_esc.fullmatch(bad), bad)

    def test_d065_type_shape_grammar_rules(self):
        tm = json.loads(
            (EXT_DIR / "syntaxes" / "cappu.tmLanguage.json").read_text(encoding="utf-8")
        )
        decls = tm["repository"]["declarations"]["patterns"]
        class_decl = re.compile(decls[1]["match"])
        self.assertIsNotNone(class_decl.search("class Ticket { id: u32 }"))
        self.assertIsNone(class_decl.search("struct Legacy { x: u8 }"))
        self.assertIsNone(class_decl.search("union Legacy { x: u8 }"))
        type_decl = re.compile(decls[2]["match"])
        m1 = type_decl.search("pub type Point = { x: i32, y: i32 };")
        self.assertIsNotNone(m1)
        self.assertEqual((m1.group(1), m1.group(2)), ("type", "Point"))
        m2 = type_decl.search("type Raw<T> = union { a: T, b: u8 };")
        self.assertIsNotNone(m2)
        self.assertEqual((m2.group(1), m2.group(2)), ("type", "Raw"))
        self.assertIsNone(type_decl.search("let k = type as u8;"))
        kw_decl = next(
            p["match"]
            for p in tm["repository"]["keywords"]["patterns"]
            if p.get("name") == "keyword.declaration.cappu"
        )
        self.assertIsNotNone(re.search(kw_decl, "type Point = { x: i32 };"))

    def test_textmate_grammar_structure_includes_and_tokens(self):
        tm = json.loads(
            (EXT_DIR / "syntaxes" / "cappu.tmLanguage.json").read_text(encoding="utf-8")
        )
        self.assertEqual(tm["scopeName"], "source.cappu")
        repo = tm["repository"]

        includes = []
        _collect_includes(tm, includes)
        for inc in includes:
            self.assertTrue(inc.startswith("#"), f"unexpected include {inc}")
            self.assertIn(inc[1:], repo, f"unresolved repository include {inc}")

        # Nested block comments must include themselves recursively.
        block_includes = []
        _collect_includes(repo["block-comment"], block_includes)
        self.assertIn("#block-comment", block_includes)

        regexes = []
        _collect_regexes(tm, regexes)
        for key, pattern in regexes:
            with self.subTest(key=key, pattern=pattern):
                re.compile(pattern)

        # Verify every Stage 0 reserved word in bootstrap/src/syntax.rs is covered.
        syntax_rs = (ROOT / "bootstrap" / "src" / "syntax.rs").read_text(encoding="utf-8")
        reserved_block = re.search(r"let reserved = \[(.*?)\];", syntax_rs, flags=re.S)
        self.assertIsNotNone(reserved_block, "could not find reserved list in bootstrap/src/syntax.rs")
        reserved_words = re.findall(r'"([^"]+)"', reserved_block.group(1))
        self.assertTrue(reserved_words)

        all_word_patterns = []
        for section in ("keywords", "literals", "types"):
            for entry in repo[section]["patterns"]:
                if "match" in entry:
                    all_word_patterns.append(re.compile(entry["match"]))
        for word in reserved_words:
            self.assertTrue(
                any(pat.fullmatch(word) for pat in all_word_patterns),
                f"Stage 0 reserved word {word!r} not covered by grammar",
            )

        # Contextual words and unadopted RFC keywords must NOT match as bare global keywords.
        keyword_patterns = [
            re.compile(p["match"])
            for p in repo["keywords"]["patterns"]
            if "match" in p
        ]
        for non_global in ("read", "copy", "consume", "allow", "drop", "ownership", "borrows", "case", "deinit", "Discard"):
            self.assertFalse(
                any(pat.fullmatch(non_global) for pat in keyword_patterns),
                f"contextual/unadopted word {non_global!r} must not match as a bare global keyword",
            )

        # Contextual phrases still match in context.
        for phrase in ("pub copy where", "allow drop", "ensures ownership", "ensures borrows"):
            self.assertTrue(
                any(pat.fullmatch(phrase) for pat in keyword_patterns),
                f"contextual phrase {phrase!r} not matched",
            )

        by_name = {p.get("name"): p for p in repo["literals"]["patterns"]}
        byte_escape = re.compile(by_name["constant.character.byte.cappu"]["patterns"][0]["match"])
        for esc in (r"\n", r"\r", r"\t", r"\0", r"\'", r"\\", r"\x7f", r"\xFF"):
            self.assertIsNotNone(byte_escape.fullmatch(esc), f"byte escape {esc!r} failed")

        int_pat = re.compile(by_name["constant.numeric.integer.cappu"]["match"])
        for lit in ("0", "42", "255u8", "100u32", "7usize", "1isize"):
            self.assertIsNotNone(int_pat.fullmatch(lit), f"int literal {lit!r} failed")

        op_pat = re.compile(repo["operators"]["patterns"][0]["match"])
        for op in ("->", "<-", "=>", "::", "+%", "-%", "*%", "&&", "||", "==", "!=", "<=", ">="):
            self.assertIsNotNone(op_pat.fullmatch(op), f"operator {op!r} failed")

    def test_lsp_client_manifest_and_node_integration(self):
        pkg = json.loads((EXT_DIR / "package.json").read_text(encoding="utf-8"))
        self.assertEqual(pkg.get("main"), "./extension.js")
        self.assertIn("onLanguage:cappu", pkg.get("activationEvents", []))

        ext_js = (EXT_DIR / "extension.js").resolve()
        client_js = (EXT_DIR / "lsp_client.js").resolve()
        self.assertTrue(ext_js.is_file(), f"missing {ext_js}")
        self.assertTrue(client_js.is_file(), f"missing {client_js}")

        props = pkg["contributes"]["configuration"]["properties"]
        for key in ("cappu.lsp.enabled", "cappu.lsp.pythonPath", "cappu.lsp.serverPath", "cappu.lsp.cappuPath"):
            self.assertIn(key, props)
        commands = {c["command"] for c in pkg["contributes"]["commands"]}
        self.assertIn("cappu.restartServer", commands)

        node = shutil.which("node")
        if node is None:
            return

        for script in (client_js, ext_js):
            check = subprocess.run([node, "--check", str(script)], capture_output=True, text=True, timeout=15)
            self.assertEqual(check.returncode, 0, f"node --check failed for {script}: {check.stderr}")

        # End-to-end Node.js CappuLspClient <-> real tools/lsp/cappu_lsp.py stdio test.
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = pathlib.Path(tmp)
            # Create a tiny fake cappu CLI that returns T1 JSON v1 diagnostics based on file contents.
            fake_cappu_py = tmp_path / "fake_cappu.py"
            fake_cappu_py.write_text(
                "import json, pathlib, sys\n"
                "target = pathlib.Path(sys.argv[2])\n"
                "text = target.read_bytes().decode('utf-8')\n"
                "if 'return true;' in text:\n"
                "    off = text.encode('utf-8').index(b'true')\n"
                "    rep = {'schema_version': 1, 'status': 'error', 'category': 'invalid_program',\n"
                "           'exit_code': 1, 'diagnostics': [{'severity': 'error', 'category': 'invalid_program',\n"
                "           'code': 'E2001', 'message': 'expected u32, found bool', 'file': str(target),\n"
                "           'span': {'byte_start': off, 'byte_end': off + 4, 'line': 2, 'column': 12}}]}\n"
                "    print(json.dumps(rep))\n"
                "    raise SystemExit(1)\n"
                "print(json.dumps({'schema_version': 1, 'status': 'ok', 'category': 'ok', 'exit_code': 0, 'diagnostics': []}))\n"
                "raise SystemExit(0)\n",
                encoding="utf-8",
            )
            if os.name == "nt":
                fake_bin = tmp_path / "fake-cappu.cmd"
                fake_bin.write_text(f'@"{sys.executable}" "{fake_cappu_py}" %*\r\n', encoding="utf-8")
            else:
                fake_bin = tmp_path / "fake-cappu.sh"
                fake_bin.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{fake_cappu_py}" "$@"\n', encoding="utf-8")
                fake_bin.chmod(0o755)

            main_cappu = tmp_path / "main.cappu"
            bad_src = "fn main() -> u32 {\n    return true;\n}\n"
            good_src = "fn main() -> u32 {\n    return 7u32;\n}\n"
            main_cappu.write_bytes(bad_src.encode("utf-8"))

            driver_js = tmp_path / "run_client_test.js"
            driver_js.write_text(
                '"use strict";\n'
                'const assert = require("assert");\n'
                'const fs = require("fs");\n'
                'const path = require("path");\n'
                'const { pathToFileURL } = require("url");\n'
                'const { CappuLspClient, JsonRpcFramer, encodeMessage, resolveServerScript } = require(process.env.CLIENT_JS);\n'
                '\n'
                '(async () => {\n'
                '  // 1. Test JsonRpcFramer with split multibyte UTF-8 chunks.\n'
                '  const framed = [];\n'
                '  const framer = new JsonRpcFramer((m) => framed.push(m), (e) => { throw e; });\n'
                '  const raw = Buffer.concat([encodeMessage({ a: "中文🚀" }), encodeMessage({ b: 2 })]);\n'
                '  framer.push(raw.slice(0, 10));\n'
                '  framer.push(raw.slice(10, 25));\n'
                '  framer.push(raw.slice(25));\n'
                '  assert.deepStrictEqual(framed, [{ a: "中文🚀" }, { b: 2 }]);\n'
                '\n'
                '  // 2. Auto-resolve server script from extension directory.\n'
                '  const serverPath = resolveServerScript(process.env.EXT_DIR, "");\n'
                '  assert.ok(fs.existsSync(serverPath), "server script must resolve");\n'
                '\n'
                '  // 3. End-to-end CappuLspClient <-> real tools/lsp/cappu_lsp.py.\n'
                '  const diagQueue = [];\n'
                '  let waiter = null;\n'
                '  function nextDiag(timeoutMs = 10000) {\n'
                '    if (diagQueue.length > 0) return Promise.resolve(diagQueue.shift());\n'
                '    return new Promise((resolve, reject) => {\n'
                '      const t = setTimeout(() => { waiter = null; reject(new Error("diag timeout")); }, timeoutMs);\n'
                '      waiter = (item) => { clearTimeout(t); waiter = null; resolve(item); };\n'
                '    });\n'
                '  }\n'
                '  const client = new CappuLspClient({\n'
                '    pythonPath: process.env.PYTHON_EXE,\n'
                '    serverPath,\n'
                '    cappuPath: process.env.FAKE_CAPPU,\n'
                '    onDiagnostics: (uri, diagnostics, version) => {\n'
                '      const item = { uri, diagnostics, version };\n'
                '      if (waiter) waiter(item); else diagQueue.push(item);\n'
                '    },\n'
                '  });\n'
                '  const init = await client.start(pathToFileURL(process.env.TMP_DIR).toString());\n'
                '  assert.ok(init && init.capabilities && init.capabilities.documentSymbolProvider);\n'
                '\n'
                '  const uri = pathToFileURL(process.env.MAIN_CAPPU).toString();\n'
                '  const badSrc = process.env.BAD_SRC;\n'
                '  const goodSrc = process.env.GOOD_SRC;\n'
                '  client.didOpen(uri, 1, badSrc);\n'
                '  const d1 = await nextDiag();\n'
                '  assert.strictEqual(d1.diagnostics.length, 1);\n'
                '  assert.strictEqual(d1.diagnostics[0].code, "E2001");\n'
                '\n'
                '  const syms = await client.documentSymbols(uri);\n'
                '  assert.deepStrictEqual(syms.map((s) => s.name), ["main"]);\n'
                '\n'
                '  // Stale didSave after newer didChange must NOT publish stale diagnostics.\n'
                '  client.didChange(uri, 2, goodSrc);\n'
                '  client.didSave(uri, badSrc);\n'
                '  await new Promise((r) => setTimeout(r, 300));\n'
                '  assert.strictEqual(diagQueue.length, 0);\n'
                '\n'
                '  // Write v2 to disk and save -> diagnostics cleared.\n'
                '  fs.writeFileSync(process.env.MAIN_CAPPU, goodSrc, "utf8");\n'
                '  client.didSave(uri, goodSrc);\n'
                '  const d2 = await nextDiag();\n'
                '  assert.deepStrictEqual(d2.diagnostics, []);\n'
                '\n'
                '  const defLoc = await client.definition(uri, 0, 4);\n'
                '  assert.ok(defLoc && defLoc.uri === uri, "definition should resolve local fn");\n'
                '  const hov = await client.hover(uri, 0, 4);\n'
                '  assert.ok(hov && hov.contents && hov.contents.value.includes("fn main"), "hover should include fn signature");\n'
                '  const comps = await client.completion(uri, 0, 4);\n'
                '  assert.ok(Array.isArray(comps) && comps.some((c) => c.label === "main"), "completion should include local fn");\n'
                '  const refs = await client.references(uri, 0, 4, true);\n'
                '  assert.ok(Array.isArray(refs) && refs.length >= 1 && refs[0].uri === uri, "references should find local fn");\n'
                '  const wsSyms = await client.workspaceSymbols("main");\n'
                '  assert.ok(Array.isArray(wsSyms) && wsSyms.some((s) => s.name === "main"), "workspaceSymbols should find main");\n'
                '  const sigHelp = await client.signatureHelp(uri, 0, 8, "(");\n'
                '  assert.ok(sigHelp === null || Array.isArray(sigHelp.signatures), "signatureHelp RPC should succeed");\n'
                '  const prep = await client.prepareRename(uri, 0, 4);\n'
                '  assert.ok(prep && prep.placeholder === "main", "prepareRename should return main");\n'
                '  const ren = await client.rename(uri, 0, 4, "entry");\n'
                '  assert.ok(ren && ren.changes && Array.isArray(ren.changes[uri]) && ren.changes[uri].length === 1, "rename should produce workspace edit");\n'
                '\n'
                '  await client.stop();\n'
                '  assert.strictEqual(client.isRunning, false);\n'
                '})().catch((err) => { console.error(err); process.exit(1); });\n',
                encoding="utf-8",
            )
            env = {
                **os.environ,
                "CLIENT_JS": str(client_js),
                "EXT_DIR": str(EXT_DIR),
                "PYTHON_EXE": sys.executable,
                "FAKE_CAPPU": str(fake_bin),
                "TMP_DIR": str(tmp_path),
                "MAIN_CAPPU": str(main_cappu),
                "BAD_SRC": bad_src,
                "GOOD_SRC": good_src,
            }
            res = subprocess.run([node, str(driver_js)], env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(res.returncode, 0, f"Node LSP integration test failed:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")

            # 4. Extension-level lifecycle race tests directly executing real extension.js.
            lifecycle_js = tmp_path / "run_extension_lifecycle_test.js"
            lifecycle_js.write_text(
                '"use strict";\n'
                'const assert = require("assert");\n'
                'const Module = require("module");\n'
                'const path = require("path");\n'
                '\n'
                'const clients = [];\n'
                'let enabled = true;\n'
                'let restartCmd = null;\n'
                'let configListener = null;\n'
                'let symbolProvider = null;\n'
                'let defProvider = null;\n'
                'let hoverProvider = null;\n'
                'let compProvider = null;\n'
                'let refProvider = null;\n'
                'let wsSymProvider = null;\n'
                'let sigProvider = null;\n'
                'let renameProvider = null;\n'
                'const diagMap = new Map();\n'
                '\n'
                'class FakeClient {\n'
                '  constructor(opts) {\n'
                '    this.opts = opts;\n'
                '    this.stopCount = 0;\n'
                '    this.running = false;\n'
                '    this._resolveStart = null;\n'
                '    clients.push(this);\n'
                '  }\n'
                '  start() {\n'
                '    this.running = true;\n'
                '    return new Promise((resolve) => { this._resolveStart = resolve; });\n'
                '  }\n'
                '  finishStart() { if (this._resolveStart) { const r = this._resolveStart; this._resolveStart = null; r({}); } }\n'
                '  didOpen() {}\n'
                '  didChange() {}\n'
                '  didSave() {}\n'
                '  didClose() {}\n'
                '  async documentSymbols() { return [{ name: "from_client", kind: 12, range: { start: { line: 0, character: 0 }, end: { line: 0, character: 1 } } }]; }\n'
                '  async definition(uri) { return { uri, range: { start: { line: 0, character: 0 }, end: { line: 0, character: 4 } } }; }\n'
                '  async hover() { return { contents: { kind: "markdown", value: "```cappu\\nfn main()\\n```" } }; }\n'
                '  async completion() { return [{ label: "main", kind: 3, detail: "fn main()" }]; }\n'
                '  async references(uri) { return [{ uri, range: { start: { line: 0, character: 0 }, end: { line: 0, character: 4 } } }]; }\n'
                '  async workspaceSymbols() { return [{ name: "main", kind: 12, containerName: "root::main", location: { uri: "file:///a.cappu", range: { start: { line: 0, character: 0 }, end: { line: 0, character: 4 } } } }]; }\n'
                '  async signatureHelp() { return { signatures: [{ label: "fn main()", parameters: [] }], activeSignature: 0, activeParameter: 0 }; }\n'
                '  async stop() { this.stopCount += 1; this.running = false; }\n'
                '}\n'
                '\n'
                'const fakeVscode = {\n'
                '  Range: class { constructor(s, e) { this.start = s; this.end = e; } },\n'
                '  Position: class { constructor(l, c) { this.line = l; this.character = c; } },\n'
                '  Location: class { constructor(u, r) { this.uri = u; this.range = r; } },\n'
                '  MarkdownString: class { constructor(v) { this.value = v; } },\n'
                '  Hover: class { constructor(c, r) { this.contents = c; this.range = r; } },\n'
                '  CompletionItem: class { constructor(l, k) { this.label = l; this.kind = k; } },\n'
                '  CompletionItemKind: { Text: 0, Function: 2, Class: 6, Interface: 7, Module: 8, Keyword: 13, Struct: 21 },\n'
                '  SymbolInformation: class { constructor(n, k, c, l) { this.name = n; this.kind = k; this.containerName = c; this.location = l; } },\n'
                '  SignatureHelp: class { constructor() { this.signatures = []; this.activeSignature = 0; this.activeParameter = 0; } },\n'
                '  SignatureInformation: class { constructor(l, d) { this.label = l; this.documentation = d; this.parameters = []; } },\n'
                '  ParameterInformation: class { constructor(l) { this.label = l; } },\n'
                '  WorkspaceEdit: class { constructor() { this.edits = []; } replace(u, r, t) { this.edits.push({ u, r, t }); } },\n'
                '  Diagnostic: class { constructor(r, m, s) { this.range = r; this.message = m; this.severity = s; } },\n'
                '  DocumentSymbol: class { constructor(n, d, k, r, s) { this.name = n; this.detail = d; this.kind = k; this.range = r; this.selectionRange = s; } },\n'
                '  DiagnosticSeverity: { Error: 0, Warning: 1, Information: 2, Hint: 3 },\n'
                '  SymbolKind: { Class: 4, Enum: 9, Interface: 10, Function: 11, Struct: 22 },\n'
                '  Uri: { parse: (s) => ({ toString: () => s, fsPath: s, scheme: "file" }) },\n'
                '  window: {\n'
                '    createOutputChannel: () => ({ appendLine: () => {}, dispose: () => {} }),\n'
                '    showErrorMessage: () => {},\n'
                '    showWarningMessage: () => {},\n'
                '  },\n'
                '  languages: {\n'
                '    createDiagnosticCollection: () => ({\n'
                '      set: (uri, d) => diagMap.set(uri.toString(), d),\n'
                '      delete: (uri) => diagMap.delete(uri.toString()),\n'
                '      clear: () => diagMap.clear(),\n'
                '      dispose: () => {},\n'
                '    }),\n'
                '    registerDocumentSymbolProvider: (_sel, prov) => { symbolProvider = prov; return { dispose: () => {} }; },\n'
                '    registerDefinitionProvider: (_sel, prov) => { defProvider = prov; return { dispose: () => {} }; },\n'
                '    registerHoverProvider: (_sel, prov) => { hoverProvider = prov; return { dispose: () => {} }; },\n'
                '    registerCompletionItemProvider: (_sel, prov) => { compProvider = prov; return { dispose: () => {} }; },\n'
                '    registerReferenceProvider: (_sel, prov) => { refProvider = prov; return { dispose: () => {} }; },\n'
                '    registerWorkspaceSymbolProvider: (prov) => { wsSymProvider = prov; return { dispose: () => {} }; },\n'
                '    registerSignatureHelpProvider: (_sel, prov) => { sigProvider = prov; return { dispose: () => {} }; },\n'
                '    registerRenameProvider: (_sel, prov) => { renameProvider = prov; return { dispose: () => {} }; },\n'
                '  },\n'
                '  workspace: {\n'
                '    workspaceFolders: [],\n'
                '    textDocuments: [],\n'
                '    getConfiguration: () => ({ get: (k, def) => (k === "enabled" ? enabled : def) }),\n'
                '    onDidOpenTextDocument: () => ({ dispose: () => {} }),\n'
                '    onDidChangeTextDocument: () => ({ dispose: () => {} }),\n'
                '    onDidSaveTextDocument: () => ({ dispose: () => {} }),\n'
                '    onDidCloseTextDocument: () => ({ dispose: () => {} }),\n'
                '    onDidChangeConfiguration: (fn) => { configListener = fn; return { dispose: () => {} }; },\n'
                '  },\n'
                '  commands: {\n'
                '    registerCommand: (id, fn) => { if (id === "cappu.restartServer") restartCmd = fn; return { dispose: () => {} }; },\n'
                '  },\n'
                '};\n'
                '\n'
                'const origLoad = Module._load;\n'
                'Module._load = function (request, parent, isMain) {\n'
                '  if (request === "vscode") return fakeVscode;\n'
                '  if (request === "./lsp_client") {\n'
                '    return { CappuLspClient: FakeClient, defaultPythonCommand: () => "python", resolveServerScript: () => "fake_lsp.py" };\n'
                '  }\n'
                '  return origLoad.call(this, request, parent, isMain);\n'
                '};\n'
                '\n'
                'const ext = require(path.join(process.env.EXT_DIR, "extension.js"));\n'
                'const flush = () => new Promise((r) => setImmediate(r));\n'
                '\n'
                '(async () => {\n'
                '  // Race 1: Restart while first initialize is pending; second finishes first, first finishes late.\n'
                '  ext.activate({ extensionPath: process.env.EXT_DIR, subscriptions: [] });\n'
                '  await flush();\n'
                '  assert.strictEqual(clients.length, 1);\n'
                '  const c1 = clients[0];\n'
                '  const restartP = restartCmd();\n'
                '  await flush();\n'
                '  assert.strictEqual(clients.length, 2);\n'
                '  const c2 = clients[1];\n'
                '  assert.ok(c1.stopCount >= 1, "c1 must be stopped on restart during initialize");\n'
                '  c2.finishStart();\n'
                '  await restartP;\n'
                '  c1.finishStart();\n'
                '  await flush();\n'
                '  // Stale c1 diagnostics must be ignored; c2 diagnostics must be applied.\n'
                '  c1.opts.onDiagnostics("file:///a.cappu", [{ message: "stale" }], 1);\n'
                '  assert.strictEqual(diagMap.has("file:///a.cappu"), false);\n'
                '  c2.opts.onDiagnostics("file:///a.cappu", [{ message: "fresh" }], 1);\n'
                '  assert.strictEqual(diagMap.get("file:///a.cappu")[0].message, "fresh");\n'
                '  const docStub = { uri: fakeVscode.Uri.parse("file:///a.cappu") };\n'
                '  const loc = await defProvider.provideDefinition(docStub, { line: 0, character: 0 });\n'
                '  assert.ok(loc && loc.uri.toString() === "file:///a.cappu");\n'
                '  const hov = await hoverProvider.provideHover(docStub, { line: 0, character: 0 });\n'
                '  assert.ok(hov && hov.contents.value.includes("fn main"));\n'
                '  const cis = await compProvider.provideCompletionItems(docStub, { line: 0, character: 0 }, null, { triggerCharacter: ":" });\n'
                '  assert.ok(cis.length === 1 && cis[0].label === "main");\n'
                '  const refs = await refProvider.provideReferences(docStub, { line: 0, character: 0 }, { includeDeclaration: true });\n'
                '  assert.ok(refs.length === 1 && refs[0].uri.toString() === "file:///a.cappu");\n'
                '  const ws = await wsSymProvider.provideWorkspaceSymbols("main");\n'
                '  assert.ok(ws.length === 1 && ws[0].name === "main");\n'
                '  const sh = await sigProvider.provideSignatureHelp(docStub, { line: 0, character: 0 }, null, { triggerCharacter: "(" });\n'
                '  assert.ok(sh && sh.signatures.length === 1 && sh.signatures[0].label === "fn main()");\n'
                '  await ext.deactivate();\n'
                '  assert.strictEqual(c1.running, false);\n'
                '  assert.strictEqual(c2.running, false);\n'
                '  assert.ok(c2.stopCount >= 1);\n'
                '\n'
                '  // Race 2: Disable (enabled=false) while initialize is pending -> late resolve must stop & not activate.\n'
                '  enabled = true;\n'
                '  ext.activate({ extensionPath: process.env.EXT_DIR, subscriptions: [] });\n'
                '  await flush();\n'
                '  const c3 = clients[2];\n'
                '  enabled = false;\n'
                '  configListener({ affectsConfiguration: (k) => k === "cappu.lsp" });\n'
                '  await flush();\n'
                '  c3.finishStart();\n'
                '  await flush();\n'
                '  assert.strictEqual(c3.running, false);\n'
                '  assert.ok(c3.stopCount >= 1);\n'
                '  const syms = await symbolProvider.provideDocumentSymbols({ uri: fakeVscode.Uri.parse("file:///a.cappu") });\n'
                '  assert.deepStrictEqual(syms, []);\n'
                '})().catch((err) => { console.error(err); process.exit(1); });\n',
                encoding="utf-8",
            )
            res2 = subprocess.run([node, str(lifecycle_js)], env=env, capture_output=True, text=True, timeout=15)
            self.assertEqual(res2.returncode, 0, f"Extension lifecycle test failed:\nSTDOUT:\n{res2.stdout}\nSTDERR:\n{res2.stderr}")


if __name__ == "__main__":
    unittest.main()
