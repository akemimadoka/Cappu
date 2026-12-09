# Stage 0 模块接口读写（B6）

Stage 0 侧的 J1 v1（`scalar-v1`）`.cappui` / `.cappui.check` 读写与核对，与 F0 的 [A5.2](../compiler/interface-artifacts.md) 各自独立实现同一份[格式契约](../compiler/interfaces.md)。实现位于 [interface.rs](../../bootstrap/src/interface.rs)，单模块检查入口为 [project.rs](../../bootstrap/src/project.rs) 的 `check_module_source`。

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
3. 解析后、检查前，签名须在 scalar-v1 内：不能有类型声明，函数不能带泛型、受信原语、析构、所有权 / 借用契约或返回成员，参数与返回只能是 `bool` / `i32` / `u8` / `u32` / `usize`（返回另可为 `void`）。
4. 名称解析与类型检查使用 `check_program`。之后再检查每个函数体：只允许标量字面量、局部读写、运算符、`if` / `while` / `return` / 块和本模块函数调用，且每个已定型表达式都是标量。会分配、借用或使用其他值的函数体报范围不支持，避免用空的 `effects` / `ownership` 摘要掩盖它们。

诊断按 Stage 0 自身的编码分类：E0001 为格式损坏，范围不支持类诊断为 E0002，其余检查错误为语义不匹配。

## CHECK 的核对

严格解析 `.cappui`：UTF-8 无 BOM、仅 LF、无空行，每行无空白、键按 ASCII 严格递增、整数规范、字符串仅可打印 ASCII 且只有 `\"` 与 `\\` 转义。文件头先确认 `kind` 为 `header`，再按 `format` 与 `features` 判定是否支持，之后才核对其余字段形状。`fn` 记录的未知类别（标识符形式）、非标量类型和非空摘要报范围不支持。

随后依次核对：目标、包 / 模块身份、规范版本、依赖哈希（语义不匹配）；`.cappui.check` 的存在、形状及与当前构建的全部绑定（来源不匹配）；最后用解析出的模型重新生成规范字节，须与输入完全相同。

## 验收

`stage0-interface` 门槛（[verify_interface_stage0.py](../../compiler/verify_interface_stage0.py)）在共用的 C1300–C1342 黄金夹具上运行 Stage 0：EMIT 正例逐字节对照黄金 `.cappui` / `.cappui.check` 并经独立参考校验器复核，再由 Stage 0 读回；私有函数体变化后的旧检查记录须报来源不匹配；反例核对类别与错误码。另含损坏包头、BOM、CRLF 三项控制；非标量私有签名、分配函数体、泛型、类型声明、依赖项使用 / 导入、未声明别名和空 `spec` 八项范围探针；以及三项工程对照（未使用的同包导入、自导入、嵌套模块路径），同一源码的 EMIT 结论须与真实多模块工程 `cappu check` 一致。F0 由 `f0-interface` 门槛对照同一组黄金字节，两端因此逐字节一致。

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

- 只覆盖单态标量首轮；泛型模板、聚合、资源摘要与私有受信引用随后续格式版本接入。
- 尚未接入真实多文件构建；Stage 0 的 `cappu check` / `build` 仍直接读取依赖源码，不消费 `.cappui`。
