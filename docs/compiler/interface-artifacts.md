# F0 A5.2：模块接口产物（`.cappui` / `.cappui.check`）读写与独立核对

本文件记录 F0 编译器 **A5.2**（J1 v1 单态标量接口产物读写、纯 Cappu SHA-256 完整性计算、来源检查记录核对及黄金正反例套件）的实现范围、错误分类与验收入口。工程契约见 [J1 / J2 模块接口与构建契约](interfaces.md)，上游模块图与规范身份基线见 [A5.1 模块依赖图](module-graph.md)。

## 组件清单

- **`compiler/src/sha256.cappu`**：纯 Cappu 实现的 FIPS 180-4 SHA-256（仅使用受检 `u32` 算术与 4-bit 查表，无位运算原语依赖、无溢出 Trap），供 A5.2 计算 `.cappui` 与源码 SHA-256 摘要，并复用于后续 A5.3 构建驱动。
- **`compiler/src/interface.cappu`**：纯 Cappu 实现的 J1 v1（`scalar-v1`）接口产物解析器、单态标量源码提取器、规范 JSON Lines 写出器及 `.cappui.check` 来源核对器。
- **`compiler/interface-driver/`**：独立 A5.2 驱动入口，接受 `CAPPU-INTERFACE-BUNDLE 1` 输入（支持 `MODE EMIT` 与 `MODE CHECK`），向 `--output` 写出严格 ASCII 键序紧凑 JSON 并设置进程退出码（0 通过、1 格式/语义/来源拒绝、2 范围不支持、11/14 I/O 失败）。

## 错误分类与协议约束

严格遵循 [J1 / J2 契约](interfaces.md#候选编码字段约束与失效流程)，四类拒绝绝不混为一类：

| 类别 | `category` | 诊断码 | 退出码 | 典型触发条件 |
| --- | --- | --- | --- | --- |
| 格式损坏 | `malformed_format` | `E0001` | `1` | UTF-8 BOM、CRLF、缺尾 LF、空行、重复键、键未按 ASCII 排序、非规范整数（`-0` / 前导零 / 浮点 / 布尔冒充整数）、多余未知字段、导出未排序、`$p` 内部前缀泄露 |
| 范围不支持 | `unsupported_feature` | `E0002` | `2` | `format != 1`、未知或缺失必需 `features`（非 `["scalar-v1"]`）、未知记录 `kind`（如 `template`）、非标量参数/返回类型（如 `Option<i32>`）、非空 `effects`/`ownership`/`reads`/`writes`、或 `EMIT` 遇到 `pub class` / 泛型声明 |
| 语义/身份不匹配 | `semantic_mismatch` | `E1012` | `1` | `target` 四元组（`abi` / `endian` / `layout` / `ptr_bits`）不符、文件头 `package` / `module` 与消费者解析节点不符、`spec` 不符、或依赖接口哈希（含最终实现重导出哈希）失配 |
| 来源记录不匹配 | `provenance_mismatch` | `E1013` | `1` | 缺少 `.cappui.check`（手写接口）、`.cappui` 被篡改导致重算 SHA-256 与 `interface_sha256` 不符、依赖别名→规范节点 `graph_digest` 变化、裸工具标签（如仅 `"f0"` 无构建指纹）或工具指纹/清单哈希/受信绑定失配 |

## 黄金正反例夹具（C1050–C1099）

夹具清单为 `compiler/fixtures/interfaces/cases.json`（登记区间 **`C1050–C1099`**，当前包含 25 项正反例 `C1050–C1074`），专项验证脚本为 `compiler/verify_interface.py`，无工具单测为 `compiler/tests/test_interface.py`：

- **正例与往返对照（`C1050–C1053`）**：多函数标量导出（保持参数声明序、按函数名排序）、无序依赖输入自动规范排序、**私有函数体修改与新增私有辅助函数后 `.cappui` 逐字节及 `interface_sha256` 完全不变而 `source_sha256` 变化**（`C1052` 对照 `C1050`）、零公开导出头记录；每项正例均经独立 Python 参考校验器核对规范字节与 `hashlib.sha256`，并立即把 F0 产出的 `.cappui` + `.cappui.check` 回灌 `MODE CHECK` 在解释器与隔离 `PATH=""` 本机二进制往返复核。
- **四类负例矩阵（`C1054–C1074`）**：覆盖重复键、键乱序、布尔冒充整数、`-0`、前导零与浮点、多余未知字段、缺尾 LF、导出未排序、`$p0` 泄露、未知版本 `format=2`、未知特性 `generics-v1`、未知记录 `template`、非标量类型 `Option<i32>`、`pub class` 源码提取拒绝、目标 `ptr_bits` 不符、包/模块身份伪造、重导出依赖哈希失配、缺 `.cappui.check`、篡改 `.cappui` 哈希失配、`graph_digest` 变化以及裸工具标签 `"f0"`。
- **损坏与字节边界控制**：损坏包头（`CAPPU-INTERFACE-BUNDLE 99`）、UTF-8 BOM 与 CRLF 均由隔离本机二进制拒绝（`E0001` / `malformed_format`）。

## 当前边界与后续步骤

- 本交付覆盖单态标量首轮（`scalar-v1`）的 F0 侧 `.cappui` / `.cappui.check` 读写、纯 Cappu SHA-256 与独立参考核对，**不宣称已完成完整的 B05 泛型/聚合/资源接口或 Stage 0 B6 联调**；待车道 B 在 B6 落地 Stage 0 读写器后，将直接共用本套黄金字节与正反例矩阵做 Rust Stage 0 vs F0 双向逐字节差分。
- 独立运行方式：

```powershell
python compiler/verify_interface.py --cappu build/stage0/release/cappu.exe
python -m unittest discover -s compiler/tests -p "test_interface.py"
```
