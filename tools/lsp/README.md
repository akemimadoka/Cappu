# Cappu Minimal LSP

基于 Python 3 标准库（零第三方依赖）的最小 stdio LSP 服务（Issue #64 单元 T3），通过 Stage 0 `cappu check --format json`（T1）提供打开 / 保存诊断与文档符号。

## 当前状态

- 已实现：LSP 3.17 `Content-Length` stdio 传输、`positionEncoding` 协商（默认 `utf-16`，支持 `utf-8` / `utf-32`）、打开 / 保存检查（自动识别最近 `cappu.toml` 项目或单文件）、文档版本快照防陈旧覆盖、修复后清除旧诊断、编译器失败显式告警不冒充通过，以及顶层文档符号（`fn` / `class` / `struct` / `union` / `concept`）。
- 尚未包含：跨文件跳转 / 引用、上下文补全、重命名、增量分析、格式化。

## 运行方式

```text
python tools/lsp/cappu_lsp.py --cappu path/to/cappu
```

详细协议能力、坐标换算规则与验收方式见 [docs/tools/minimal-lsp.md](../../docs/tools/minimal-lsp.md)。
