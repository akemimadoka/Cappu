# F0 A5.2 / A5.5：模块接口产物（`.cappui` / `.cappui.check`）读写与独立核对

本文件记录 F0 编译器 **A5.2**（J1 v1 单态标量接口产物读写、纯 Cappu SHA-256 完整性计算、来源检查记录核对及黄金正反例套件）与 **A5.5**（J1 v2 `aggregate-v1` 透明形状、名义 `class`、有限 `tag` 表、`DEP_INTERFACE` 他模块解析与 `resource-v1` 引用、`borrows`、`writes`、`concept`、`+C`/`~C` 能力、`destructor` 及 `ownership` 读写及与 Stage 0 B6 的跨工具互读与逐字节差分）的实现范围、错误分类与验收入口。工程契约见 [J1 / J2 模块接口与构建契约](interfaces.md)，上游模块图与规范身份基线见 [A5.1 模块依赖图](module-graph.md)。

## 组件清单

- **`compiler/src/sha256.cappu`**：纯 Cappu 实现的 FIPS 180-4 SHA-256（仅使用受检 `u32` 算术与 4-bit 查表，无位运算原语依赖、无溢出 Trap），供 A5.2 计算 `.cappui` 与源码 SHA-256 摘要，并复用于后续 A5.3 构建驱动。
- **`compiler/src/interface.cappu`**：纯 Cappu 实现的 J1 v1（`scalar-v1`）与 J1 v2 第一/二片（`aggregate-v1` 透明记录 / 裸 union 形状、名义 `class` 与有限 `tag` 表）接口产物解析器、全模块语义检查与导出提取器（覆盖全部公开与私有函数体、D065 `[pub] type Name = [union] { ... };` 透明形状与 `[pub] class Name { ... }` 名义类解析、前向引用与循环检测、无字段类资源句柄指针布局、`copy` 与私有字段边界、`invariant(...)` 与 `pub match { ... }` 有限标签表、按值语句与表达式形态 `match`、私有类防泄漏检查、未通过语义检查绝不签发 `.cappui.check`）、规范 JSON Lines 写出器及 `.cappui.check` 来源核对器（含 `EXPECT_SOURCE_SHA` 源码摘要强绑定）。仅在函数体内使用私有透明形状或私有类、无公开类型且公开函数均为标量签名的模块仍写出冻结的 v1 字节。
- **`compiler/interface-driver/`**：独立 A5.2 驱动入口，接受 `CAPPU-INTERFACE-BUNDLE 1` 输入（支持 `MODE EMIT` 与 `MODE CHECK`），向 `--output` 写出严格 ASCII 键序紧凑 JSON 并设置进程退出码（0 通过、1 格式/语义/来源拒绝、2 范围不支持、11/14 I/O 失败）。

## 错误分类与协议约束

