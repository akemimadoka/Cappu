# Stage 0 模块接口读写（B6）

Stage 0 侧的 J1 `.cappui` / `.cappui.check` 读写与核对：v1（`scalar-v1`），以及 J1 v2 的第一片（`aggregate-v1` 的透明形状）。与 F0 的 [A5.2](../compiler/interface-artifacts.md) 各自独立实现同一份[格式契约](../compiler/interfaces.md)。实现位于 [interface.rs](../../bootstrap/src/interface.rs)，单模块检查入口为 [project.rs](../../bootstrap/src/project.rs) 的 `check_module_source`。

## 入口

`cappu interface <bundle>` 读取与 F0 接口驱动相同的 `CAPPU-INTERFACE-BUNDLE 1` 请求（`MODE EMIT` 或 `MODE CHECK`），向标准输出写一行规范紧凑 JSON：

- EMIT 成功：`cappui`、`check`、`deps`、`exports`、`interface_sha256`、`mode`、`source_sha256`、`status`；
- CHECK 成功：`canonical_cappui`、`deps`、`exports`、`interface_sha256`、`mode`、`status`；
- 拒绝：`category`、`code`、`message`、`status`。

退出码 0 为通过，2 为范围不支持，1 为其他三类拒绝。成功输出的字段与 F0 驱动相同；拒绝时只承诺类别和错误码一致，`message` 是 Stage 0 自己的说明，不对照 F0 的 `reason` / 行列。

## EMIT 的检查

EMIT 不复用 F0 的标量子集检查器，而是走完整的 Stage 0 前端：

1. 上下文字符串须为非空可打印 ASCII（`spec`、目标三元串与信任绑定须非空），工具指纹须为精确构建指纹，否则分别报格式损坏和来源不匹配。
2. 源码以项目模式解析，按请求的模块身份（如 `root::caller`）注册在本包内，`root::` 导入因此与真实工程一样指向本包的其他模块。每个导入的模块用空桩代替：scalar-v1 不读取依赖接口，导入可以存在，但使用任何导入项都报范围不支持，而不是“名字不存在”。未声明的别名仍是语义错误。
3. 解析后、检查前，声明与签名须在第一片内。类型声明只能是无泛型的透明 `type` 记录或裸 union，字段公开、不内嵌，字段类型为标量或另一个这样的形状；class、析构、copy 声明和标签不变量都报范围不支持。函数不能带泛型、品牌、受信原语、析构、所有权 / 借用契约或返回成员，参数与返回只能是 `bool` / `i32` / `u8` / `u32` / `usize`（返回另可为 `void`）或上述形状。
4. 名称解析与类型检查使用 `check_program`。之后再检查每个函数体：只允许标量与形状的字面量、构造、字段读取、局部及局部字段写入、运算符、`if` / `while` / `return` / 块和本模块函数调用，且每个已定型表达式都是标量或形状。会分配、借用或使用其他值的函数体报范围不支持，避免用空的 `effects` / `ownership` 摘要掩盖它们。
5. 只有标量签名、没有公开类型的模块仍写出 v1 原字节，私有形状只在函数体内使用时也一样。否则写 `format: 2`、`["aggregate-v1","scalar-v1"]`：公开形状各出一条 `type` 记录（字段按声明顺序，目标布局与 Stage 0 的 C11 布局相同，`copy` / `allow_drop` 为真，`capabilities` 为空，`destructor` / `tag` 为 `null`），签名中的形状按结构展开为 `{x:i32,...}` / `union{...}`，`fn` 记录多出空的 `borrows`。

诊断按 Stage 0 自身的编码分类：E0001 为格式损坏，范围不支持类诊断为 E0002，其余检查错误为语义不匹配。

## CHECK 的核对

严格解析 `.cappui`：UTF-8 无 BOM、仅 LF、无空行，每行无空白、键按 ASCII 严格递增、整数规范、字符串仅可打印 ASCII 且只有 `\"` 与 `\\` 转义。文件头先确认 `kind` 为 `header`，再按 `format` 与 `features` 判定是否支持，之后才核对其余字段形状。v1 中 `fn` 记录的未知类别（标识符形式）、非标量类型和非空摘要报范围不支持。

v2 只接受 `["aggregate-v1","scalar-v1"]`，带 `resource-v1` 或其他特性报范围不支持。`type` 记录须排在 `fn` 之前，各自按名称严格递增。读端由类型字符串重新计算每个字段与整体的布局，与记录中的对齐、偏移、大小不符时报语义不匹配；`copy` / `allow_drop` 为假或透明形状带私有字段同样报语义不匹配。class、非空能力表、析构、标签、非空 `borrows` 以及引用、容器、名义类型等类型字符串报范围不支持，残缺的类型字符串报格式损坏。`.cappui.check` 的 `format` 须与接口相同。

随后依次核对：目标、包 / 模块身份、规范版本、依赖哈希（语义不匹配）；`.cappui.check` 的存在、形状及与当前构建的全部绑定（来源不匹配）；最后用解析出的模型重新生成规范字节，须与输入完全相同。

## 验收

`stage0-interface` 门槛（[verify_interface_stage0.py](../../compiler/verify_interface_stage0.py)）在共用的 C1300–C1342 黄金夹具上运行 Stage 0：EMIT 正例逐字节对照黄金 `.cappui` / `.cappui.check` 并经独立参考校验器复核，再由 Stage 0 读回；私有函数体变化后的旧检查记录须报来源不匹配；反例核对类别与错误码。另含损坏包头、BOM、CRLF 三项控制；非标量私有签名、分配函数体、泛型、class 声明、含 Option 字段与泛型的形状、依赖项使用 / 导入、未声明别名和空 `spec` 十项范围探针；三项 v2 形状探针（嵌套记录与 union、只在体内用私有形状仍出 v1、空形状），每项须读回不变；对 v2 输出做 13 项变异，逐项核对特性、布局、Copy、class、能力、`borrows`、引用 / 名义类型、残缺类型串、缺字段和记录次序的拒绝类别；以及三项工程对照（未使用的同包导入、自导入、嵌套模块路径），同一源码的 EMIT 结论须与真实多模块工程 `cappu check` 一致。F0 由 `f0-interface` 门槛对照同一组黄金字节，两端因此逐字节一致。

```powershell
python compiler/verify_interface_stage0.py --cappu build/stage0/release/cappu.exe
```

## 与 F0 尚未一致的输入

以下输入不在已冻结的夹具内，两端判定不同，待车道 C 裁决后补为共同夹具：

| 输入 | Stage 0 | F0 |
| --- | --- | --- |
| `import dep_a::core::{g};` 后调用 `g()` | 范围不支持（依赖项） | 语义不匹配 |
| 未导入的别名 `b::g()` | 语义不匹配（未知别名） | 范围不支持 |
| EMIT 上下文 `spec` 为空 | 格式损坏 | 接受，但写出的 `"spec":""` 被自己的读端拒收 |

多错误输入的报告顺序也未约定：两端都按各自检查次序报告首个错误，规范只要求类别区分，不要求优先级。

## 未完成

- v2 只接通第一片（透明形状）。名义 class 与标签表、`resource-v1`（能力、ownership / borrows、析构）及泛型模板待后续切片；v2 尚无与 F0 A5.5 共同冻结的黄金夹具，逐字节一致待双方按同一切片对照。
- 尚未接入真实多文件构建；Stage 0 的 `cappu check` / `build` 仍直接读取依赖源码，不消费 `.cappui`。
