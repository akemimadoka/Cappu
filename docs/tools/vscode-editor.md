# Cappu VS Code 轻量语言扩展（Issue #64 T2 / T4）

本扩展位于 [tools/editor/vscode/](../../tools/editor/vscode/)，零 `npm` 依赖，为 `.cappu` 源码提供基础编辑支持与最小 LSP 客户端接线：语言识别、TextMate 语法高亮、括号匹配、注释切换、基础缩进配置，以及直连 [tools/lsp/cappu_lsp.py](../../tools/lsp/cappu_lsp.py) 的打开/保存诊断与文档符号。

## 支持范围与语法一致性

- **文件识别**：自动关联 `.cappu` 扩展名（语言 ID：`cappu`，TextMate 作用域：`source.cappu`）。
- **语法高亮**（[cappu.tmLanguage.json](../../tools/editor/vscode/syntaxes/cappu.tmLanguage.json)）：
  - 行注释 `// ...` 与**嵌套块注释** `/* ... /* ... */ ... */`；
  - `b'...'` 字节字面量及合法转义（`\n`、`\r`、`\t`、`\0`、`\'`、`\\`、`\xHH`），非法转义标红；
  - 十进制整数字面量及类型后缀（`u8`–`u64`、`usize`、`i8`–`i64`、`isize`）、布尔值与 `Some`/`None`；
  - 现行 Stage 0 保留字与语句/声明关键字（含 `pure` / `for` / `loop` / `break` / `enum` / `state` / `ghost` / `proof` / `impl` / `dyn` / `exists` / `mixin` / `using` / `sealed` / `module` / `perform` 等），上下文词（`pub copy where`、`allow drop`、`ensures ownership/borrows`、`invariant(`）仅在上下文短语中着色，不把 `fn read` / `fn copy` / `fn consume` 等用户函数误标为关键字；内建类型与运算符（含回绕运算 `+%`、`-%`、`*%` 及 `->`、`<-`、`=>`、`::`）。
  - **不包含未采纳提案语法**：宏 RFC（`#63`）、结构 `Discard` / `deinit`（`#83`）等未冻结规则不写入当前语法。
- **编辑配置**（[language-configuration.json](../../tools/editor/vscode/language-configuration.json)）：
  - `//` 行注释与 `/* ... */` 块注释切换；
  - `{}`、`[]`、`()`、`''` 自动闭合与配对高亮；
  - `{` / `(` / `[` 增缩进、`}` / `};` / `},` / `)` / `]` 减缩进（兼容 `match ... { ... };` 语句分号规则）。

- **最小 LSP 客户端接线**（[lsp_client.js](../../tools/editor/vscode/lsp_client.js)、[extension.js](../../tools/editor/vscode/extension.js)）：
  - 零外部 `npm` 依赖，直接使用 Node.js 内置 `child_process` 与 LSP `Content-Length` 帧收发，打开 `.cappu` 文件时自动启动 [tools/lsp/cappu_lsp.py](../../tools/lsp/cappu_lsp.py)；
  - 接线 `textDocument/didOpen`、`didChange`、`didSave`、`didClose`、`publishDiagnostics`（核对文档版本号防旧结果覆盖）与 `textDocument/documentSymbol`；
  - 提供配置项 `cappu.lsp.enabled`（默认 `true`）、`cappu.lsp.pythonPath`、`cappu.lsp.serverPath`、`cappu.lsp.cappuPath` 以及命令 `Cappu: Restart Language Server`（`cappu.restartServer`），配置变更自动重启服务。

## 本地安装与调试

扩展无需 `npm install` 或打包构建步骤，可通过以下任一方式加载：

1. **开发模式直接启动（推荐调试）**：
   ```text
   code --extensionDevelopmentPath=tools/editor/vscode
   ```
2. **本地安装到用户扩展目录**：
   - Windows PowerShell：将 `tools/editor/vscode` 复制（或创建目录联接）到 `%USERPROFILE%\.vscode\extensions\cappu.cappu-lang-0.2.0`（如复制而非联接，需在设置中将 `cappu.lsp.serverPath` 指向仓库内的 `tools/lsp/cappu_lsp.py`）。
   - Linux / macOS：将 `tools/editor/vscode` 复制或软链接到 `~/.vscode/extensions/cappu.cappu-lang-0.2.0`。
   - 重启 VS Code 或执行命令 `Developer: Reload Window`。

## 验收方式

- **自动化校验**（已纳入 `tools/tests/`，随 `python verify.py` 的 `tools-tests` 执行）：[tools/tests/test_vscode_editor.py](../../tools/tests/test_vscode_editor.py) 校验 `package.json` 引用与 LSP 配置声明、全部正则可编译、嵌套块注释自引用、现行关键字与 `match ... { ... };` 缩进规则；环境存在 `node` 时另运行 `node --check` 与真实的 Node.js `CappuLspClient` ↔ `tools/lsp/cappu_lsp.py` 端到端 stdio 集成测试（涵盖多字节分帧、诊断发布、文档符号、陈旧 `didSave` 保护与保存后清除诊断）。
- **手工客户端验收清单**（在本地 VS Code 中执行，不作为 CI 门槛）：
  1. 用上述方式加载扩展，打开仓库内任意示例（如 [compiler/src/lexer.cappu](../../compiler/src/lexer.cappu) 或 [bootstrap/tests/m1/](../../bootstrap/tests/m1/) 下的 `.cappu` 文件），确认右下角语言模式自动识别为 `Cappu`。
  2. 验证嵌套 `/* a /* b */ c */` 注释、`b'\n'` / `b'\xff'` 字节字面量、整数后缀与契约关键字高亮正常。
  3. 验证行/块注释快捷键（`Ctrl+/`、`Shift+Alt+A`）、括号配对、严格分号规则下 `match x { ... };` 回车后缩进回到语句层，以及臂尾 `match` 后接 `}` 时正确减缩进（`#84`）。
  4. 引入语法/类型/所有权错误并保存，确认问题面板显示与 `cappu check --format json` 一致的错误码与位置，大纲（Outline）显示顶层符号，修复并保存后诊断清除。

## 后续范围

跨文件跳转 / 引用、上下文补全、重命名、增量检查、格式化与语义高亮留待后续按实际需求排期；最小 LSP 协议细节见 [docs/tools/minimal-lsp.md](minimal-lsp.md)。