严格遵循 [J1 / J2 契约](interfaces.md#候选编码字段约束与失效流程)，四类拒绝绝不混为一类：

| 类别 | `category` | 诊断码 | 退出码 | 典型触发条件 |
| --- | --- | --- | --- | --- |
| 格式损坏 | `malformed_format` | `E0001` | `1` | UTF-8 BOM、CRLF、缺尾 LF、空行、重复键、键未按 ASCII 排序、非规范整数（`-0` / 前导零 / 浮点 / 布尔冒充整数）、多余未知字段、导出未排序、`$p` 内部前缀泄露 |
| 范围不支持 | `unsupported_feature` | `E0002` | `2` | 未知 `format`、未知或缺失必需 `features`（`resource-v1` / `generic-v1` 等）、未知记录 `kind`（如 `template`）、超出子集的类型（如 `Option<i32>` / 引用 / 依赖模块类）、非空 `effects`/`ownership`/`reads`/`writes`/`borrows`/`capabilities`、非 `null` `destructor`，或 `EMIT` 遇到 `pub read` / `priv(C)` / 私有类泄漏 / 无字段类 `copy` / 泛型声明 |
| 语义/身份不匹配 | `semantic_mismatch` | `E1012` | `1` | `target` 四元组（`abi` / `endian` / `layout` / `ptr_bits`）不符、文件头 `package` / `module` 与消费者解析节点不符、`spec` 不符、依赖接口哈希（含最终实现重导出哈希）失配，或 `EMIT` 阶段源码语义检查失败（重复参数/函数名、公开或私有函数体类型错误/未绑定名字/缺少返回） |
| 来源记录不匹配 | `provenance_mismatch` | `E1013` | `1` | 缺少 `.cappui.check`（手写接口）、`.cappui` 被篡改导致重算 SHA-256 与 `interface_sha256` 不符、`.cappui.check` 中 `source_sha256` 与当前源码摘要（`EXPECT_SOURCE_SHA`）不符、依赖别名→规范节点 `graph_digest` 变化、裸工具标签（如仅 `"f0"` 无构建指纹）或工具指纹/清单哈希/受信绑定失配 |

## 黄金正反例夹具（C1300–C1349）

夹具清单为 `compiler/fixtures/interfaces/cases.json`（登记区间 **`C1300–C1349`**，当前包含 48 项正反例 `C1300–C1347`，全部 11 项 EMIT 正例均固定 `.cappui` 与 `.cappui.check` 黄金字节，另含 `C1341–C1342` 读写端非规范转义与控制字节拒收、`C1343–C1345` 对齐 Stage 0 B6 的空 `spec` / 导入项调用 / 未声明别名调用裁决，以及 `C1346–C1347` 函数体内 `b'c'` 字节字面量接受与 `b"..."` 超出 `scalar-v1` 的 `E0002` 拒绝），专项验证脚本为 `compiler/verify_interface.py`，无工具单测为 `compiler/tests/test_interface.py`：

- **正例、Stage 0 对照与往返复核（`C1300–C1303`、`C1333–C1334`、`C1336–C1337`、`C1339–C1340`）**：多函数标量导出（保持参数声明序、按函数名排序）、无序依赖输入自动规范排序、**私有函数体修改与新增私有辅助函数后 `.cappui` 逐字节及 `interface_sha256` 完全不变而 `source_sha256` 变化，且旧 `.cappui.check` 对新源码摘要在 `MODE CHECK` 下必须被拒（`E1013`）**（`C1302` 对照 `C1300`）、零公开导出头记录、无后缀整数表达式外层 `u8` 上下文合流（`C1333`）、已知真条件 `if true { return 1; }` 正常后继传播（`C1334`）、显式加括号的相等比较 `(true == false) == true`（`C1336`）、无符号负零 `-0`（`C1337`）、丢弃 `void` 调用 `let _ = unit();`（`C1339`）与 `while true {}` 永不正常落出（`C1340`）；另有未加括号比较链拒绝（`C1335`）与无符号非零负数拒绝（`C1338`）对照。每项 `MODE EMIT` 源码均另由 Stage 0 `cappu check` 独立裁决对照，并经独立 Python 参考校验器核对规范字节与 `hashlib.sha256`，再把 F0 产出的 `.cappui` + `.cappui.check` 回灌 `MODE CHECK` 在解释器与隔离 `PATH=""` 本机二进制往返复核。
- **四类负例矩阵（`C1304–C1332`）**：覆盖重复键、键乱序、布尔冒充整数、`-0`、前导零与浮点、多余未知字段、缺尾 LF、导出未排序、`$p0` 泄露、未知版本 `format=2`、未知特性 `generics-v1`、未知记录 `template`、非标量类型 `Option<i32>`、`pub class` 源码提取拒绝、目标 `ptr_bits` 不符、包/模块身份伪造、重导出依赖哈希失配、缺 `.cappui.check`、篡改 `.cappui` 哈希失配、`graph_digest` 变化、裸工具标签 `"f0"`，以及**公开函数体返回类型错（`C1325`）、私有函数体未绑定名字（`C1326`）、重复参数名（`C1327`）、伪造/过期 `source_sha256`（`C1328`）、局部词法遮蔽不可调用（`C1329`）、`_` 丢弃不可读取（`C1330`）及保留关键字作函数名/局部名（`C1331–C1332`）**。
- **损坏与字节边界控制**：损坏包头（`CAPPU-INTERFACE-BUNDLE 99`）、UTF-8 BOM 与 CRLF 均由隔离本机二进制拒绝（`E0001` / `malformed_format`）。

## 当前边界与后续步骤

- 本交付已覆盖 J1 v1 单态标量（`scalar-v1`）、**A5.5 第一/二片** J1 v2 `aggregate-v1` 透明记录 / 裸 union 形状、名义 `class` 与有限 `tag` 表、**A5.5 3a** `CAPPU-INTERFACE-BUNDLE 1` 的 `DEP_INTERFACE` 急切全量核对 / `EXPECT_ALIAS` 跨包导入分类与 `MODE CHECK` 他模块名义类解析、**A5.5 3b** `resource-v1` 共享/独占引用（含 `&[u8]`、`@static`、D077 引用叶记录、`ensures borrows`、`writes(...)` 与调用点写域/活跃借用检查）、**A5.5 3c** 公开线性 `concept` 记录、`+C`/`~C` 使用点能力修饰、`drop(&mut self)` 析构函数、`unsafe extern fn` 与 `linear-cap-v1` 受信绑定、`replace(&mut place, val)` 及 `ensures ownership` / 逐叶线性所有权流（含标签变体 `return_cases`），以及 **A5.5 3d** `EMIT` 跨模块 `DEP_INTERFACE` 导入（直接依赖的公开类型、名义类、线性概念、函数调用及 `writes`/`borrows`/D077 引用叶/`ownership` `storage` 写回、外模块私有字段保护与两跳依赖拒绝），全部与 Stage 0 B6 逐字节差分并双向跨工具 `MODE CHECK` 互读。
- 当前已知边界（保守拒绝，绝不误接收或错签检查记录）：
  - 尚未接通第二阶段泛型模板（`generic-v1`）与两跳及以上传递依赖类（J1 v2 第一阶段仅附带直接依赖 `DEP_INTERFACE`，按 `E0002` 拒绝）；Stage 0 读写器见 [B6](../bootstrap/interface.md)。
  - 跨模块调用返回 `@static` 借用或多源借用（同一 `return_path` 多条 `borrows` 记录）时在调用点报 `E0002`（未调用则不影响导入方）；本模块调用返回引用（非 `&[u8]`）以及 `&mut *h` 形态重借用仍保守报 `E0002`。
  - 花括号导入在不同命名空间共用同一本地别名（如 `{g as K, P as K}`）、从引用叶记录取走 `&mut` 兄弟叶后再读另一叶或将记录叶直接传入 `&mut` 形参，以及线性叶与非 Copy 局部流分析的保守收紧（对所有 Stage 0 拒绝的反例均保持一致拒绝，对以下部分合法写法当前保守拒绝）：双臂分别取得新票据、先核销某字段再在全部路径重填后继续核销、一个分支逐叶核销而另一分支整条移走、同一记录两个非线性非 Copy `class` 字段逐个移走、裸语句块及不可达代码中的部分写法，以及裸 union 成员仅在 `match` 分支内证明活动成员。
- 独立运行方式：

```powershell
python compiler/verify_interface.py --cappu build/stage0/release/cappu.exe
python -m unittest discover -s compiler/tests -p "test_interface.py"
```
