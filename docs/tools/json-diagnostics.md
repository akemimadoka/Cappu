# 机器可读诊断接口（JSON Diagnostics v1）

本文档定义 `cappu check --format json` 的版本化机器可读诊断接口（Issue [#64](https://github.com/akemimadoka/Cappu/issues/64) 单元 T1）。当前由 Stage 0（[bootstrap/src/diagnostics_json.rs](../../bootstrap/src/diagnostics_json.rs) 与 [bootstrap/src/main.rs](../../bootstrap/src/main.rs)）实现，后续 F0 编译器与 T3 LSP 沿同一协议接入。

## 调用方式

```text
cappu check <file.cappu | cappu.toml> [--format text|json]
```

- 省略 `--format` 或显式传 `--format text` 时，保持既有人类可读输出与退出码不变；选项须写在路径之后，重复传 `--format` 会被拒绝（退出码 `2`）。
- `--format json` 时，无论检查通过还是遇到语言错误、不支持边界或文件读取失败，均向标准输出写入**单行 UTF-8 JSON 对象**（以 `\n` 结尾），不向标准错误混入诊断文本。
- 参数语法本身非法（如未知选项或 `--format` 值不是 `text`/`json`）仍属 CLI 用法错误，向标准错误输出提示并以退出码 `2` 结束。

## Schema v1

```json
{
  "schema_version": 1,
  "command": "check",
  "mode": "file",
  "input": "path/to/main.cappu",
  "status": "error",
  "category": "invalid_program",
  "exit_code": 1,
  "summary": null,
  "diagnostics": [
    {
      "severity": "error",
      "category": "invalid_program",
      "code": "E2001",
      "message": "expected u32, found bool",
      "file": "path/to/main.cappu",
      "span": {
        "byte_start": 25,
        "byte_end": null,
        "line": 2,
        "column": 5
      }
    }
  ]
}
```

### 顶层字段

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `schema_version` | `integer` | 协议版本号，当前固定为 `1`；不兼容变更时递增 |
| `command` | `string` | 固定为 `"check"` |
| `mode` | `"file" \| "project"` | 单文件检查或 `cappu.toml` 项目检查 |
| `input` | `string` | CLI 传入的原始目标路径 |
| `status` | `"ok" \| "error"` | 总体检查结果；`"ok"` 当且仅当 `exit_code == 0` 且 `diagnostics == []` |
| `category` | `string` | 结果分类，见下表 |
| `exit_code` | `integer` | 与进程实际退出码一致 |
| `summary` | `object \| null` | `status == "ok"` 时为 `{"functions": N, "modules": M}`，失败时为 `null` |
| `diagnostics` | `array` | 诊断条目列表；成功时为空数组 `[]` |

### 分类与退出码

| `category` | 退出码 | 含义 |
| --- | --- | --- |
| `ok` | `0` | 检查通过 |
| `invalid_program` | `1` | 语言静态错误（词法、语法、名称、类型、所有权或清单 `E1010`） |
| `unsupported` | `2` | 超出当前编译器实现范围（`E0002`） |
| `runtime` | `3` | 运行期错误（预留给共享分类） |
| `build` | `4` | 项目加载 / 构建基础设施错误（`E5001`，参见 [C11 后端](../bootstrap/native.md)，如缺失清单文件） |
| `io` | `4` | 单文件读取等 I/O 失败（`E5002`，本协议新增） |

> 注：默认 `text` 模式下，单文件读取失败仍沿用既有退出码 `2`（与 CLI 用法错误共用）；`--format json` 统一将该类 I/O 失败归入退出码 `4`，以便 LSP 与脚本将 I/O 失败与 `unsupported` / CLI 用法错误（`2`）区分开。

### 诊断条目与位置语义

每条诊断包含 `severity`（当前为 `"error"`）、`category`、`code`、`message`、`file` 与 `span`：

- **`file`**：错误实际所在文件的真实路径。当目标文件存在时，单文件模式与项目模式均输出**规范化绝对路径**，并剥离 Windows verbatim 前缀（`\\?\C:\...` 还原为 `C:\...`，`\\?\UNC\...` 还原为 `\\...`）以便编辑器与 LSP 匹配文档 URI；当目标文件不存在（如 `io` / 缺失清单错误）时回退为传入路径（同样剥离 verbatim 前缀）。项目检查中若错误发生在被导入模块或依赖包，指向该模块真实源码路径而非 `cappu.toml`。
- **`span`**：存在源码位置时为 `{"byte_start", "byte_end", "line", "column"}`；对于 `io`（`E5002`）与 `build`（`E5001`）这类无源码位置的错误为 `null`，不伪造 `1:1`。
  - **`byte_start`**：从 `file` 开头起算的 **0-based UTF-8 字节偏移**，对多字节中文、非 BMP 字符（如 emoji）及 LF / CRLF 均精确对应原文件字节位置。LSP 等客户端应以 `byte_start` 为权威位置换算 UTF-16 / UTF-8 / UTF-32 坐标。
  - **`byte_end`**：半开区间结束字节偏移（`>= byte_start`），或 `null`。当前 Stage 0 仅记录起始字节位置，因此输出 `null` 而不猜测长度；后续编译器补充范围终点后直接填充整数，无需升级协议版本。
  - **`line` / `column`**：1-based 行列号，仅供人类展示参考。

## 限制与后续

- 当前 Stage 0 在首个静态错误处停止，因此单次检查最多返回 1 条诊断；`diagnostics` 保持数组形态，便于后续 F0 或多错误恢复无缝扩展。
- 自动化验收见 [bootstrap/tests/json_diagnostics.rs](../../bootstrap/tests/json_diagnostics.rs)。
