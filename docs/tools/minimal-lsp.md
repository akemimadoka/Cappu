# Cappu 最小 stdio LSP（Issue #64 T3）

[tools/lsp/cappu_lsp.py](../../tools/lsp/cappu_lsp.py) 是零第三方依赖的 Python 3 stdio Language Server（依据 LSP 3.17），通过调用 Stage 0 的 `cappu check --format json`（[JSON Diagnostics v1](json-diagnostics.md)）提供基础诊断与文档符号。

## 已声明并实现的能力

`initialize` 响应严格只声明当前实际实现的能力：

- **`positionEncoding`**：按客户端 `capabilities.general.positionEncodings` 协商，支持 `utf-16`（默认）、`utf-8` 与 `utf-32`。
- **`textDocumentSync`**：`openClose: true`、`change: 1`（全量同步）、`save: { includeText: true }`。
  - `didOpen` / `didSave`：自动向上查找最近的 `cappu.toml` 做项目检查，否则做单文件检查；通过 `cappu check <target> --format json` 获取诊断。
  - `didChange`：立即更新内存快照与文档版本号并递增代数（`generation`），供 `documentSymbol` 实时读取并使在途的旧版本检查结果失效。
  - `didClose`：移除文档快照并清除此前为该文档或项目发布的诊断。
- **`documentSymbolProvider: true`**：跳过行注释 `//`、嵌套块注释 `/* ... */` 与 `b'...'` 字节字面量，提取顶层 `fn`、`class`、`struct`、`union` 与 `concept` 符号及其准确范围。

## 一致性与容错保证

1. **版本快照防陈旧覆盖**：每次打开、编辑、保存或关闭均递增文档代数；后台检查返回后若文档版本或代数已推进（或已关闭），结果会被直接丢弃，不会用旧诊断覆盖新结果。
2. **修复后清除旧诊断**：记录每次项目 / 单文件检查发布过诊断的全部真实文件 URI；后续检查通过或错误转移到其他文件时，对已不再有错误的 URI 显式发布空数组 `diagnostics: []`。
3. **失败不冒充通过**：当 `cappu` 二进制缺失、超时、崩溃或输出不符合 `schema_version == 1` 时，绝不发布空诊断冒充检查通过，而是通过 `window/showMessage` 与 `window/logMessage` 上报错误且保持服务不崩溃。
4. **精确字节坐标换算**：以 T1 输出的 0-based UTF-8 `byte_start`（及可选 `byte_end`）为准，按协商编码精确换算为 LSP `line` / `character`，正确处理中文（3 字节 / 1 UTF-16 单元）、非 BMP 字符（如 `🚀`，4 字节 / 2 UTF-16 代理单元）、LF / CRLF、含空格路径以及跨文件项目错误。

## 运行与调试

```text
# 自动查找 $CAPPU_BIN、build/stage0/release/cappu、build/stage0/debug/cappu 或 PATH
python tools/lsp/cappu_lsp.py

# 显式指定编译器路径
python tools/lsp/cappu_lsp.py --cappu build/stage0/release/cappu
```

## 验收方式与范围限制

- **自动化验收**（已纳入 `tools/tests/`，随 `python verify.py` 的 `verifier-core` 执行）：[tools/tests/test_lsp.py](../../tools/tests/test_lsp.py) 覆盖 UTF-8 ↔ UTF-16/UTF-8/UTF-32 坐标换算（中文 / emoji / CRLF）、含空格路径与 verbatim 剥离、文档符号、异步陈旧版本丢弃、编译器失败告警不冒充通过，以及在存在 Stage 0 二进制时的真实 stdio 子进程端到端跨文件项目检查与修复清除。
- **尚未包含**：跨文件跳转 / 引用、上下文补全、重命名、增量分析、格式化、语义高亮与 VS Code 自动拉起客户端封装（按 #64 后续排期）。
