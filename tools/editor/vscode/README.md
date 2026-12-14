# Cappu VS Code Extension

轻量级 Cappu（`.cappu`）VS Code 语言扩展（Issue #64 单元 T2 + T4），零 `npm` 依赖，提供文件识别、TextMate 语法高亮、括号匹配、注释切换、基础缩进配置，以及直连 [tools/lsp/cappu_lsp.py](../../lsp/cappu_lsp.py) 的最小 stdio LSP 客户端（打开/保存诊断与文档符号）。

## 当前状态

- 已实现（T2）：`.cappu` 语言注册、与现行 Stage 0 / F0 词法一致的 TextMate 语法（含嵌套 `/* ... */` 块注释、`b'...'` 字节字面量、整数后缀、契约与所有权关键字、`match ... { ... };` 语句结构）、括号与缩进配置。
- 已实现（T4）：零依赖 Node.js stdio LSP 客户端（`lsp_client.js` + `extension.js`），打开 `.cappu` 文件时自动启动 `tools/lsp/cappu_lsp.py` 提供诊断、保存重检、文档符号、本文件/跨模块跳转定义、悬停签名与注释提示、`alias::` 成员与关键字补全、查找引用、工作区符号搜索、调用参数提示与跨模块符号重命名，支持 `cappu.lsp.*` 配置项与 `Cappu: Restart Language Server` 命令。

## 安装与调试

```text
code --extensionDevelopmentPath=tools/editor/vscode
```

详细安装步骤、LSP 配置说明、手工验收清单与覆盖边界见 [docs/tools/vscode-editor.md](../../../docs/tools/vscode-editor.md)。
