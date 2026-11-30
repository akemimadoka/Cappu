# R06：直接拥有调用的源码模型

2026-11-30，R06 的首个工作单元。形式化定义位于 [CallContracts.v](../formal/coq/theories/CallContracts.v)，实际 Cappu 导出器位于 [coq_calls.rs](../bootstrap/src/coq_calls.rs)。本子集把真实函数定义导出为 Coq 中的有签名源码函数，而非展开私有函数体生成既有 P1 指令。源码到 P1 / Core-Cap 的模拟、Rust 导出器的正确性及 C11 翻译仍未证明，不能据此把 R06 / V1 标为完成。

## 范围与示例

```rust
linear concept A {}
linear concept B {}
class Ticket {}
extern fn strip(t: Ticket ~A +B) -> Ticket +B;
extern fn release(t: Ticket ~B);
fn relay(t: Ticket ~A +B) -> Ticket +B { return strip(t); }
fn cleanup(t: Ticket ~A ~B) { return release(relay(t)); }
```

每个函数恰有一个直接资源拥有参数；结果是 void 或同一名义资源类型。能力按名称映射为独立的自然数，不折叠成一张票或固定机器字。支持多能力、部分核销、原参数转发、尾调用、嵌套一元调用、无能力空壳，以及 void 的单位返回 / 隐式出口。例子中，relay 的调用者仅得到它声明的“核销 A、原对象携 B 返回”，cleanup 逐项履行 A、B。

源码体层使用 Forward、ReturnUnit、TailCall 与 CallThen。当前导出器只接受单条 return 或隐式 void 出口，CallThen 由嵌套调用产生。显式 let、多个输入、聚合 / Option、分支、循环、签发新身份、标量、借用及不可达后缀均报 E0002；语法 / 名称 / 签名本身非法仍沿用对应错误。原型最多导出 256 个函数，解析 / 调用深度限额继续适用。

extern 必须显式绑定 consume，并具有合法的直接核销签名；issue / unit、未知绑定和能力授予均不在此子集。顶层 ~C 与等价的显式 ownership 子句均可声明核销，此处无聚合路径。未被其他函数调用的源码定义同样须检查。

## 检查与语义

签名记录名义资源类、入口 / 剩余 / 核销能力及是否返回对象。check_signature 独立检查入口无重复、入口与“剩余 + 核销”的多重集相等，以及 void 不能遗失剩余项。全部核销仍可返回无能力空壳，不解释为对象析构。

body_runs 调用实际函数体关系；调用者的 infer_body 只查公开签名表，不读取被调定义。每个定义只能调用先前环境中的函数。导出器按依赖排序，将前向声明转换为词法函数索引。check_program 检查每个源码定义的推导摘要与声明一致，核销日志顺序可不同，身份 / 能力与次数不可不同。

TrustedDefinition 与 SourceDefinition 分开。前者的模型实现保留原身份、建立声明的剩余集合并记录核销；这给出受信原语的模型语义，**没有证明真实 C / Rust 宿主、设备配额或源码授权正确**。普通源码定义的契约由程序定理推出，不逐个假设为真。

| 定理 | 已机检内容 |
| --- | --- |
| check_signature_spec | 可计算检查与入口无重复、逐能力分割条件等价 |
| contract_conservation / original_identity | 摘要合法且实现履约时，输入义务恰在结果或日志中；返回对象保持原身份与精确剩余集合 |
| frame_conservation / modular_fragment_count | 调用者其余局部不变；连续调用逐“身份、能力”保持精确多重集计数 |
| checked_body_implements | 当前源码体推导符合声明；被调体履约前提明确列出 |
| checked_program_implements | 环境归纳消除普通源码被调体的外部假设，所有检查通过的定义都满足契约 |
| checked_program_total | 对匹配输入，有限无环程序存在正常执行，不能靠空执行关系通过契约 |
| checked_program_conservation | 程序任一函数的正常结果保持原身份 / 核销承诺及逐能力守恒 |

类、能力与身份是逻辑编号，不是物理地址、布局或 ABI。调用片段的逻辑 store 只用于 frame，源码函数体层单列。

## 导出与独立验收

```powershell
cargo build --offline --bin cappu
& ./build/stage0/debug/cappu.exe emit-coq-calls bootstrap/tests/coq_calls/partial.cappu --bind strip=consume --bind release=consume
python formal/verify_bootstrap.py
python formal/verify.py
```

emit-coq-calls 在 parse / resolve 后、Rust 所有权检查前导出，不调用 compile，也不写入预计算裁决。普通类型不匹配、遗漏核销等子集内错误也交给 Coq。解析、名称解析、摘要规范化、编号、排序及源码体缩约仍属于未验证的 Rust 导出器。

[固定清单](../formal/call-cases.json)的七项裁决和三项边界独立于两个检查器。正例含部分核销链、空壳及前向调用；反例含假部分 / 全核销、不同名义输入及未清理剩余能力。正例生成程序履约与执行存在性定理；反例证明模型的布尔检查拒绝，不强化为错误源码必然故障。Coq 另有原身份替换、重复 / 缺失能力和 frame 回归。

新清单与旧 [P1 投影](bootstrap-coq-projection.md)分开统计，默认 formal/verify_bootstrap.py 同时执行；--case 仅选择旧投影专项范围。全部生成模块进入同一 coqchk -o 无假设 / 无不安全检查标记审计。

## 尚未完成的 R06 义务

1. 建立源码函数层与 P1 / Core-Cap 的表示关系和执行模拟，不能只增加模型内部定理。
2. 按选定范围纳入局部 / 移动状态、多个输入、聚合字段与可选路径，保留独立拒绝和身份反例。
3. 明确 Rust elaboration / 导出器与实际解释器的对应；源码对照是回归证据，不是所有程序的检查器等价证明。
4. 数值、引用、存储和 C11 后端继续各自建立义务，不从本子集守恒推出其正确性。

2026-11-30，[统一验收报告](../build/verification/dcbda7b1819d4a468ed03d7e037a2b70/report.json)八项门槛通过：158 项 Rust 测试、两份实际原生清单、旧 P1 的 17 / 10 项与新调用层的 7 / 3 项裁决 / 边界，以及全部 16 个 Coq 模块的无假设审计。报告 / 编译器哈希见 [roadmap](roadmap.md)，本次运行后只补文档证据，不改已验证源码。
