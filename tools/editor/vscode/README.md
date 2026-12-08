# Cappu VS Code Extension

轻量级 Cappu（`.cappu`）VS Code 语言扩展（Issue #64 单元 T2），提供文件识别、TextMate 语法高亮、括号匹配、注释切换与基础缩进配置。

## 当前状态

- 已实现：`.cappu` 语言注册、与现行 Stage 0 / F0 词法一致的 TextMate 语法（含嵌套 `/* ... */` 块注释、`b'...'` 字节字面量、整数后缀、契约与所有权关键字、`match ... { ... };` 语句结构）、括号与缩进配置。
- 尚未包含：LSP 客户端接线（见 Issue #64 单元 T3）。

## 安装与调试

```text
code --extensionDevelopmentPath=tools/editor/vscode
```

详细安装步骤、手工验收清单与覆盖边界见 [docs/tools/vscode-editor.md](../../../docs/tools/vscode-editor.md)。
